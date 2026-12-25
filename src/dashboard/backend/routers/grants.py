"""Grants: what was found, and applications from checklist to money spent."""

import asyncio
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy import func, or_, select

from src.company.profile import load_profile
from src.config.constants import OpportunityType
from src.config.settings import get_settings
from src.core.audit import apply_changes, json_safe, record
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    Currency,
    In,
    Limit,
    Link,
    Money,
    Offset,
    Short,
    Text,
    find,
    out,
    page,
    patch_of,
    read_upload,
    refusals,
    sent,
)
from src.dashboard.backend.routers.core import approval_out
from src.database.models import Opportunity
from src.grants.applications import Applications, GrantError, assess, summary
from src.grants.discovery import CrawlBudget
from src.grants.extraction import parse_grant_page
from src.grants.models import (
    FundingKind,
    GrantApplication,
    GrantDetail,
    GrantSource,
    GrantState,
    ProgrammeStatus,
    SourceKind,
)
from src.grants.programmes import (
    Programmes,
    Reader,
    eligibility_of,
    pdf_text,
    save_with_rules,
    search_sources,
    sources,
)
from src.grants.rules import RuleKind

router = APIRouter(prefix="/api/grants", tags=["grants"])

Reason = Annotated[str, Field(min_length=3, max_length=10_000)]
Amount = Annotated[Money, Field(gt=0)]


# -- programmes found ----------------------------------------------------------------


class PageIn(In):
    """A funder's page, pasted by a person."""

    name: Short
    source_url: Link
    text: Annotated[str, Field(min_length=20, max_length=200_000)]
    country: Annotated[str, Field(max_length=100)] | None = None


class EvidenceNoteIn(In):
    evidence: Reason


async def found_out(session, rows: list[Opportunity]) -> list[dict[str, Any]]:
    """Programmes with how relevant they are and, separately, whether we may apply."""
    settings = get_settings()
    profile = await load_profile(session, settings)
    eligibility = await eligibility_of(session, rows, settings)
    details = {
        d.opportunity_id: d
        for d in await session.scalars(
            select(GrantDetail).where(GrantDetail.opportunity_id.in_([r.id for r in rows]))
        )
    }
    shown = []
    for row in rows:
        assessment = assess(row, settings, profile).as_dict()
        detail = details.get(row.id)
        shown.append(
            json_safe(
                {
                    **assessment.pop("grant"),
                    "id": row.id,
                    "name": row.name,
                    "country": row.country if row.country != "unknown" else None,
                    "deadline": row.application_closes,
                    "opens_on": row.application_opens,
                    "is_rolling": row.is_rolling,
                    "currency": row.funding_currency,
                    "funding_min": detail.amount_min if detail else None,
                    "funding_max": detail.amount_max if detail else None,
                    "is_verified": row.is_verified,
                    "last_read_at": row.last_scraped_at,
                    "assessment": assessment,
                    "eligibility": eligibility[row.id].as_dict(),
                    "detail": out(detail) if detail else None,
                }
            )
        )
    return shown


FoundOrder = Literal["relevance", "closing", "newest"]


@router.get("/found")
async def list_found(
    session: Session,
    limit: Limit = 100,
    offset: Offset = 0,
    q: Annotated[str | None, Query(max_length=200)] = None,
    country: Annotated[str | None, Query(max_length=100)] = None,
    kind: FundingKind | None = None,
    status: ProgrammeStatus | None = None,
    open_only: bool = False,
    order: FoundOrder = "relevance",
):
    """Programmes found or added. The list covers the sources read, not everything."""
    query = (
        select(Opportunity)
        .outerjoin(GrantDetail, GrantDetail.opportunity_id == Opportunity.id)
        .where(Opportunity.opportunity_type == OpportunityType.GRANT, Opportunity.is_active)
    )
    if q:
        query = query.where(
            or_(
                Opportunity.name.icontains(q, autoescape=True),
                GrantDetail.funder.icontains(q, autoescape=True),
            )
        )
    if country:
        query = query.where(func.lower(Opportunity.country) == country.strip().lower())
    if kind:
        query = query.where(GrantDetail.funding_kind == kind)
    if status:
        query = query.where(GrantDetail.status == status)
    if open_only:
        query = query.where(
            Opportunity.is_rolling
            | Opportunity.application_closes.is_(None)
            | (Opportunity.application_closes >= date.today())
        )
    first = {
        "relevance": Opportunity.opportunity_score.desc().nulls_last(),
        "closing": Opportunity.application_closes.asc().nulls_last(),
        "newest": Opportunity.id.desc(),
    }[order]
    by = [first, Opportunity.application_closes.asc().nulls_last(), Opportunity.id]
    total, rows = await page(session, query, by, limit, offset)
    return {"total": total, "items": await found_out(session, rows)}


