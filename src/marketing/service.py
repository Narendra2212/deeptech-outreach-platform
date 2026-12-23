"""Rules of marketing content.

A brief makes drafts. A person edits them, a second person approves the exact
text, and a person publishes it and records where. Nothing is posted from here.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.ai_engine.agents.base import LanguageModel
from src.company.profile import CATALOGUE, load_profile
from src.compliance.service import today
from src.config.settings import Settings
from src.core.approvals import ApprovalService, fingerprint
from src.core.audit import apply_changes, record
from src.core.enums import ApprovalState
from src.core.identity import Principal
from src.core.models import ApprovalRequest
from src.marketing.channels import ANGLES, CHANNELS, MAX_OUTPUTS, slots, tracked
from src.marketing.checks import Findings, check
from src.marketing.models import (
    ContentOutput,
    ContentPlan,
    ContentResult,
    ContentRun,
    Format,
    OutputState,
)
from src.marketing.slides import THEMES, SlideError, render
from src.marketing.text import first_draft, read_carousel
from src.sales.models import Product
from src.utils.logging import get_logger

logger = get_logger(__name__)

ACTION = "content.publish"
#: States in which the text may still change.
OPEN = (OutputState.PENDING, OutputState.FAILED, OutputState.DRAFT, OutputState.SUBMITTED)
#: What the scheduled job acts as. It can prepare drafts and nothing else.
WRITER = Principal("system", frozenset({"agents.write", "marketing.write"}))
MEASURES = ("views", "reactions", "comments", "clicks", "enquiries")
#: Company facts that belong in public text. Ownership, revenue and support do not.
_PUBLIC = ("legal_name", "country", "state", "city", "stage", "product", "sectors",
           "technologies", "website", "dpiit_recognised", "udyam_registered", "incubator")  # fmt: skip


class ContentError(ValueError):
    """The change was refused. The message is shown to the user."""


def content_of(output: ContentOutput) -> dict[str, Any]:
    """Exactly what an approval covers."""
    return {
        "channel": output.channel,
        "format": output.format,
        "title": output.title,
        "body": output.body,
        "theme": output.run.theme if output.format == Format.CAROUSEL else None,
        "link": output.run.link,
    }


def link_of(output: ContentOutput) -> str:
    run = output.run
    return tracked(run.link, output.channel, run.id) if run.link else ""


def findings(output: ContentOutput) -> Findings:
    run = output.run
    links = [link_of(output), run.link, *(p.get("source_url") for p in run.points)]
    return check(
        output.body or "",
        fmt=output.format,
        channel=output.channel,
        facts=[*run.facts, *_points(run)],
        links=[link for link in links if link],
    )


def _points(run: ContentRun) -> list[dict[str, Any]]:
    return [
        {"text": p["text"], "source": p.get("source_url"), "checked": bool(p.get("source_url")),
         "kind": "point"}
        for p in run.points
    ]  # fmt: skip


async def draw(output: ContentOutput, *, approved: bool) -> list[bytes]:
    """The slides as pictures. Until approval each says that it is a draft."""
    if output.format != Format.CAROUSEL:
        raise ContentError("Only a carousel has slides")
    slides, _ = read_carousel(output.body or "")
    if not slides:
        raise ContentError("There are no slides yet")
    brand = next(
        (f["text"].partition(": ")[2] for f in output.run.facts if f.get("key") == "legal_name"),
        "",
    )
    brand = re.sub(r"\s+(private|pvt\.?)\s+(limited|ltd\.?)$", "", brand, flags=re.I)
    try:
        return await asyncio.to_thread(
            render, slides, theme=output.run.theme, brand=brand, link=link_of(output),
            stamp="" if approved else "DRAFT, not approved",
        )  # fmt: skip
    except SlideError as exc:
        raise ContentError(str(exc)) from exc


async def approvals_of(
    session: AsyncSession, outputs: Iterable[ContentOutput]
) -> dict[int, ApprovalRequest]:
    """The latest request about the text as it stands now."""
    waiting = {str(o.id): o for o in outputs if o.state == OutputState.SUBMITTED}
    if not waiting:
        return {}
    rows = await session.scalars(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.action == ACTION,
            ApprovalRequest.subject_type == "content_output",
            ApprovalRequest.subject_id.in_(waiting),
        )
        .order_by(ApprovalRequest.id)
    )
    return {
        waiting[r.subject_id].id: r
        for r in rows
        if r.content_sha256 == fingerprint(content_of(waiting[r.subject_id]))
    }


async def due_to_publish(session: AsyncSession, until: date) -> list[tuple[ContentOutput, str]]:
    """Planned content that is not online yet, and what it waits for."""
    rows = list(
        await session.scalars(
            select(ContentOutput)
            .where(ContentOutput.planned_on <= until, ContentOutput.state.in_(OPEN))
            .order_by(ContentOutput.planned_on, ContentOutput.id)
        )
    )
    approvals = await approvals_of(session, rows)
    found = []
    for row in rows:
        request = approvals.get(row.id)
        if request and request.state == ApprovalState.APPROVED:
            why = "Approved: publish it and record the link"
        elif request and request.state == ApprovalState.PENDING:
            why = "Planned, but still waiting for approval"
        else:
            why = "Planned, but not ready"
        found.append((row, f"{CHANNELS[row.channel].label}. {why}"))
    return found


class Studio:
    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings

    def _log(self, action: str, entity: Any, changes: dict | None = None, reason=None) -> None:
        kind = entity.__tablename__.removesuffix("s")
        record(self.session, self.by, f"content.{action}", kind, entity.id, changes, reason)

    # -- finding things ----------------------------------------------------------

    async def run(self, run_id: int) -> ContentRun:
        run = await self.session.get(ContentRun, run_id, populate_existing=True)
        if run is None:
            raise LookupError(f"No content brief {run_id}")
        return run

    async def output(self, output_id: int, *, hold: bool = False) -> ContentOutput:
        query = (
            select(ContentOutput)
            .where(ContentOutput.id == output_id)
            .execution_options(populate_existing=True)
        )
        if hold:
            query = query.with_for_update(of=ContentOutput)
        if (output := await self.session.scalar(query)) is None:
            raise LookupError(f"No content {output_id}")
        return output

    # -- briefs --------------------------------------------------------------------

    async def _check_brief(self, values: dict[str, Any]) -> list[tuple[Format, str]]:
        if values["angle"] not in ANGLES:
            raise ContentError("Choose one of the listed angles")
        if values["theme"] not in THEMES:
            raise ContentError("Choose one of the listed themes")
        if unknown := [c for c in values["channels"] if c not in CHANNELS]:
            raise ContentError(f"Not a platform we write for: {', '.join(unknown)}")
        product = values.get("product_id")
        if product and await self.session.get(Product, product) is None:
            raise ContentError("That product does not exist")
        wanted = slots(values["formats"], values["channels"])
        for fmt in values["formats"]:
            if not any(f == fmt for f, _ in wanted):
                able = ", ".join(c.label for c in CHANNELS.values() if fmt in c.formats)
                raise ContentError(
                    f"To make this, choose one of its platforms: {able} ({fmt.replace('_', ' ')})"
                )
        for key in values["channels"]:
            if not any(c == key for _, c in wanted):
                able = " or ".join(f.replace("_", " ") for f in CHANNELS[key].formats)
                raise ContentError(f"For {CHANNELS[key].label}, also choose: {able}")
        if len(wanted) > MAX_OUTPUTS:
            raise ContentError(f"That is {len(wanted)} pieces; one brief makes up to {MAX_OUTPUTS}")
        return wanted

    async def create(self, values: dict[str, Any]) -> ContentRun:
        wanted = await self._check_brief(values)
        run = ContentRun(created_by=self.by.name, facts=[], **values)
        run.outputs = [ContentOutput(format=f, channel=c, results=[]) for f, c in wanted]
        self.session.add(run)
        await self.session.flush()
        self._log("brief_added", run, {"topic": {"to": run.topic}, "outputs": {"to": len(wanted)}})
        return run

    async def change_brief(self, run: ContentRun, values: dict[str, Any]) -> None:
        """Later drafts follow the new brief. Text that is approved keeps its own."""
        if any(o.state in (OutputState.SUBMITTED, OutputState.PUBLISHED) for o in run.outputs):
            raise ContentError(
                "Part of this is approved, waiting for approval or published. Add a new brief."
            )
        await self._check_brief(
            {k: values.get(k, getattr(run, k)) for k in ("angle", "theme", "formats", "channels",
                                                         "product_id")}
        )  # fmt: skip
        changes = apply_changes(run, values)
        if changes:
            self._log("brief_changed", run, changes)
        await self.session.flush()

    # -- writing ---------------------------------------------------------------------

    async def gather(self, run: ContentRun) -> dict[str, Any]:
        """The facts a text may rest on, kept with the brief, and the parts of a draft."""
        profile = await load_profile(self.session, self.settings)
        facts = [
            {
                "key": key,
                "text": f"{CATALOGUE[key][0]}: {_plain(known.value)}",
                "source": known.source_url,
                "checked": known.verified,
                "kind": "company",
            }
            for key in _PUBLIC
            if (known := profile.get(key))
        ]
        query = select(Product).where(Product.is_active).order_by(Product.id)
        if run.product_id:
            query = query.where(Product.id == run.product_id)
        products = list(await self.session.scalars(query))
        claims = [c.statement for p in products for c in p.claims if c.verified_at]
        facts += [{"text": c, "source": None, "checked": True, "kind": "company"} for c in claims]
        run.facts = facts
        named = products[0].name if run.product_id and products else None
        return {
            "name": profile.value("legal_name", ""),
            "product": named or profile.value("product", ""),
            "sectors": profile.value("sectors", []),
            # Without a chosen product the claims stay on the fact sheet only.
            "claims": claims[:4] if run.product_id else [],
        }

    async def baseline(self, output: ContentOutput) -> str:
        company = await self.gather(output.run)
        return first_draft(output.run, output.format, output.channel, company)

    async def store(self, output_id: int, version: int, text: str, writer: str, note: str) -> None:
        output = await self.output(output_id, hold=True)
        if output.version != version or output.state not in OPEN:
            raise ContentError("Someone changed this while it was being written. Nothing was kept.")
        changes = apply_changes(
            output,
            {
                "title": output.title or output.run.topic,
                "body": text,
                "written_by": writer,
                "note": note or None,
                "state": OutputState.DRAFT,
            },
        )
        await self._withdraw(output)
        self._log("written", output, changes)
        await self.session.flush()

    async def edit(self, output: ContentOutput, values: dict[str, Any], version: int) -> None:
        """Change the text or the date. A changed text needs approval again."""
        if output.version != version:
            raise ContentError("Someone else changed this. Reload and try again.")
        if output.state not in OPEN:
            raise ContentError(f"This is {output.state.value} and can no longer change")
        changes = apply_changes(output, values)
        if {"title", "body"} & set(changes):
            await self._withdraw(output)
            output.state = OutputState.DRAFT
            output.written_by, output.note = self.by.name, None
        if changes:
            self._log("changed", output, changes)
        await self.session.flush()

    async def _withdraw(self, output: ContentOutput) -> None:
        await ApprovalService(self.session).withdraw(
            action=ACTION, subject_type="content_output", subject_id=output.id
        )

    # -- approval and publishing --------------------------------------------------------

    async def submit(self, output: ContentOutput) -> ApprovalRequest:
        if output.state not in (OutputState.DRAFT, OutputState.SUBMITTED):
            raise ContentError("There is no draft to approve")
        found = findings(output)
        if found.problems:
            raise ContentError("Before approval: " + "; ".join(found.problems))
        if output.format == Format.CAROUSEL:
            # Shows now, not on the day, that a slide has too much on it.
            await draw(output, approved=True)
        output.state = OutputState.SUBMITTED
        await self.session.flush()
        label = CHANNELS[output.channel].label
        request = await ApprovalService(self.session).request(
            action=ACTION,
            permission="marketing.approve",
            subject_type="content_output",
            subject_id=output.id,
            content=content_of(output),
            summary=f"Publish on {label}: {output.title}",
            by=self.by,
        )
        if request.state == ApprovalState.PENDING:
            self._log("submitted", output, {"warnings": {"to": found.warnings}})
        return request

    async def published(self, output: ContentOutput, on: date, url: str | None) -> None:
        """Record that a person put it online. Spends the approval of this exact text."""
        if on > today():
            raise ContentError("The date is in the future. Record it once it is online.")
        if output.state == OutputState.PUBLISHED:
            changes = apply_changes(output, {"published_on": on, "published_url": url})
            self._log("publication_corrected", output, changes)
            return
        if output.state != OutputState.SUBMITTED:
            raise ContentError("Only an approved text may be published")
        await ApprovalService(self.session).consume(
            action=ACTION,
            subject_type="content_output",
            subject_id=output.id,
            content=content_of(output),
        )
        changes = apply_changes(
            output,
            {
                "published_on": on,
                "published_url": url,
                "published_by": self.by.name,
                "state": OutputState.PUBLISHED,
            },
        )
        self._log("published", output, changes)
        await self.session.flush()

    async def cancel(self, output: ContentOutput, reason: str) -> None:
        if output.state not in OPEN:
            raise ContentError(f"This is already {output.state.value}")
        await self._withdraw(output)
        changes = apply_changes(output, {"state": OutputState.CANCELLED, "note": reason})
        self._log("cancelled", output, changes, reason)
        await self.session.flush()

    # -- results ----------------------------------------------------------------------------

    async def measure(self, output: ContentOutput, on: date, values: dict[str, Any]) -> None:
        """Totals read off the platform on a day. The same day again corrects them."""
        if output.state != OutputState.PUBLISHED:
            raise ContentError("Record results once it is published")
        if not output.published_on <= on <= today():
            raise ContentError("Give a date between publication and today")
        if all(values.get(m) is None for m in MEASURES):
            raise ContentError("Give at least one figure")
        held = next((r for r in output.results if r.on_date == on), None)
        if held is None:
            held = ContentResult(output_id=output.id, on_date=on, entered_by=self.by.name)
            self.session.add(held)
            output.results.append(held)
        changes = apply_changes(held, {**values, "entered_by": self.by.name})
        self._log("measured", output, {"on": {"to": on}, **changes})
        await self.session.flush()

    # -- plans ------------------------------------------------------------------------------

    async def add_plan(self, values: dict[str, Any]) -> ContentPlan:
        await self._check_brief(values)
        plan = ContentPlan(created_by=self.by.name, **values)
        self.session.add(plan)
        await self.session.flush()
        self._log("plan_added", plan, {"name": {"to": plan.name}})
        return plan

    async def change_plan(self, plan: ContentPlan, values: dict[str, Any]) -> None:
        merged = {
            k: values.get(k, getattr(plan, k))
            for k in ("angle", "theme", "formats", "channels", "product_id")
        }
        await self._check_brief(merged)
        changes = apply_changes(plan, values)
        if "topics" in changes:
            # A changed list starts from the first topic nobody has written about.
            done = set((changes["topics"]["from"] or [])[: plan.used])
            plan.topics = sorted(plan.topics, key=lambda t: t not in done)
            plan.used = sum(t in done for t in plan.topics)
        if changes:
            self._log("plan_changed", plan, changes)
        await self.session.flush()

    async def start_due(self, on: date) -> list[ContentRun]:
        """A brief for each plan whose day has come, with its next topic."""
        plans = await self.session.scalars(
            select(ContentPlan)
            .where(ContentPlan.is_active, ContentPlan.next_on <= on)
            .order_by(ContentPlan.id)
            .with_for_update(skip_locked=True)
        )
        made = []
        for plan in plans:
            if plan.used >= len(plan.topics):
                # Repeating old topics would be worse than stopping.
                plan.is_active = False
                self._log("plan_finished", plan)
                continue
            same = ("angle", "audience", "call_to_action", "link", "instructions", "theme",
                    "formats", "channels", "product_id")  # fmt: skip
            values = {k: getattr(plan, k) for k in same}
            run = await self.create(
                {**values, "topic": plan.topics[plan.used], "plan_id": plan.id, "points": []}
            )
            plan.used += 1
            # Days missed while the system was off are not caught up all at once.
            plan.next_on = max(plan.next_on, on) + timedelta(days=plan.every_days)
            made.append(run)
        await self.session.flush()
        return made


def _plain(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


async def write(
    maker: async_sessionmaker,
    settings: Settings,
    by: Principal,
    output_id: int,
    *,
    model: LanguageModel | None = None,
    instruction: str | None = None,
) -> None:
    """Have the content writer draft one output. A failure is kept with it."""
    from src.agents.runner import run_agent

    inputs = {"output_id": output_id} | ({"instruction": instruction} if instruction else {})
    try:
        await run_agent(maker, settings, by, "content-writer", inputs, model=model)
    except (ContentError, LookupError):
        raise
    except Exception as exc:
        async with maker() as session:
            output = await Studio(session, by, settings).output(output_id, hold=True)
            if output.state == OutputState.PENDING:
                output.state = OutputState.FAILED
            if output.state in OPEN:
                output.note = f"Writing failed: {str(exc)[:500] or type(exc).__name__}"
            await session.commit()
        raise


async def prepare(
    maker: async_sessionmaker, settings: Settings, model: LanguageModel | None
) -> dict[str, int]:
    """The daily job: start what is planned, and write what was left unwritten."""
    async with maker() as session:
        made = await Studio(session, WRITER, settings).start_due(today())
        await session.commit()
        waiting = list(
            await session.scalars(
                select(ContentOutput.id)
                .where(ContentOutput.state.in_([OutputState.PENDING, OutputState.FAILED]))
                .order_by(ContentOutput.id)
                .limit(50)
            )
        )
    counts = {"briefs": len(made), "written": 0, "failed": 0}
    for output_id in waiting:
        try:
            await write(maker, settings, WRITER, output_id, model=model)
            counts["written"] += 1
        except Exception as exc:  # noqa: BLE001 - one failure must not stop the others
            counts["failed"] += 1
            logger.warning("Content not written", output_id=output_id, error=type(exc).__name__)
    return counts


async def summary(session: AsyncSession) -> dict[str, Any]:
    """Totals by platform, from the latest figures recorded for each output."""
    latest = (
        select(ContentResult)
        .distinct(ContentResult.output_id)
        .order_by(ContentResult.output_id, ContentResult.on_date.desc())
        .subquery()
    )
    totals = [func.sum(latest.c[m]).label(m) for m in MEASURES]
    rows = await session.execute(
        select(ContentOutput.channel, func.count(ContentOutput.id).label("published"),
               func.count(latest.c.id).label("measured"), *totals)
        .outerjoin(latest, latest.c.output_id == ContentOutput.id)
        .where(ContentOutput.state == OutputState.PUBLISHED)
        .group_by(ContentOutput.channel)
        .order_by(func.count(ContentOutput.id).desc(), ContentOutput.channel)
    )  # fmt: skip
    channels = [{**r._mapping, "label": CHANNELS[r.channel].label} for r in rows]
    states = await session.execute(
        select(ContentOutput.state, func.count()).group_by(ContentOutput.state)
    )
    return {"channels": channels, "states": {state.value: n for state, n in states}}
