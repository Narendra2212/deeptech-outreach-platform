"""Compliance register API."""

import io
import re
import zipfile
from datetime import date, timedelta
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import undefer

from src.compliance.models import (
    Applicability,
    Category,
    Evidence,
    EvidenceKind,
    Filing,
    FilingState,
    Obligation,
    Profession,
)
from src.compliance.service import (
    MAX_FILE,
    Register,
    attention,
    current_filing,
    dismissed,
    today,
    visible,
)
from src.core.audit import record
from src.core.models import User
from src.core.permissions import permissions_for
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.sales import In, Link, Short, Text, out, patch_of, refusals

router = APIRouter(prefix="/api/compliance", tags=["compliance"])

Reason = Annotated[str, Field(min_length=3, max_length=5000)]
#: An outside professional's name and membership number.
Professional = Annotated[str, Field(min_length=5, max_length=150)]


class ObligationIn(In):
    requirement: Short
    category: Category
    jurisdiction: Annotated[str, Field(min_length=1, max_length=200)] = "India"
    details: Text | None = None
    authority: Annotated[str, Field(max_length=300)] | None = None
    rule: Text | None = None
    source_url: Link | None = None
    last_verified_on: date | None = None
    owner_id: int | None = None
    reviewer_id: int | None = None
    profession: Profession | None = None
    needs_review: bool = True
    next_action: Text | None = None
    recurs_every_months: Annotated[int, Field(ge=1, le=120)] | None = None
    notice_days: Annotated[int, Field(ge=0, le=365)] = 30
    renews_on: date | None = None


class ObligationPatch(patch_of(ObligationIn)):  # type: ignore[misc]
    version: int


class AssessmentIn(In):
    applicability: Applicability
    reason: Reason


class ReviewIn(In):
    agree: bool
    note: Reason
    professional: Professional | None = None


class FilingIn(In):
    due_on: date
    period: Annotated[str, Field(max_length=100)] | None = None


class DateIn(FilingIn):
    reason: Reason


class PreparedIn(In):
    note: Reason


class CompletedIn(In):
    submitted_on: date
    reference: Short


class EvidenceIn(In):
    title: Short
    location: Annotated[str, Field(min_length=3, max_length=1000)]
    kind: EvidenceKind = EvidenceKind.SUPPORTING
    filing_id: int | None = None


class WithdrawnIn(In):
    reason: Reason


def evidence_out(entry: Evidence) -> dict[str, Any]:
    fields = (
        "id", "filing_id", "kind", "title", "location", "filename", "size", "sha256",
        "added_by", "added_at", "withdrawn_at", "withdrawn_reason",
    )  # fmt: skip
    return {name: getattr(entry, name) for name in fields}


def item_out(item: Obligation, *, full: bool = False) -> dict[str, Any]:
    filing = current_filing(item)
    row = out(
        item,
        owner=item.owner and item.owner.full_name,
        reviewer=item.reviewer and item.reviewer.full_name,
        next_filing=filing and out(filing),
        attention=attention(item, today()),
    )
    if full:
        row["filings"] = [out(f) for f in item.filings]
        row["evidence"] = [evidence_out(e) for e in item.evidence]
    return row


async def _saved(session, register: Register, item_id: int) -> dict[str, Any]:
    await session.commit()
    return item_out(await register.obligation(item_id), full=True)


# -- the register --------------------------------------------------------------


@router.get("/items")
async def list_items(
    session: Session,
    caller: Caller,
    category: Category | None = None,
    needs_attention: bool = False,
):
    """The register, most pressing first."""
    query = visible(caller)
    if category:
        query = query.where(Obligation.category == category)
    rows = (await session.scalars(query)).unique().all()
    items = [item_out(r) for r in rows]
    if needs_attention:
        items = [i for i in items if i["attention"]]

    def urgency(item):
        filing = item["next_filing"]
        dates = [d for d in (filing and filing["due_on"], item["renews_on"]) if d]
        return (min(dates, default="9999"), item["category"], item["requirement"])

    return {"total": len(items), "items": sorted(items, key=urgency)}