async def _keep(session, caller, grant) -> dict[str, Any]:
    await save_with_rules(session, [grant], get_settings())
    row = await session.scalar(
        select(Opportunity).where(
            Opportunity.opportunity_type == OpportunityType.GRANT,
            Opportunity.application_url == grant.source_url[:500],
        )
    )
    record(session, caller, "grant.page_read", "opportunity", row.id)
    await session.commit()
    return (await found_out(session, [row]))[0]


@router.post("/found", status_code=201)
async def read_page(payload: PageIn, session: Session, caller: Caller):
    """Read a pasted programme page the way the weekly search does."""
    known = get_settings().company_sectors
    return await _keep(
        session, caller, parse_grant_page(**payload.model_dump(), known_sectors=known)
    )


@router.post("/found/pdf", status_code=201)
async def read_pdf(
    request: Request,
    session: Session,
    caller: Caller,
    name: Annotated[str, Query(min_length=1, max_length=300)],
    source_url: Annotated[str, Query(pattern=r"^https?://", max_length=1000)],
    country: Annotated[str | None, Query(max_length=100)] = None,
):
    """Read a funder's PDF guidelines, sent as the request body."""
    content, _ = await read_upload(request, "guidelines.pdf")
    async with refusals():
        if not content.startswith(b"%PDF"):
            raise GrantError("This file is not a PDF")
        text = await asyncio.to_thread(pdf_text, content)
        known = get_settings().company_sectors
        return await _keep(
            session,
            caller,
            parse_grant_page(
                name=name, source_url=source_url, text=text, country=country, known_sectors=known
            ),
        )


class DetailIn(In):
    name: Annotated[str, Field(min_length=1, max_length=500)]
    funder: Short | None = None
    jurisdiction: Annotated[str, Field(max_length=200)] | None = None
    funding_kind: FundingKind
    status: ProgrammeStatus
    currency: Currency
    amount_min: Money | None = None
    amount_max: Money | None = None
    opens_on: date | None = None
    closes_on: date | None = None
    is_rolling: bool
    matching: Text | None = None
    eligible_expenses: Text | None = None
    excluded_expenses: Text | None = None
    apply_url: Link | None = None
    guidelines_url: Link | None = None
    required_documents: Text | None = None
    contact: Text | None = None


DetailPatch = patch_of(DetailIn)


class RuleIn(In):
    kind: RuleKind
    #: A list, a number or nothing, depending on the kind.
    value: Any = None
    quote: Annotated[str, Field(min_length=3, max_length=5000)]
    is_mandatory: bool = True


class ConfirmIn(In):
    value: Any = None


class RulingIn(In):
    is_met: bool
    evidence: Reason


class WhyIn(In):
    reason: Reason


async def _programme(session, caller, opportunity_id: int) -> tuple[Programmes, Opportunity]:
    desk = Programmes(session, caller, get_settings())
    return desk, await desk.get(opportunity_id)


async def _one_found(session, row: Opportunity, desk: Programmes) -> dict[str, Any]:
    await session.commit()
    await session.refresh(row)
    shown = (await found_out(session, [row]))[0]
    return shown | {"rules": [out(r) for r in await desk.rules(row)]}


@router.get("/found/{opportunity_id}")
async def get_found(opportunity_id: int, session: Session, caller: Caller):
    async with refusals():
        desk, row = await _programme(session, caller, opportunity_id)
        return await _one_found(session, row, desk)


@router.patch("/found/{opportunity_id}")
async def change_found(opportunity_id: int, payload: DetailPatch, session: Session, caller: Caller):
    values = sent(payload, "name", "funding_kind", "status", "currency", "is_rolling")
    async with refusals():
        desk, row = await _programme(session, caller, opportunity_id)
        await desk.update(row, values)
        return await _one_found(session, row, desk)


