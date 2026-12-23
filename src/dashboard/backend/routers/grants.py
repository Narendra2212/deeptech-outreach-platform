"""Grants: what was found, and applications from checklist to money spent."""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import select

from src.config.constants import OpportunityType
from src.config.settings import get_settings
from src.core.audit import json_safe, record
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
    refusals,
    sent,
)
from src.dashboard.backend.routers.core import approval_out
from src.database.models import Opportunity
from src.grants.applications import Applications, assess, save_discovered, summary
from src.grants.extraction import parse_grant_page
from src.grants.models import GrantApplication, GrantState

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


def found_out(row: Opportunity) -> dict[str, Any]:
    assessment = assess(row, get_settings()).as_dict()
    return json_safe(
        {
            "id": row.id,
            "is_verified": row.is_verified,
            "last_read_at": row.last_scraped_at,
            "assessment": assessment,
            **assessment["grant"],
        }
    )


@router.get("/found")
async def list_found(session: Session, limit: Limit = 100, offset: Offset = 0):
    """Programmes found on funders' sites, best fit first. None is confirmed."""
    query = select(Opportunity).where(
        Opportunity.opportunity_type == OpportunityType.GRANT, Opportunity.is_active
    )
    order = [
        Opportunity.opportunity_score.desc().nulls_last(),
        Opportunity.application_closes.asc().nulls_last(),
        Opportunity.id,
    ]
    total, rows = await page(session, query, order, limit, offset)
    return {"total": total, "items": [found_out(r) for r in rows]}


@router.post("/found", status_code=201)
async def read_page(payload: PageIn, session: Session, caller: Caller):
    """Read a pasted programme page the way the weekly search does."""
    settings = get_settings()
    grant = parse_grant_page(**payload.model_dump(), known_sectors=settings.company_sectors)
    await save_discovered(session, [grant], settings)
    row = await session.scalar(
        select(Opportunity).where(
            Opportunity.opportunity_type == OpportunityType.GRANT,
            Opportunity.application_url == payload.source_url[:500],
        )
    )
    record(session, caller, "grant.page_read", "opportunity", row.id)
    await session.commit()
    await session.refresh(row)
    return found_out(row)


@router.post("/found/{opportunity_id}/dismiss")
async def dismiss(opportunity_id: int, session: Session, caller: Caller):
    row = await find(session, Opportunity, opportunity_id)
    if row.opportunity_type != OpportunityType.GRANT:
        raise HTTPException(status_code=404, detail=f"No grant {opportunity_id}")
    row.is_active = False
    record(session, caller, "grant.dismissed", "opportunity", row.id)
    await session.commit()
    return {"id": opportunity_id, "is_active": False}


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
        await service.update(item, sent(payload, "programme", "funder", "currency", "source_url"))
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