@router.post("/items", status_code=201)
async def add_item(payload: ObligationIn, session: Session, caller: Caller):
    async with refusals():
        register = Register(session, caller)
        item = await register.add(payload.model_dump())
        return await _saved(session, register, item.id)


@router.post("/starter")
async def add_starter(session: Session, caller: Caller):
    """Add common subjects to look into, each undetermined and undated."""
    async with refusals():
        added = await Register(session, caller).add_starter()
        await session.commit()
    return {"added": added}


@router.get("/people")
async def list_responsible(session: Session, caller: Caller):
    """Who may be made responsible, and who may review."""
    users = await session.scalars(
        select(User).where(User.is_active.is_(True)).order_by(User.full_name)
    )
    result: dict[str, list] = {"owners": [], "reviewers": []}
    if caller.can("compliance.write"):
        for user in users:
            granted = permissions_for(user.role_names)
            entry = {"id": user.id, "full_name": user.full_name}
            if "compliance.write" in granted:
                result["owners"].append(entry)
            if "compliance.approve" in granted:
                result["reviewers"].append(entry)
    return result


@router.get("/calendar")
async def show_calendar(
    session: Session, caller: Caller, start: date | None = None, end: date | None = None
):
    """Everything dated in a period. Unfinished entries from before it are included."""
    start = start or today()
    end = end or start + timedelta(days=365)
    if not start <= end <= start + timedelta(days=1830):
        raise HTTPException(status_code=422, detail="Choose a period of up to five years")
    entries = []
    for item in (await session.scalars(visible(caller))).unique():
        if dismissed(item):
            continue
        about = {"item_id": item.id, "requirement": item.requirement, "category": item.category}
        about["owner"] = item.owner and item.owner.full_name
        for f in item.filings:
            if start <= f.due_on <= end or (f.due_on < start and f.state != FilingState.COMPLETED):
                what = {"kind": "due", "on": f.due_on, "state": f.state, "period": f.period}
                entries.append(about | what | {"confirmed": f.due_confirmed})
        if item.renews_on and item.renews_on <= end:
            state = "expired" if item.renews_on < today() else "current"
            what = {"kind": "renewal", "on": item.renews_on, "state": state, "period": None}
            entries.append(about | what | {"confirmed": True})
    return {"items": sorted(entries, key=lambda e: (e["on"], e["requirement"]))}


@router.get("/items/{item_id}")
async def show_item(item_id: int, session: Session, caller: Caller):
    async with refusals():
        return item_out(await Register(session, caller).obligation(item_id), full=True)


@router.patch("/items/{item_id}")
async def change_item(item_id: int, payload: ObligationPatch, session: Session, caller: Caller):
    values = payload.model_dump(exclude_unset=True)
    version = values.pop("version")
    required = ("requirement", "category", "jurisdiction", "needs_review", "notice_days")
    if empty := [name for name in required if name in values and values[name] is None]:
        raise HTTPException(status_code=422, detail=f"Cannot be empty: {', '.join(empty)}")
    async with refusals():
        register = Register(session, caller)
        await register.change(await register.obligation(item_id), values, version)
        return await _saved(session, register, item_id)


@router.post("/items/{item_id}/applicability")
async def assess(item_id: int, payload: AssessmentIn, session: Session, caller: Caller):
    """Record whether this applies to the company, and why."""
    async with refusals():
        register = Register(session, caller)
        item = await register.obligation(item_id)
        await register.assess(item, payload.applicability, payload.reason)
        return await _saved(session, register, item_id)


@router.post("/items/{item_id}/applicability/review")
async def review_assessment(item_id: int, payload: ReviewIn, session: Session, caller: Caller):
    """A professional's answer to whether it applies."""
    async with refusals():
        register = Register(session, caller)
        item = await register.obligation(item_id)
        await register.review_assessment(item, **payload.model_dump())
        return await _saved(session, register, item_id)