@router.post("/found/{opportunity_id}/verify")
async def verify_found(
    opportunity_id: int, payload: EvidenceNoteIn, session: Session, caller: Caller
):
    """Record that a person compared this with the funder's page today."""
    async with refusals():
        desk, row = await _programme(session, caller, opportunity_id)
        await desk.verify(row, payload.evidence)
        return await _one_found(session, row, desk)


@router.post("/found/{opportunity_id}/rules", status_code=201)
async def add_rule(opportunity_id: int, payload: RuleIn, session: Session, caller: Caller):
    async with refusals():
        desk, row = await _programme(session, caller, opportunity_id)
        await desk.add_rule(row, **payload.model_dump())
        return await _one_found(session, row, desk)


@router.post("/found/{opportunity_id}/rules/{rule_id}/confirm")
async def confirm_rule(
    opportunity_id: int, rule_id: int, payload: ConfirmIn, session: Session, caller: Caller
):
    async with refusals():
        desk, row = await _programme(session, caller, opportunity_id)
        await desk.confirm_rule(row, await desk.rule(row, rule_id), payload.value)
        return await _one_found(session, row, desk)


@router.post("/found/{opportunity_id}/rules/{rule_id}/ruling")
async def rule_on(
    opportunity_id: int, rule_id: int, payload: RulingIn, session: Session, caller: Caller
):
    async with refusals():
        desk, row = await _programme(session, caller, opportunity_id)
        await desk.rule_on(row, await desk.rule(row, rule_id), payload.is_met, payload.evidence)
        return await _one_found(session, row, desk)


@router.post("/found/{opportunity_id}/rules/{rule_id}/remove")
async def drop_rule(
    opportunity_id: int, rule_id: int, payload: WhyIn, session: Session, caller: Caller
):
    async with refusals():
        desk, row = await _programme(session, caller, opportunity_id)
        await desk.drop_rule(row, await desk.rule(row, rule_id), payload.reason)
        return await _one_found(session, row, desk)


@router.post("/found/{opportunity_id}/dismiss")
async def dismiss(opportunity_id: int, session: Session, caller: Caller):
    async with refusals():
        _, row = await _programme(session, caller, opportunity_id)
    row.is_active = False
    record(session, caller, "grant.dismissed", "opportunity", row.id)
    await session.commit()
    return {"id": opportunity_id, "is_active": False}


# -- where programmes are looked for ---------------------------------------------------


class GrantSourceIn(In):
    name: Short
    url: Link
    kind: SourceKind
    country: Annotated[str, Field(min_length=1, max_length=100)]
    is_enabled: bool = True


SourcePatch = patch_of(GrantSourceIn)


@router.get("/sources")
async def list_sources(session: Session):
    rows = await sources(session)
    await session.commit()
    return {"items": [out(r) for r in rows]}


@router.post("/sources", status_code=201)
async def add_source(payload: GrantSourceIn, session: Session, caller: Caller):
    await sources(session)
    async with refusals():
        row = GrantSource(**payload.model_dump())
        session.add(row)
        await session.flush()
        record(session, caller, "grant.source_added", "grant_source", row.id)
        await session.commit()
    return out(row)


@router.patch("/sources/{source_id}")
async def change_source(source_id: int, payload: SourcePatch, session: Session, caller: Caller):
    row = await find(session, GrantSource, source_id)
    async with refusals():
        changes = apply_changes(row, sent(payload, *GrantSourceIn.model_fields))
        if changes:
            record(session, caller, "grant.source_changed", "grant_source", row.id, changes)
        await session.commit()
        await session.refresh(row)
    return out(row)


@router.post("/sources/{source_id}/read")
async def read_source(source_id: int, session: Session, caller: Caller):
    """Read one source now. A few pages only; the weekly search reads more."""
    row = await find(session, GrantSource, source_id)
    settings = get_settings()
    budget = CrawlBudget(
        max_pages_per_portal=5, max_total_pages=7, min_interval_seconds=settings.crawl_delay
    )
    record(session, caller, "grant.source_read", "grant_source", row.id)
    counts = await search_sources(
        session, settings, reader=Reader(settings, budget=budget), only=row.id
    )
    await session.refresh(row)
    return counts | {"source": out(row)}


# -- applications ---------------------------------------------------------------------


