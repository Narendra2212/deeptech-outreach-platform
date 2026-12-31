"""Marketing API: briefs, drafts, approval, what was published, results and plans."""

import io
import zipfile
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, StringConstraints
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from src.ai_engine.agents.providers import get_default_model
from src.compliance.service import today
from src.config.settings import get_settings
from src.content_studio import auth as studio_auth, gateway
from src.core.enums import ApprovalState
from src.core.models import User
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    In,
    Limit,
    Link,
    Offset,
    Short,
    Text,
    as_download,
    find,
    out,
    page,
    patch_of,
    refusals,
    sent,
)
from src.marketing import service
from src.marketing.channels import ANGLES, CHANNELS, how
from src.marketing.models import ContentOutput, ContentPlan, ContentRun, Format, OutputState
from src.marketing.service import Studio
from src.marketing.slides import THEMES
from src.marketing.text import read_carousel
from src.sales.models import Product

router = APIRouter(prefix="/api/marketing", tags=["marketing"])

Topic = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
Reason = Annotated[str, Field(min_length=3, max_length=2000)]
Count = Annotated[int, Field(ge=0, le=2_000_000_000)]


class PointIn(In):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
    source_url: Link | None = None


class _BriefIn(In):
    angle: Short = "educational"
    audience: Annotated[str, Field(max_length=300)] | None = None
    call_to_action: Annotated[str, Field(max_length=300)] | None = None
    link: Link | None = None
    instructions: Annotated[str, Field(max_length=2000)] | None = None
    theme: Short = "signal"
    formats: Annotated[list[Format], Field(min_length=1, max_length=4)]
    channels: Annotated[list[Short], Field(min_length=1, max_length=20)]
    product_id: int | None = None


class RunIn(_BriefIn):
    topic: Topic
    message: Text | None = None
    points: Annotated[list[PointIn], Field(max_length=12)] = []


class RunPatch(patch_of(RunIn, "formats", "channels")):  # type: ignore[misc]
    pass


class PlanIn(_BriefIn):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    topics: Annotated[list[Topic], Field(min_length=1, max_length=100)]
    every_days: Annotated[int, Field(ge=1, le=90)] = 7
    next_on: date
    is_active: bool = True


class PlanPatch(patch_of(PlanIn)):  # type: ignore[misc]
    pass


class WriteIn(In):
    instruction: Annotated[str, Field(max_length=500)] | None = None


class OutputPatch(In):
    version: int
    title: Short | None = None
    body: Text | None = None
    planned_on: date | None = None


class PublishedIn(In):
    published_on: date
    published_url: Link | None = None


class ReasonIn(In):
    reason: Reason


class ResultIn(In):
    on_date: date
    views: Count | None = None
    reactions: Count | None = None
    comments: Count | None = None
    clicks: Count | None = None
    enquiries: Count | None = None
    note: Annotated[str, Field(max_length=2000)] | None = None


def _studio(session, caller) -> Studio:
    return Studio(session, caller, get_settings())


def _shown(output: ContentOutput, approvals: dict[int, Any], *, full: bool = False) -> dict:
    """An output as people see it: "submitted" becomes what the approver decided."""
    request = approvals.get(output.id)
    state = output.state.value
    if output.state == OutputState.SUBMITTED:
        state = {
            ApprovalState.APPROVED: "approved",
            ApprovalState.REJECTED: "rejected",
        }.get(request.state if request else None, "pending_approval")
    row = out(output, state=state, label=CHANNELS[output.channel].label, topic=output.run.topic)
    if not full:
        row.pop("body")
        return row
    found = service.findings(output)
    slides, caption = [], None
    if output.format == Format.CAROUSEL:
        slides, caption = read_carousel(output.body or "")
    decided = request.decisions[-1] if request and request.decisions else None
    return row | {
        "problems": found.problems if output.body else [],
        "warnings": found.warnings if output.state in service.OPEN else [],
        "slides": len(slides),
        "caption": caption,
        "limit": CHANNELS[output.channel].limit,
        "how": how(output.channel, output.format),
        "tracked_link": service.link_of(output) or None,
        "facts": output.run.facts,
        "points": output.run.points,
        "decision": decided and {"by": decided.decided_by, "reason": decided.reason},
        "results": [out(r) for r in output.results],
    }


async def _one(session, caller, output_id: int) -> dict[str, Any]:
    output = await _studio(session, caller).output(output_id)
    return _shown(output, await service.approvals_of(session, [output]), full=True)


async def _run_out(session, run: ContentRun) -> dict[str, Any]:
    approvals = await service.approvals_of(session, run.outputs)
    return out(run, outputs=[_shown(o, approvals) for o in run.outputs])


# -- choices and figures -------------------------------------------------------------