# -- dated entries ----------------------------------------------------------------


@router.post("/items/{item_id}/filings", status_code=201)
async def schedule(item_id: int, payload: FilingIn, session: Session, caller: Caller):
    async with refusals():
        register = Register(session, caller)
        await register.schedule(await register.obligation(item_id), **payload.model_dump())
        return await _saved(session, register, item_id)


async def _step(session, caller, filing_id: int, name: str, **values: Any) -> dict[str, Any]:
    async with refusals():
        register = Register(session, caller)
        filing: Filing = await register.filing(filing_id)
        await getattr(register, name)(filing, **values)
        return await _saved(session, register, filing.obligation_id)


@router.post("/filings/{filing_id}/date")
async def set_date(filing_id: int, payload: DateIn, session: Session, caller: Caller):
    """Confirm or move a due date. Moving it withdraws any review."""
    values = {"due_on": payload.due_on, "period": payload.period, "why": payload.reason}
    return await _step(session, caller, filing_id, "reschedule", **values)


@router.post("/filings/{filing_id}/prepare")
async def prepare(filing_id: int, payload: PreparedIn, session: Session, caller: Caller):
    """Hand the prepared work to the reviewer."""
    return await _step(session, caller, filing_id, "prepare", note=payload.note)


@router.post("/filings/{filing_id}/review")
async def review(filing_id: int, payload: ReviewIn, session: Session, caller: Caller):
    return await _step(session, caller, filing_id, "review", **payload.model_dump())


@router.post("/filings/{filing_id}/complete")
async def complete(filing_id: int, payload: CompletedIn, session: Session, caller: Caller):
    """Record that a person submitted it. The platform itself submits nothing."""
    return await _step(session, caller, filing_id, "complete", **payload.model_dump())


@router.get("/items/{item_id}/handoff")
async def handoff_question(item_id: int, session: Session, caller: Caller):
    """What a professional needs to say whether this applies, as one ZIP file."""
    async with refusals():
        item = await Register(session, caller).obligation(item_id)
    return await _pack(session, caller, item, None)


@router.get("/filings/{filing_id}/handoff")
async def handoff(filing_id: int, session: Session, caller: Caller):
    """What a professional needs to review one dated entry, as one ZIP file."""
    async with refusals():
        filing = await Register(session, caller).filing(filing_id)
    return await _pack(session, caller, filing.obligation, filing)


async def _pack(session, caller, item: Obligation, filing: Filing | None) -> Response:
    subject = filing or item
    kind = "filing" if filing else "obligation"
    files = await session.scalars(
        select(Evidence)
        .where(
            Evidence.obligation_id == item.id,
            Evidence.withdrawn_at.is_(None),
            Evidence.filing_id.is_(None) | (Evidence.filing_id == (filing and filing.id)),
        )
        .options(undefer(Evidence.content))
        .order_by(Evidence.id)
        .execution_options(populate_existing=True)
    )
    archive = io.BytesIO()
    listed = []
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as pack:
        for entry in files:
            if entry.content is None:
                listed.append(f"- {entry.title}: kept at {entry.location}")
            else:
                name = f"{entry.id}-{entry.filename}"
                pack.writestr(name, entry.content)
                listed.append(f"- {entry.title}: {name}, SHA-256 {entry.sha256}")
        pack.writestr("README.txt", _summary(item, filing, listed))
    record(session, caller, "compliance.handoff_downloaded", kind, subject.id)
    await session.commit()
    return _download(archive.getvalue(), f"handoff-{kind}-{subject.id}.zip")