class ApplicationIn(In):
    programme: Annotated[str, Field(min_length=1, max_length=500)]
    funder: Short
    source_url: Link
    last_verified_on: date | None = None
    closes_on: date | None = None
    owner_id: int | None = None
    currency: Currency = "INR"
    amount_requested: Amount | None = None
    draft: Annotated[str, Field(max_length=200_000)] | None = None
    project: Annotated[str, Field(max_length=140)] | None = None


ApplicationPatch = patch_of(ApplicationIn)


class StartIn(patch_of(ApplicationIn)):  # type: ignore[misc]
    opportunity_id: int | None = None


class RequirementIn(In):
    text: Annotated[str, Field(min_length=3, max_length=5000)]
    is_mandatory: bool = True


class EvidenceIn(In):
    evidence: Text | None


class BudgetLineIn(In):
    category: Annotated[str, Field(min_length=1, max_length=200)]
    amount: Amount


class BudgetIn(In):
    lines: Annotated[list[BudgetLineIn], Field(max_length=100)]


class SubmissionIn(In):
    submitted_on: date
    reference: Short
    acknowledgement: Reason


class QuestionIn(In):
    question: Reason
    answer_by: date | None = None


class AnswerIn(In):
    answer: Reason


class OutcomeIn(In):
    outcome: GrantState
    note: Reason
    amount_awarded: Amount | None = None
    agreement: Text | None = None


class MilestoneIn(In):
    title: Short
    due_on: date
    amount: Amount | None = None


class CompletionIn(In):
    evidence: Reason
    completed_on: date


class InstalmentIn(In):
    amount: Amount
    received_on: date
    bank_reference: Short


class ExpenseIn(In):
    budget_line_id: int
    amount: Amount
    spent_on: date
    document: Short


class CloseIn(In):
    note: Reason


def _service(session, caller) -> Applications:
    return Applications(session, caller, get_settings())


def application_out(service: Applications, item: GrantApplication) -> dict[str, Any]:
    return out(
        item,
        checklist=[out(r) for r in item.checklist],
        budget=[out(b) for b in item.budget],
        milestones=[out(m) for m in item.milestones],
        expenses=[out(e) for e in item.expenses],
        gaps=service.gaps(item) if item.state == GrantState.PREPARING else [],
        utilisation=service.utilisation(item),
    )


async def _done(session, service: Applications, item: GrantApplication) -> dict[str, Any]:
    """Commit, and answer with what is now stored."""
    await session.commit()
    await session.refresh(item)
    return application_out(service, item)


@router.get("/summary")
async def grant_summary(session: Session):
    return await summary(session)


@router.get("/applications")
async def list_applications(session: Session, state: GrantState | None = None):
    query = select(GrantApplication).order_by(
        GrantApplication.closes_on.asc().nulls_last(), GrantApplication.id
    )
    if state:
        query = query.where(GrantApplication.state == state)
    rows = list(await session.scalars(query))
    return {
        "total": len(rows),
        "items": [
            out(r, met=sum(bool(c.evidence) for c in r.checklist), conditions=len(r.checklist))
            for r in rows
        ],
    }


@router.post("/applications", status_code=201)
async def start(payload: StartIn, session: Session, caller: Caller):
    values = payload.model_dump(exclude_none=True)
    found = values.pop("opportunity_id", None)
    service = _service(session, caller)
    if not found and not (values.get("programme") and values.get("funder")):
        raise HTTPException(status_code=422, detail="Give the programme and the funder")
    async with refusals():
        opportunity = await find(session, Opportunity, found) if found else None
        item = await service.start(opportunity, **values)
        return await _done(session, service, item)


@router.get("/applications/{application_id}")
async def get_application(application_id: int, session: Session, caller: Caller):
    service = _service(session, caller)
    async with refusals():
        return application_out(service, await service.get(application_id))


@router.patch("/applications/{application_id}")
async def change(
    application_id: int, payload: ApplicationPatch, session: Session, caller: Caller  # type: ignore
):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        values = sent(payload, "programme", "funder", "currency", "source_url")
        if "draft" in values and values["draft"] != item.draft:
            # Written as one text from here on. The sections would no longer say the same.
            values |= {"sections": None, "review": None}
        await service.update(item, values)
        return await _done(session, service, item)


@router.post("/applications/{application_id}/requirements", status_code=201)
async def add_requirement(
    application_id: int, payload: RequirementIn, session: Session, caller: Caller
):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.add_requirement(item, payload.text, payload.is_mandatory)
        return await _done(session, service, item)