@router.get("/options")
async def options(session: Session):
    """What a brief may choose from."""
    products = await session.scalars(
        select(Product).where(Product.is_active).order_by(Product.name)
    )
    return {
        "channels": [
            {"key": c.key, "label": c.label, "formats": c.formats, "limit": c.limit}
            for c in CHANNELS.values()
        ],
        "formats": list(Format),
        "angles": ANGLES,
        "themes": list(THEMES),
        "products": [
            {"id": p.id, "name": p.name, "verified": sum(bool(c.verified_at) for c in p.claims)}
            for p in products
        ],
    }


@router.get("/summary")
async def show_summary(session: Session):
    return await service.summary(session)


@router.get("/calendar")
async def show_calendar(session: Session):
    """What is planned, and what went online in the last 60 days."""
    rows = list(
        await session.scalars(
            select(ContentOutput)
            .where(
                ContentOutput.planned_on.is_not(None) | ContentOutput.published_on.is_not(None),
                ContentOutput.state != OutputState.CANCELLED,
            )
            .order_by(ContentOutput.id.desc())
            .limit(500)
        )
    )
    approvals = await service.approvals_of(session, rows)
    shown = [_shown(r, approvals) for r in rows]
    for row in shown:
        row["on"] = row["published_on"] or row["planned_on"]
        row["late"] = not row["published_on"] and row["on"] < str(today())
    return {"items": sorted(shown, key=lambda r: r["on"], reverse=True)}


# -- briefs ----------------------------------------------------------------------------


@router.get("/briefs")
async def list_briefs(session: Session, limit: Limit = 50, offset: Offset = 0):
    total, rows = await page(session, select(ContentRun), [ContentRun.id.desc()], limit, offset)
    return {"total": total, "items": [await _run_out(session, r) for r in rows]}


@router.post("/briefs", status_code=201)
async def add_brief(payload: RunIn, session: Session, caller: Caller):
    """Create the brief and its empty outputs. Each is then written on its own."""
    async with refusals():
        run = await _studio(session, caller).create(payload.model_dump())
        await session.commit()
    return await _run_out(session, run)


@router.get("/briefs/{run_id}")
async def show_brief(run_id: int, session: Session, caller: Caller):
    async with refusals():
        return await _run_out(session, await _studio(session, caller).run(run_id))


@router.patch("/briefs/{run_id}")
async def change_brief(
    run_id: int, payload: RunPatch, session: Session, caller: Caller  # type: ignore
):
    values = sent(payload, "topic", "angle", "theme", "points")
    async with refusals():
        studio = _studio(session, caller)
        await studio.change_brief(await studio.run(run_id), values)
        await session.commit()
        return await _run_out(session, await studio.run(run_id))


# -- outputs -----------------------------------------------------------------------------


@router.get("/outputs/{output_id}")
async def show_output(output_id: int, session: Session, caller: Caller):
    async with refusals():
        return await _one(session, caller, output_id)


@router.post("/outputs/{output_id}/write")
async def write_output(
    output_id: int, payload: WriteIn, request: Request, session: Session, caller: Caller
):
    """Draft it, or draft it again. Replaces the text that is there."""
    async with refusals():
        await service.write(
            request.app.state.session_maker,
            get_settings(),
            caller,
            output_id,
            model=get_default_model(),
            instruction=payload.instruction,
        )
        return await _one(session, caller, output_id)


@router.patch("/outputs/{output_id}")
async def change_output(output_id: int, payload: OutputPatch, session: Session, caller: Caller):
    values = sent(payload, "version", "title", "body")
    version = values.pop("version")
    async with refusals():
        studio = _studio(session, caller)
        await studio.edit(await studio.output(output_id, hold=True), values, version)
        await session.commit()
        return await _one(session, caller, output_id)


@router.post("/outputs/{output_id}/submit")
async def submit_output(output_id: int, session: Session, caller: Caller):
    """Ask for approval of this exact text."""
    async with refusals():
        studio = _studio(session, caller)
        await studio.submit(await studio.output(output_id, hold=True))
        await session.commit()
        return await _one(session, caller, output_id)


@router.post("/outputs/{output_id}/published")
async def record_published(output_id: int, payload: PublishedIn, session: Session, caller: Caller):
    """Record that a person put it online. The platform itself posts nothing."""
    async with refusals():
        studio = _studio(session, caller)
        output = await studio.output(output_id, hold=True)
        await studio.published(output, payload.published_on, payload.published_url)
        await session.commit()
        return await _one(session, caller, output_id)


@router.post("/outputs/{output_id}/cancel")
async def cancel_output(output_id: int, payload: ReasonIn, session: Session, caller: Caller):
    async with refusals():
        studio = _studio(session, caller)
        await studio.cancel(await studio.output(output_id, hold=True), payload.reason)
        await session.commit()
        return await _one(session, caller, output_id)