def _summary(item: Obligation, filing: Filing | None, listed: list[str]) -> str:
    rows = (
        ("Requirement", item.requirement),
        ("Details", item.details),
        ("Jurisdiction", item.jurisdiction),
        ("Authority", item.authority),
        ("Rule", item.rule),
        ("Source", item.source_url),
        ("Rule last checked", item.last_verified_on),
        ("Applies to the company", item.applicability.value.replace("_", " ")),
        ("Reason", item.applicability_reason),
    )
    if filing:
        rows += (
            ("Period", filing.period),
            ("Due", filing.due_on),
            ("Prepared by", filing.prepared_by),
            ("Note", filing.preparation_note),
        )
    lines = ["REQUEST FOR PROFESSIONAL REVIEW", ""]
    lines += [f"{name}: {value or 'not recorded'}" for name, value in rows]
    lines += ["", "Documents:", *(listed or ["- none"]), ""]
    lines += [
        "Prepared inside the company and not professionally verified. Please confirm or",
        "correct whether the rule applies, any date and the documents, in writing, with",
        "your name and membership number.",
    ]
    return "\n".join(lines) + "\n"


# -- evidence ------------------------------------------------------------------------


@router.post("/items/{item_id}/evidence", status_code=201)
async def add_evidence(item_id: int, payload: EvidenceIn, session: Session, caller: Caller):
    """Record where a document is kept, when the file is not stored here."""
    async with refusals():
        register = Register(session, caller)
        await register.attach(await register.obligation(item_id), **payload.model_dump())
        return await _saved(session, register, item_id)


@router.post("/items/{item_id}/files", status_code=201)
async def add_file(
    item_id: int,
    request: Request,
    session: Session,
    caller: Caller,
    title: Annotated[str, Query(min_length=1, max_length=300)],
    filename: Annotated[str, Query(min_length=1, max_length=300)],
    kind: EvidenceKind = EvidenceKind.SUPPORTING,
    filing_id: int | None = None,
):
    """Store a file. The request body is the file itself, up to 15 MB."""
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > MAX_FILE:
            raise HTTPException(status_code=413, detail="Files can be up to 15 MB")
    # A bare name: it is later used inside a ZIP and in a header.
    safe = re.sub(r"[^\w.\- ()]", "_", re.split(r"[/\\]", filename)[-1])[-150:].lstrip(".")
    async with refusals():
        register = Register(session, caller)
        await register.attach(
            await register.obligation(item_id),
            title=title,
            kind=kind,
            filing_id=filing_id,
            filename=safe or "file",
            content=bytes(content),
        )
        return await _saved(session, register, item_id)


async def _evidence(session, register: Register, evidence_id: int) -> tuple[Obligation, Evidence]:
    parent = await session.scalar(select(Evidence.obligation_id).where(Evidence.id == evidence_id))
    if parent is None:
        raise LookupError(f"No evidence {evidence_id}")
    try:
        item = await register.obligation(parent)
    except LookupError:
        raise LookupError(f"No evidence {evidence_id}") from None
    entry = await session.scalar(
        select(Evidence)
        .where(Evidence.id == evidence_id)
        .options(undefer(Evidence.content))
        .execution_options(populate_existing=True)
    )
    return item, entry


@router.get("/evidence/{evidence_id}/file")
async def download_file(evidence_id: int, session: Session, caller: Caller):
    async with refusals():
        _, entry = await _evidence(session, Register(session, caller), evidence_id)
    if entry.content is None:
        raise HTTPException(status_code=404, detail="This file is not stored here")
    content, name = entry.content, entry.filename
    record(session, caller, "compliance.evidence_downloaded", "evidence", evidence_id)
    await session.commit()
    return _download(content, name)


@router.post("/evidence/{evidence_id}/withdraw")
async def withdraw_evidence(
    evidence_id: int, payload: WithdrawnIn, session: Session, caller: Caller
):
    """Mark a wrong document as withdrawn. It is kept, with the reason."""
    async with refusals():
        register = Register(session, caller)
        item, _ = await _evidence(session, register, evidence_id)
        await register.withdraw(item, evidence_id, payload.reason)
        return await _saved(session, register, item.id)


def _download(content: bytes, name: str) -> Response:
    """Always a download: an uploaded page must never run on this address."""
    return Response(
        content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