@router.put("/applications/{application_id}/requirements/{requirement_id}")
async def meet_requirement(
    application_id: int, requirement_id: int, payload: EvidenceIn, session: Session, caller: Caller
):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.meet(item, requirement_id, payload.evidence)
        return await _done(session, service, item)


@router.delete("/applications/{application_id}/requirements/{requirement_id}")
async def remove_requirement(
    application_id: int, requirement_id: int, session: Session, caller: Caller
):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.remove_requirement(item, requirement_id)
        return await _done(session, service, item)


@router.put("/applications/{application_id}/budget")
async def set_budget(application_id: int, payload: BudgetIn, session: Session, caller: Caller):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.set_budget(item, [(line.category, line.amount) for line in payload.lines])
        return await _done(session, service, item)


@router.post("/applications/{application_id}/draft")
async def prepare_draft(application_id: int, session: Session, caller: Caller):
    """Write a first draft from recorded facts, marking what is missing."""
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.prepare_draft(item)
        return await _done(session, service, item)


@router.post("/applications/{application_id}/request-approval")
async def request_approval(application_id: int, session: Session, caller: Caller):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        request = await service.request_approval(item)
        await session.commit()
    return approval_out(request, caller)


@router.post("/applications/{application_id}/reopen")
async def reopen(application_id: int, session: Session, caller: Caller):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.reopen(item)
        return await _done(session, service, item)


@router.post("/applications/{application_id}/submission")
async def record_submission(
    application_id: int, payload: SubmissionIn, session: Session, caller: Caller
):
    """Record that a person submitted it. The platform never submits."""
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.record_submission(item, **payload.model_dump())
        return await _done(session, service, item)


@router.post("/applications/{application_id}/questions")
async def ask(application_id: int, payload: QuestionIn, session: Session, caller: Caller):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.clarify(item, payload.question, payload.answer_by)
        return await _done(session, service, item)


@router.post("/applications/{application_id}/answers")
async def answer(application_id: int, payload: AnswerIn, session: Session, caller: Caller):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.clarified(item, payload.answer)
        return await _done(session, service, item)


@router.post("/applications/{application_id}/outcome")
async def decide(application_id: int, payload: OutcomeIn, session: Session, caller: Caller):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.decide(
            item,
            payload.outcome,
            payload.note,
            amount_awarded=payload.amount_awarded,
            agreement=payload.agreement,
        )
        return await _done(session, service, item)


@router.post("/applications/{application_id}/milestones", status_code=201)
async def add_milestone(
    application_id: int, payload: MilestoneIn, session: Session, caller: Caller
):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.add_milestone(item, **payload.model_dump())
        return await _done(session, service, item)


@router.post("/applications/{application_id}/milestones/{milestone_id}/complete")
async def complete_milestone(
    application_id: int, milestone_id: int, payload: CompletionIn, session: Session, caller: Caller
):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.complete_milestone(item, milestone_id, payload.evidence, payload.completed_on)
        return await _done(session, service, item)


@router.post("/applications/{application_id}/milestones/{milestone_id}/received")
async def receive(
    application_id: int, milestone_id: int, payload: InstalmentIn, session: Session, caller: Caller
):
    service = _service(session, caller)
    async with refusals():
        item = await _locked(session, service, application_id)
        await service.receive(item, milestone_id, **payload.model_dump())
        return await _done(session, service, item)


@router.post("/applications/{application_id}/expenses", status_code=201)
async def spend(application_id: int, payload: ExpenseIn, session: Session, caller: Caller):
    service = _service(session, caller)
    async with refusals():
        item = await _locked(session, service, application_id)
        await service.spend(item, **payload.model_dump())
        return await _done(session, service, item)


async def _locked(session, service: Applications, application_id: int) -> GrantApplication:
    """One at a time, so two entries cannot both use the last of a budget."""
    await session.execute(
        select(GrantApplication.id).where(GrantApplication.id == application_id).with_for_update()
    )
    return await service.get(application_id)


@router.post("/applications/{application_id}/close")
async def close(application_id: int, payload: CloseIn, session: Session, caller: Caller):
    service = _service(session, caller)
    async with refusals():
        item = await service.get(application_id)
        await service.close(item, payload.note)
        return await _done(session, service, item)