@router.post("/outputs/{output_id}/results", status_code=201)
async def add_result(output_id: int, payload: ResultIn, session: Session, caller: Caller):
    values = payload.model_dump()
    on = values.pop("on_date")
    async with refusals():
        studio = _studio(session, caller)
        await studio.measure(await studio.output(output_id, hold=True), on, values)
        await session.commit()
        return await _one(session, caller, output_id)


async def _pages(session, caller, output_id: int) -> tuple[ContentOutput, list[bytes], bool]:
    output = await _studio(session, caller).output(output_id)
    request = (await service.approvals_of(session, [output])).get(output_id)
    approved = output.state == OutputState.PUBLISHED or bool(
        request and request.state == ApprovalState.APPROVED
    )
    return output, await service.draw(output, approved=approved), approved


@router.get("/outputs/{output_id}/slides/{number}")
async def show_slide(output_id: int, number: int, session: Session, caller: Caller):
    async with refusals():
        _, pages, _ = await _pages(session, caller, output_id)
    if not 1 <= number <= len(pages):
        raise HTTPException(status_code=404, detail=f"No slide {number}")
    return Response(
        pages[number - 1], media_type="image/png", headers={"Cache-Control": "no-store"}
    )


@router.get("/outputs/{output_id}/slides")
async def download_slides(output_id: int, session: Session, caller: Caller):
    """The slides and the caption as one ZIP file."""
    async with refusals():
        output, pages, approved = await _pages(session, caller, output_id)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as pack:
        for number, content in enumerate(pages, 1):
            pack.writestr(f"slide-{number:02}.png", content)
        pack.writestr("caption.txt", read_carousel(output.body or "")[1])
    name = f"carousel-{output_id}{'' if approved else '-draft'}.zip"
    return as_download(archive.getvalue(), name)


# -- plans ---------------------------------------------------------------------------------


@router.get("/plans")
async def list_plans(session: Session):
    rows = await session.scalars(
        select(ContentPlan).order_by(ContentPlan.is_active.desc(), ContentPlan.next_on)
    )
    return {"items": [out(r) for r in rows]}


@router.post("/plans", status_code=201)
async def add_plan(payload: PlanIn, session: Session, caller: Caller):
    async with refusals():
        plan = await _studio(session, caller).add_plan(payload.model_dump())
        await session.commit()
    return out(plan)


@router.patch("/plans/{plan_id}")
async def change_plan(
    plan_id: int, payload: PlanPatch, session: Session, caller: Caller  # type: ignore
):
    optional = {"audience", "call_to_action", "link", "instructions", "product_id"}
    values = sent(payload, *(set(PlanIn.model_fields) - optional))
    async with refusals():
        plan = await find(session, ContentPlan, plan_id)
        await _studio(session, caller).change_plan(plan, values)
        await session.commit()
    return out(plan)


@router.get("/studio/status")
async def studio_status() -> dict[str, object]:
    """Report Content Studio deployment mode (external microservice vs embedded) & live health."""
    settings = get_settings()
    if settings.is_content_studio_external:
        from src.platform.clients.content_studio_client import HttpContentStudioClient

        client = HttpContentStudioClient(
            base_url=settings.content_studio_url or "http://content-studio:8200"
        )
        healthy = await client.is_healthy()
        return {
            "mode": "external",
            "healthy": healthy,
            "url_configured": bool(settings.content_studio_url),
        }
    return {"mode": "embedded", "healthy": True, "url_configured": False}


@router.post("/studio/open", status_code=204)
async def open_studio(request: Request, caller: Caller, session: Session) -> Response:
    """Sign the caller in to the content studio, whose pages use a cookie."""
    settings = get_settings()
    known = caller.user_id is not None
    if not known and (settings.api_key or not settings.is_development):
        raise HTTPException(403, "Sign in with your own account to use the content studio")
    name = (await session.get(User, caller.user_id)).full_name if known else caller.name
    if settings.is_content_studio_external:
        from src.core.middleware import caller_address
        from src.platform.clients.content_studio_client import HttpContentStudioClient

        role = gateway.role_for(caller)
        if not role:
            raise HTTPException(403, "You do not have permission to open Content Studio")
        client = HttpContentStudioClient(
            base_url=settings.content_studio_url or "http://content-studio:8200"
        )
        token = await client.open_session(
            email=caller.name,
            name=name,
            role=role,
            platform_user_id=caller.user_id,
            platform_session_id=caller.session_id,
            client_ip=caller_address(request) or "",
            user_agent=(request.headers.get("user-agent") or "")[:200],
        )
    else:
        token = await run_in_threadpool(gateway.open_for, caller, name, request)
    response = Response(status_code=204)
    studio_auth.set_session_cookie(response, token, request)
    return response
