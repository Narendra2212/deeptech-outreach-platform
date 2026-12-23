"""Investors, rounds, outreach, meetings, diligence, commitments and data room.

Drafting, approving and queueing a message are separate steps, and nothing here
sends mail: the worker does, once a message is approved and queued.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from html import escape
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import Field, model_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import undefer

from src.config.constants import (
    ClaimStatus,
    CommitmentStatus,
    InvestmentStage,
    MessageState,
    RoundStatus,
    TargetStage,
)
from src.config.settings import get_settings
from src.core.audit import apply_changes, json_safe, record
from src.core.models import User
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    Currency,
    In,
    Limit,
    Link,
    Money,
    Offset,
    Short,
    SourceIn,
    Text,
    as_download,
    find,
    mailbox,
    messages_out,
    out,
    page,
    patch_of,
    read_upload,
    refusals,
    search_provider,
    sender_name,
    sent,
)
from src.dashboard.backend.routers.core import approval_out
from src.database.models import (
    Commitment,
    DiligenceRequest,
    FundraisingRound,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
    OutreachMessage,
    ResearchClaim,
    WarmIntroduction,
)
from src.database.types import utcnow
from src.investors import dataroom
from src.investors.dataroom import DataRoom
from src.investors.desk import InvestorDesk, InvestorError, known_facts
from src.investors.models import (
    DataRoomFile,
    DataRoomLink,
    DataRoomView,
    FileAccess,
    InvestorActivity,
)
from src.investors.outreach import InvestorOutreach, Purpose, sync_sent
from src.sales.enums import ActivityKind, LawfulBasis, ReplyClass

router = APIRouter(prefix="/api/fundraising", tags=["fundraising"])
public_router = APIRouter(prefix="/api/public", tags=["public"])

Reason = Annotated[str, Field(min_length=3, max_length=5000)]
Day = Annotated[int, Field(ge=1, le=dataroom.MAX_DAYS)]


def _desk(session, caller) -> InvestorDesk:
    return InvestorDesk(session, caller, get_settings())


def _naive(moment: datetime) -> datetime:
    """Times are stored in UTC without a zone. One must be given on the way in."""
    if moment.tzinfo is None:
        raise HTTPException(status_code=422, detail="Give the time zone with the time")
    from datetime import UTC

    return moment.astimezone(UTC).replace(tzinfo=None)


# -- rounds -----------------------------------------------------------------------


class Instrument(StrEnum):
    EQUITY = "equity"
    CCPS = "ccps"
    CCD = "ccd"
    SAFE = "safe"
    CONVERTIBLE_NOTE = "convertible_note"
    DEBT = "debt"
    UNDECIDED = "undecided"


class UseOfFunds(In):
    purpose: Short
    amount: Annotated[Money, Field(gt=0)]


class RoundIn(In):
    name: Short
    stage: InvestmentStage
    target_amount: Money | None = None
    minimum_check: Money | None = None
    maximum_check: Money | None = None
    currency: Currency = "INR"
    thesis: Text | None = None
    sectors: Annotated[list[Short], Field(max_length=20)] = []
    country: Annotated[str, Field(max_length=100)] | None = None
    instrument: Instrument | None = None
    #: What we assume before talking to investors. Never shown as agreed.
    valuation_assumption: Annotated[Money, Field(gt=0)] | None = None
    valuation_basis: Text | None = None
    use_of_funds: Annotated[list[UseOfFunds], Field(max_length=30)] = []
    terms: Text | None = None


RoundPatch = patch_of(RoundIn, "currency")


class RoundStatusIn(In):
    status: RoundStatus
    reason: Text | None = None


def _check_cheques(low, high) -> None:
    # A reversed pair would quietly spoil every score.
    if low is not None and high is not None and low > high:
        raise HTTPException(status_code=422, detail="minimum_check cannot exceed maximum_check")


def _check_plan(target, uses, valuation, basis) -> None:
    if uses and target is not None and sum(Decimal(str(u["amount"])) for u in uses) > target:
        raise HTTPException(status_code=422, detail="The uses add up to more than is being raised")
    if valuation is not None and not basis:
        raise HTTPException(status_code=422, detail="Say what the valuation assumption rests on")


@router.get("/rounds")
async def list_rounds(session: Session, status: RoundStatus | None = None):
    query = select(FundraisingRound).order_by(FundraisingRound.id.desc())
    if status:
        query = query.where(FundraisingRound.status == status)
    rows = list(await session.scalars(query))
    return {"total": len(rows), "items": [out(r) for r in rows]}


@router.post("/rounds", status_code=201)
async def add_round(payload: RoundIn, session: Session, caller: Caller):
    _check_cheques(payload.minimum_check, payload.maximum_check)
    values = payload.model_dump()
    values["use_of_funds"] = json_safe(values["use_of_funds"])
    _check_plan(
        payload.target_amount,
        values["use_of_funds"],
        payload.valuation_assumption,
        payload.valuation_basis,
    )
    round_ = FundraisingRound(**values, status=RoundStatus.PLANNING)
    session.add(round_)
    await session.flush()
    record(session, caller, "round.created", "fundraising_round", round_.id)
    await session.commit()
    await session.refresh(round_)
    return out(round_)


@router.get("/rounds/{round_id}")
async def get_round(round_id: int, session: Session):
    return out(await find(session, FundraisingRound, round_id))


@router.patch("/rounds/{round_id}")
async def change_round(
    round_id: int, payload: RoundPatch, session: Session, caller: Caller  # type: ignore
):
    round_ = await find(session, FundraisingRound, round_id)
    values = sent(payload, "name", "stage", "sectors")
    if values.get("use_of_funds") is not None:
        values["use_of_funds"] = json_safe(values["use_of_funds"])
    _check_plan(
        *(
            values.get(name, getattr(round_, name))
            for name in ("target_amount", "use_of_funds", "valuation_assumption", "valuation_basis")
        )
    )
    _check_cheques(
        values.get("minimum_check", round_.minimum_check),
        values.get("maximum_check", round_.maximum_check),
    )
    changes = apply_changes(round_, values)
    record(session, caller, "round.saved", "fundraising_round", round_.id, changes)
    await session.commit()
    await session.refresh(round_)
    return out(round_)


@router.post("/rounds/{round_id}/status")
async def move_round(round_id: int, payload: RoundStatusIn, session: Session, caller: Caller):
    round_ = await find(session, FundraisingRound, round_id)
    async with refusals():
        await _desk(session, caller).move_round(round_, payload.status, payload.reason)
        await session.commit()
    return out(round_)


@router.get("/rounds/{round_id}/progress")
async def round_progress(round_id: int, session: Session, caller: Caller):
    """Each step from interest to money received, on its own. Only signed money counts."""
    round_ = await find(session, FundraisingRound, round_id)
    desk = _desk(session, caller)
    progress = await desk.pipeline.progress(round_id)
    return json_safe(
        {
            "round_id": round_id,
            "currency": round_.currency,
            "target_amount": progress.target_amount,
            "soft_committed": progress.soft_committed,
            "hard_committed": progress.hard_committed,
            "received": progress.received,
            "amount_requested": progress.amount_requested,
            "amounts": {
                "verbal_interest": progress.amounts[CommitmentStatus.VERBAL],
                "soft_circles": progress.amounts[CommitmentStatus.SOFT_CIRCLED],
                "hard_commitments": progress.amounts[CommitmentStatus.HARD],
                "signed_not_received": progress.amounts[CommitmentStatus.SIGNED],
                "received": progress.received,
            },
            "remaining_against_hard": progress.remaining,
            "hard_pct": progress.hard_pct,
            "total_targets": progress.total_targets,
            "active_targets": progress.active_targets,
            "passed": progress.passed,
            "committed": progress.committed,
            "stage_counts": [{"stage": s.stage, "count": s.count} for s in progress.stage_counts],
        }
    ) | {"analytics": await desk.analytics(round_)}


@router.post("/rounds/{round_id}/discover")
async def discover(round_id: int, session: Session, caller: Caller):
    """Search the web for firms that may suit this round."""
    round_ = await find(session, FundraisingRound, round_id)
    async with refusals():
        result = await _desk(session, caller).discover(round_, search_provider())
        await session.commit()
    return result


@router.post("/rounds/{round_id}/rank")
async def rank(round_id: int, session: Session, caller: Caller):
    round_ = await find(session, FundraisingRound, round_id)
    count = await _desk(session, caller).rank(round_)
    await session.commit()
    return {"scored": count}


# -- investors and people --------------------------------------------------------------


class FirmIn(SourceIn):
    name: Short
    investor_type: Annotated[str, Field(min_length=1, max_length=100)] = "unknown"
    website: Annotated[str, Field(max_length=500)] | None = None
    headquarters: Annotated[str, Field(max_length=300)] | None = None
    description: Text | None = None


FirmPatch = patch_of(FirmIn)


class NewFirmIn(FirmIn):
    allow_similar: bool = False


class PersonIn(In):
    full_name: Annotated[str, Field(min_length=1, max_length=200)]
    title: Annotated[str, Field(max_length=200)] | None = None
    city: Annotated[str, Field(max_length=200)] | None = None
    work_email: (
        Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=300)] | None
    ) = None
    linkedin_url: Annotated[str, Field(pattern=r"^https?://", max_length=500)] | None = None
    source_url: Link | None = None
    evidence: Text | None = None
    last_verified_on: date | None = None
    lawful_basis: LawfulBasis = LawfulBasis.NONE
    lawful_basis_note: Text | None = None


PersonPatch = patch_of(PersonIn)


class FactIn(In):
    field: Annotated[str, Field(max_length=100)]
    value: Any
    source_url: Link
    excerpt: Annotated[str, Field(max_length=500)] | None = None


class JudgeIn(In):
    verified: bool


class ImportIn(In):
    filename: Annotated[str, Field(min_length=1, max_length=140)]
    content: Annotated[str, Field(max_length=2_000_000)]
    round_id: int | None = None
    commit: bool = False


def _facts_out(facts: dict) -> list[dict[str, Any]]:
    return [
        json_safe(
            {
                "id": f.id,
                "field": name,
                "value": f.value,
                "is_verified": f.is_verified,
                "source_url": f.source_url,
                "excerpt": f.excerpt,
                "observed_at": f.observed_at,
            }
        )
        for name, f in sorted(facts.items())
    ]


@router.get("/investors")
async def list_firms(
    session: Session,
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Limit = 100,
    offset: Offset = 0,
):
    query = select(InvestorFirm)
    if q:
        query = query.where(
            or_(
                InvestorFirm.name.icontains(q, autoescape=True),
                InvestorFirm.website.icontains(q, autoescape=True),
            )
        )
    total, rows = await page(session, query, [InvestorFirm.name, InvestorFirm.id], limit, offset)
    return {"total": total, "items": [out(r) for r in rows]}


@router.post("/investors", status_code=201)
async def add_firm(payload: NewFirmIn, session: Session, caller: Caller):
    async with refusals():
        firm = await _desk(session, caller).create_firm(**payload.model_dump())
        await session.commit()
    return out(firm)


@router.post("/investors/imports")
async def import_firms(payload: ImportIn, session: Session, caller: Caller):
    """Preview a CSV of investors, or with ``commit`` add its valid rows."""
    round_ = await find(session, FundraisingRound, payload.round_id) if payload.round_id else None
    async with refusals():
        result = await _desk(session, caller).import_csv(
            payload.content, source=payload.filename, commit=payload.commit, round_=round_
        )
        await session.commit()
    return result


@router.get("/investors/{firm_id}")
async def get_firm(firm_id: int, session: Session):
    firm = await find(session, InvestorFirm, firm_id)
    people = await session.scalars(
        select(InvestorPerson)
        .where(InvestorPerson.firm_id == firm_id)
        .order_by(InvestorPerson.full_name)
    )
    targets = await session.execute(
        select(InvestorTarget, FundraisingRound.name)
        .join(FundraisingRound)
        .where(InvestorTarget.firm_id == firm_id)
    )
    timeline = await session.scalars(
        select(InvestorActivity)
        .where(InvestorActivity.firm_id == firm_id)
        .order_by(InvestorActivity.occurred_at.desc())
        .limit(100)
    )
    return out(
        firm,
        facts=_facts_out(await known_facts(session, firm_id)),
        people=[out(p) for p in people],
        targets=[out(t, round_name=name) for t, name in targets],
        timeline=[out(a) for a in timeline],
    )


@router.patch("/investors/{firm_id}")
async def change_firm(
    firm_id: int, payload: FirmPatch, session: Session, caller: Caller  # type: ignore
):
    firm = await find(session, InvestorFirm, firm_id)
    async with refusals():
        await _desk(session, caller).update_firm(
            firm, sent(payload, "name", "investor_type", "confidence")
        )
        await session.commit()
        await session.refresh(firm)
    return out(firm)


@router.post("/investors/{firm_id}/research")
async def research_firm(firm_id: int, session: Session, caller: Caller):
    """Read the firm's own website for its thesis and published addresses."""
    firm = await find(session, InvestorFirm, firm_id)
    async with refusals():
        result = await _desk(session, caller).research(firm)
        await session.commit()
    return result


@router.post("/investors/{firm_id}/facts", status_code=201)
async def add_fact(firm_id: int, payload: FactIn, session: Session, caller: Caller):
    firm = await find(session, InvestorFirm, firm_id)
    async with refusals():
        await _desk(session, caller).add_fact(
            firm,
            payload.field,
            payload.value,
            source_url=payload.source_url,
            excerpt=payload.excerpt,
        )
        await session.commit()
    return {"items": _facts_out(await known_facts(session, firm_id))}


@router.post("/facts/{fact_id}/judge")
async def judge_fact(fact_id: int, payload: JudgeIn, session: Session, caller: Caller):
    """Confirm a fact against its source, or reject it."""
    claim = await find(session, ResearchClaim, fact_id)
    async with refusals():
        await _desk(session, caller).judge_fact(
            claim, ClaimStatus.VERIFIED if payload.verified else ClaimStatus.REJECTED
        )
        await session.commit()
    return {"id": claim.id, "status": claim.status}


@router.post("/investors/{firm_id}/people", status_code=201)
async def add_person(firm_id: int, payload: PersonIn, session: Session, caller: Caller):
    await find(session, InvestorFirm, firm_id)
    async with refusals():
        person = await _desk(session, caller).save_person(
            None, payload.model_dump() | {"firm_id": firm_id}
        )
        await session.commit()
    return out(person)


@router.patch("/people/{person_id}")
async def change_person(
    person_id: int, payload: PersonPatch, session: Session, caller: Caller  # type: ignore
):
    person = await find(session, InvestorPerson, person_id)
    async with refusals():
        await _desk(session, caller).save_person(person, sent(payload, "full_name", "lawful_basis"))
        await session.commit()
        await session.refresh(person)
    return out(person)


# -- the pipeline -------------------------------------------------------------------------


class TargetIn(In):
    firm_id: int | None = None
    person_id: int | None = None
    priority: Annotated[int, Field(ge=0, le=100)] = 50
    owner_note: Text | None = None
    owner_id: int | None = None
    amount_requested: Annotated[Money, Field(gt=0)] | None = None

    @model_validator(mode="after")
    def _someone(self):
        if self.firm_id is None and self.person_id is None:
            raise ValueError("A target needs either a firm_id or a person_id")
        return self


class TargetPatch(In):
    priority: Annotated[int, Field(ge=0, le=100)] | None = None
    owner_note: Text | None = None
    owner_id: int | None = None
    amount_requested: Annotated[Money, Field(gt=0)] | None = None
    next_action_at: datetime | None = None


class TransitionIn(In):
    to_stage: TargetStage
    reason: Text | None = None
    allow_regression: bool = False


class NoteIn(In):
    kind: ActivityKind = ActivityKind.NOTE
    summary: Annotated[str, Field(min_length=1, max_length=20_000)]


@router.get("/rounds/{round_id}/targets")
async def list_targets(round_id: int, session: Session, stage: TargetStage | None = None):
    await find(session, FundraisingRound, round_id)
    query = (
        select(InvestorTarget, InvestorFirm.name, InvestorPerson.full_name)
        .outerjoin(InvestorFirm, InvestorFirm.id == InvestorTarget.firm_id)
        .outerjoin(InvestorPerson, InvestorPerson.id == InvestorTarget.person_id)
        .where(InvestorTarget.round_id == round_id)
        .order_by(
            InvestorTarget.fit_score.desc().nulls_last(),
            InvestorTarget.priority.desc(),
            InvestorTarget.id,
        )
    )
    if stage:
        query = query.where(InvestorTarget.stage == stage)
    rows = (await session.execute(query)).all()
    return {
        "total": len(rows),
        "items": [
            out(t, name=firm or person, is_terminal=t.is_terminal) for t, firm, person in rows
        ],
    }


@router.post("/rounds/{round_id}/targets", status_code=201)
async def add_target(round_id: int, payload: TargetIn, session: Session, caller: Caller):
    round_ = await find(session, FundraisingRound, round_id)
    if payload.firm_id:
        await find(session, InvestorFirm, payload.firm_id)
    if payload.person_id:
        await find(session, InvestorPerson, payload.person_id)
    if payload.owner_id:
        await find(session, User, payload.owner_id)
    async with refusals():
        target = await _desk(session, caller).add_target(round_, **payload.model_dump())
        await session.commit()
        await session.refresh(target)
    return out(target)


@router.get("/targets/{target_id}")
async def get_target(target_id: int, session: Session, caller: Caller):
    """The investor brief: everything recorded, and what is missing."""
    target = await find(session, InvestorTarget, target_id)
    brief = await _desk(session, caller).brief(target)
    many = ("people", "introductions", "meetings", "commitments", "messages", "history", "timeline")
    return {key: [out(i) for i in brief[key]] for key in many} | {
        "target": out(target, is_terminal=target.is_terminal),
        "round": out(await session.get(FundraisingRound, target.round_id)),
        "firm": out(brief["firm"]) if brief["firm"] else None,
        "facts": _facts_out(brief["facts"]),
        "diligence": [out(d, is_overdue=d.is_overdue) for d in brief["diligence"]],
        "gaps": brief["gaps"],
    }


@router.patch("/targets/{target_id}")
async def change_target(target_id: int, payload: TargetPatch, session: Session, caller: Caller):
    target = await find(session, InvestorTarget, target_id)
    values = sent(payload, "priority")
    if values.get("owner_id"):
        await find(session, User, values["owner_id"])
    if values.get("next_action_at"):
        values["next_action_at"] = _naive(values["next_action_at"])
    changes = apply_changes(target, values)
    record(session, caller, "target.saved", "investor_target", target.id, changes)
    await session.commit()
    await session.refresh(target)
    return out(target)


@router.post("/targets/{target_id}/transition")
async def transition(target_id: int, payload: TransitionIn, session: Session, caller: Caller):
    target = await find(session, InvestorTarget, target_id)
    async with refusals():
        event = await _desk(session, caller).move(
            target, payload.to_stage, payload.reason, allow_regression=payload.allow_regression
        )
        await session.commit()
        await session.refresh(target)
    return {"target": out(target), "event": out(event)}


@router.post("/targets/{target_id}/score")
async def score_target(target_id: int, session: Session, caller: Caller):
    """Score fit from the recorded facts, keeping the explanation."""
    target = await find(session, InvestorTarget, target_id)
    score = await _desk(session, caller).score(target)
    await session.commit()
    await session.refresh(target)
    return {"target": out(target), "score": score}


@router.post("/targets/{target_id}/notes", status_code=201)
async def add_note(target_id: int, payload: NoteIn, session: Session, caller: Caller):
    target = await find(session, InvestorTarget, target_id)
    if payload.kind not in (ActivityKind.NOTE, ActivityKind.CALL):
        raise HTTPException(status_code=422, detail=f"{payload.kind} is recorded by the system")
    entry = _desk(session, caller).note(
        firm_id=target.firm_id,
        person_id=target.person_id,
        target_id=target.id,
        kind=payload.kind,
        summary=payload.summary,
    )
    await session.commit()
    return out(entry)


# -- introductions, meetings and diligence ---------------------------------------------------


class IntroductionIn(In):
    connector_name: Short
    connector_email: Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+$", max_length=300)] | None = (
        None
    )
    relationship_note: Text | None = None
    strength: Annotated[int, Field(ge=0, le=100)] | None = None


class IntroductionAnswerIn(In):
    introduced: bool
    note: Reason


class MeetingIn(In):
    title: Short
    starts_at: datetime
    ends_at: datetime
    location: Annotated[str, Field(max_length=300)] | None = None


class MeetingOutcomeIn(In):
    held: bool
    outcome: Reason
    next_step: Short | None = None
    next_step_on: date | None = None


class DiligenceIn(In):
    item: Short
    category: Annotated[str, Field(min_length=1, max_length=100)] = "general"
    description: Text | None = None
    due_at: datetime | None = None


class ProvidedIn(In):
    where: Reason


@router.post("/targets/{target_id}/introductions", status_code=201)
async def add_introduction(
    target_id: int, payload: IntroductionIn, session: Session, caller: Caller
):
    await find(session, InvestorTarget, target_id)
    intro = WarmIntroduction(target_id=target_id, **payload.model_dump())
    session.add(intro)
    await session.flush()
    record(session, caller, "introduction.added", "warm_introduction", intro.id)
    await session.commit()
    return out(intro)


@router.post("/introductions/{intro_id}/ask")
async def ask_introduction(intro_id: int, session: Session, caller: Caller):
    """Create the task to ask for the introduction by hand."""
    intro = await find(session, WarmIntroduction, intro_id)
    async with refusals():
        await _desk(session, caller).ask_introduction(intro, await sender_name(session, caller))
        await session.commit()
        await session.refresh(intro)
    return out(intro)


@router.post("/introductions/{intro_id}/answer")
async def answer_introduction(
    intro_id: int, payload: IntroductionAnswerIn, session: Session, caller: Caller
):
    intro = await find(session, WarmIntroduction, intro_id)
    async with refusals():
        await _desk(session, caller).answer_introduction(intro, payload.introduced, payload.note)
        await session.commit()
        await session.refresh(intro)
    return out(intro)


@router.post("/targets/{target_id}/meetings", status_code=201)
async def schedule_meeting(target_id: int, payload: MeetingIn, session: Session, caller: Caller):
    target = await find(session, InvestorTarget, target_id)
    async with refusals():
        meeting = await _desk(session, caller).schedule(
            target,
            title=payload.title,
            location=payload.location,
            starts_at=_naive(payload.starts_at),
            ends_at=_naive(payload.ends_at),
        )
        await session.commit()
        await session.refresh(meeting)
    return out(meeting)


@router.post("/meetings/{meeting_id}/outcome")
async def close_meeting(
    meeting_id: int, payload: MeetingOutcomeIn, session: Session, caller: Caller
):
    meeting = await find(session, InvestorMeeting, meeting_id)
    if meeting.account_id:
        raise HTTPException(status_code=404, detail=f"No meeting {meeting_id}")
    async with refusals():
        await _desk(session, caller).close_meeting(meeting, **payload.model_dump())
        await session.commit()
        await session.refresh(meeting)
    return out(meeting)


@router.post("/targets/{target_id}/diligence", status_code=201)
async def ask_diligence(target_id: int, payload: DiligenceIn, session: Session, caller: Caller):
    target = await find(session, InvestorTarget, target_id)
    values = payload.model_dump()
    if values["due_at"]:
        values["due_at"] = _naive(values["due_at"])
    async with refusals():
        item = await _desk(session, caller).ask_diligence(target, **values)
        await session.commit()
        await session.refresh(item)
    return out(item)


@router.post("/diligence/{item_id}/provided")
async def answer_diligence(item_id: int, payload: ProvidedIn, session: Session, caller: Caller):
    item = await find(session, DiligenceRequest, item_id)
    async with refusals():
        await _desk(session, caller).answer_diligence(item, payload.where)
        await session.commit()
        await session.refresh(item)
    return out(item)


# -- commitments -----------------------------------------------------------------------------


class CommitmentIn(In):
    investor_name: Short
    amount: Annotated[Money, Field(gt=0)]
    target_id: int | None = None
    #: How firm it is today. Signed and received need evidence, so they are recorded afterwards.
    status: Literal["verbal", "soft_circled"] = "soft_circled"
    note: Text | None = None


class CommitmentMoveIn(In):
    status: CommitmentStatus
    #: Where the agreement is filed, the bank's reference, or the reason.
    evidence: Reason
    amount: Annotated[Money, Field(gt=0)] | None = None


@router.get("/rounds/{round_id}/commitments")
async def list_commitments(round_id: int, session: Session):
    await find(session, FundraisingRound, round_id)
    rows = list(
        await session.scalars(
            select(Commitment).where(Commitment.round_id == round_id).order_by(Commitment.id)
        )
    )
    return {"total": len(rows), "items": [out(c, is_hard=c.is_hard) for c in rows]}


@router.post("/rounds/{round_id}/commitments", status_code=201)
async def add_commitment(round_id: int, payload: CommitmentIn, session: Session, caller: Caller):
    """Record interest. It counts as money only once it is signed."""
    round_ = await find(session, FundraisingRound, round_id)
    values = payload.model_dump()
    values["status"] = CommitmentStatus(values["status"])
    async with refusals():
        item = await _desk(session, caller).commit_money(
            round_,
            **values,
            currency=round_.currency,
        )
        await session.commit()
        await session.refresh(item)
    return out(item, is_hard=item.is_hard)


@router.post("/commitments/{commitment_id}/status")
async def move_commitment(
    commitment_id: int, payload: CommitmentMoveIn, session: Session, caller: Caller
):
    item = await session.scalar(
        select(Commitment).where(Commitment.id == commitment_id).with_for_update()
    )
    if item is None:
        raise HTTPException(status_code=404, detail=f"No commitment {commitment_id}")
    async with refusals():
        await _desk(session, caller).move_commitment(
            item, payload.status, evidence=payload.evidence, amount=payload.amount
        )
        await session.commit()
        await session.refresh(item)
    return out(item, is_hard=item.is_hard)


# -- messages --------------------------------------------------------------------------------


class MessageIn(In):
    person_id: int
    target_id: int
    purpose: Purpose
    subject_choice: Annotated[int, Field(ge=0, le=9)] = 0
    opening_choice: Annotated[int, Field(ge=0, le=9)] = 0


class AttachIn(In):
    file_ids: Annotated[list[int], Field(max_length=10)]


class LinkedInIn(In):
    person_id: int
    target_id: int


class MeaningIn(In):
    reply_class: ReplyClass


class MessagePatch(In):
    subject: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    body_text: Annotated[str, Field(min_length=1, max_length=50_000)] | None = None


class WithdrawIn(In):
    reason: Annotated[str, Field(min_length=3, max_length=2000)]


class SettleIn(In):
    sent: bool
    note: Annotated[str, Field(min_length=1, max_length=2000)]


class ReplyIn(In):
    text: Annotated[str, Field(min_length=1, max_length=20_000)]
    target_id: int | None = None
    reply_class: ReplyClass | None = None


def _outreach(session, caller) -> InvestorOutreach:
    return InvestorOutreach(session, caller, get_settings())


async def _message(session, message_id: int) -> tuple[OutreachMessage, InvestorPerson | None]:
    message = await session.get(OutreachMessage, message_id)
    # Sales messages share the table but need sales permissions.
    if message is None or message.sales_contact_id is not None:
        raise HTTPException(status_code=404, detail=f"No message {message_id}")
    return message, await session.get(InvestorPerson, message.recipient_person_id or 0)


def _person_of(person: InvestorPerson | None) -> InvestorPerson:
    if person is None:
        raise InvestorError(
            "This message is not addressed to a recorded investor. Draft it from their page."
        )
    return person


@router.get("/messages")
async def list_messages(
    session: Session, state: MessageState | None = None, limit: Limit = 100, offset: Offset = 0
):
    query = select(OutreachMessage).where(OutreachMessage.sales_contact_id.is_(None))
    if state:
        query = query.where(OutreachMessage.state == state)
    total, rows = await page(session, query, [OutreachMessage.id.desc()], limit, offset)
    return {"total": total, "items": await messages_out(session, rows)}


@router.post("/messages", status_code=201)
async def draft_message(payload: MessageIn, session: Session, caller: Caller):
    person = await find(session, InvestorPerson, payload.person_id)
    target = await find(session, InvestorTarget, payload.target_id)
    async with refusals():
        message = await _outreach(session, caller).draft(
            person,
            target,
            payload.purpose,
            sender=await sender_name(session, caller),
            subject_choice=payload.subject_choice,
            opening_choice=payload.opening_choice,
        )
        await session.commit()
        await session.refresh(message)
    return out(message)


@router.get("/message-options")
async def message_options(
    person_id: int, target_id: int, purpose: Purpose, session: Session, caller: Caller
):
    """The subjects and openings to choose from, for this person."""
    person = await find(session, InvestorPerson, person_id)
    target = await find(session, InvestorTarget, target_id)
    return await _outreach(session, caller).options(person, target, purpose)


@router.put("/messages/{message_id}/attachments")
async def attach_files(message_id: int, payload: AttachIn, session: Session, caller: Caller):
    """Attach cleared data-room files. Any approval the message had is withdrawn."""
    message, _ = await _message(session, message_id)
    async with refusals():
        await _outreach(session, caller).attach(message, payload.file_ids)
        await session.commit()
        await session.refresh(message)
    return out(message)


@router.post("/linkedin", status_code=201)
async def queue_linkedin(payload: LinkedInIn, session: Session, caller: Caller):
    """Add a task, with a suggested text, for a person to do by hand."""
    person = await find(session, InvestorPerson, payload.person_id)
    target = await find(session, InvestorTarget, payload.target_id)
    async with refusals():
        task = await _outreach(session, caller).queue_linkedin(
            person, target, await sender_name(session, caller)
        )
        await session.commit()
    return {"task_id": task.id}


async def _reply(session, reply_id: int):
    entry = await find(session, InvestorActivity, reply_id)
    if entry.kind != ActivityKind.EMAIL_REPLY or entry.person_id is None:
        raise HTTPException(status_code=404, detail=f"No reply {reply_id}")
    person = await find(session, InvestorPerson, entry.person_id)
    return entry, person, await session.get(InvestorTarget, entry.target_id or 0)


@router.post("/replies/{reply_id}/meaning")
async def correct_reply(reply_id: int, payload: MeaningIn, session: Session, caller: Caller):
    """Say what a reply meant, where the fixed rules got it wrong."""
    entry, person, target = await _reply(session, reply_id)
    async with refusals():
        await _outreach(session, caller).reclassify(person, entry, payload.reply_class, target)
        await session.commit()
        await session.refresh(entry)
    return out(entry)


@router.post("/replies/{reply_id}/answer", status_code=201)
async def draft_answer(reply_id: int, session: Session, caller: Caller):
    """Draft an answer to finish. It needs approval like any other message."""
    entry, person, target = await _reply(session, reply_id)
    async with refusals():
        message = await _outreach(session, caller).draft_answer(
            person, entry, target, sender=await sender_name(session, caller)
        )
        await session.commit()
        await session.refresh(message)
    return out(message)


@router.patch("/messages/{message_id}")
async def edit_message(message_id: int, payload: MessagePatch, session: Session, caller: Caller):
    message, _ = await _message(session, message_id)
    async with refusals():
        await _outreach(session, caller).edit(message, payload.model_dump())
        await session.commit()
        await session.refresh(message)
    return out(message)


@router.post("/messages/{message_id}/approve")
async def approve_message(message_id: int, session: Session, caller: Caller):
    """Approve this exact text. Editing it afterwards withdraws the approval."""
    message, person = await _message(session, message_id)
    async with refusals():
        _person_of(person)
        await _outreach(session, caller).approve(message)
        await session.commit()
        await session.refresh(message)
    return out(message)


@router.post("/messages/{message_id}/reserve-send")
async def queue_message(message_id: int, session: Session, caller: Caller):
    message, person = await _message(session, message_id)
    async with refusals():
        await _outreach(session, caller).reserve_for(_person_of(person), message)
        await session.commit()
        await session.refresh(message)
    return out(message)


@router.post("/messages/{message_id}/gmail-draft")
async def leave_draft(message_id: int, session: Session, caller: Caller):
    """Put an approved message in Gmail's Drafts, to be sent by hand."""
    message, person = await _message(session, message_id)
    async with refusals():
        await _outreach(session, caller).leave_draft(_person_of(person), message, mailbox())
        await session.commit()
        await session.refresh(message)
    return out(message)


@router.post("/messages/{message_id}/withdraw")
async def withdraw_message(message_id: int, payload: WithdrawIn, session: Session, caller: Caller):
    """Give up a message that has not gone out."""
    message, _ = await _message(session, message_id)
    async with refusals():
        await _outreach(session, caller).withdraw(message, payload.reason)
        await session.commit()
        await session.refresh(message)
    return out(message)


@router.post("/messages/{message_id}/settle")
async def settle_message(message_id: int, payload: SettleIn, session: Session, caller: Caller):
    message, _ = await _message(session, message_id)
    async with refusals():
        await _outreach(session, caller).settle(message, payload.sent, payload.note)
        await sync_sent(session)
        await session.commit()
        await session.refresh(message)
    return out(message)


@router.post("/people/{person_id}/replies", status_code=201)
async def log_reply(person_id: int, payload: ReplyIn, session: Session, caller: Caller):
    """Record a reply that arrived outside the connected mailbox."""
    person = await find(session, InvestorPerson, person_id)
    target = await find(session, InvestorTarget, payload.target_id) if payload.target_id else None
    if target and target.firm_id != person.firm_id and target.person_id != person.id:
        raise HTTPException(status_code=422, detail="That belongs to a different investor")
    async with refusals():
        entry = await _outreach(session, caller).log_reply(
            person,
            payload.text,
            about=target,
            target_id=target.id if target else None,
            reply_class=payload.reply_class,
        )
        await session.commit()
    return out(entry)


# -- data room --------------------------------------------------------------------------------


class AccessIn(In):
    access: FileAccess


class LinkIn(In):
    target_id: int
    recipient: Short
    file_ids: Annotated[list[int], Field(min_length=1, max_length=100)]
    valid_days: Day = 14


class WithdrawIn(In):
    reason: Reason


@router.get("/files")
async def list_files(session: Session):
    rows = await session.scalars(
        select(DataRoomFile).order_by(DataRoomFile.category, DataRoomFile.title, DataRoomFile.id)
    )
    return {"items": [_file_out(f) for f in rows]}


def _file_out(item: DataRoomFile) -> dict[str, Any]:
    # Not ``out``: that would load every file's contents.
    names = [c.key for c in DataRoomFile.__table__.columns if c.key != "content"]
    return json_safe({n: getattr(item, n) for n in names})


@router.post("/files", status_code=201)
async def add_file(
    request: Request,
    session: Session,
    caller: Caller,
    title: Annotated[str, Query(min_length=1, max_length=300)],
    category: Annotated[str, Query(min_length=1, max_length=100)],
    filename: Annotated[str, Query(min_length=1, max_length=300)],
):
    """Store a file. The request body is the file itself. Internal by default."""
    content, name = await read_upload(request, filename)
    async with refusals():
        item = await DataRoom(session, caller).add(
            title=title, category=category, filename=name, content=content
        )
        await session.commit()
    return _file_out(item)


@router.get("/files/{file_id}/content")
async def download_file(file_id: int, session: Session, caller: Caller):
    item = await session.scalar(
        select(DataRoomFile)
        .where(DataRoomFile.id == file_id)
        .options(undefer(DataRoomFile.content))
    )
    if item is None:
        raise HTTPException(status_code=404, detail=f"No file {file_id}")
    record(session, caller, "data_room.downloaded", "data_room_file", file_id)
    content, name = item.content, item.filename
    await session.commit()
    return as_download(content, name)


@router.post("/files/{file_id}/access")
async def clear_file(file_id: int, payload: AccessIn, session: Session, caller: Caller):
    item = await find(session, DataRoomFile, file_id)
    async with refusals():
        await DataRoom(session, caller).clear(item, payload.access)
        await session.commit()
        await session.refresh(item)
    return _file_out(item)


@router.post("/files/{file_id}/withdraw")
async def withdraw_file(file_id: int, payload: WithdrawIn, session: Session, caller: Caller):
    item = await find(session, DataRoomFile, file_id)
    await DataRoom(session, caller).withdraw(item, payload.reason)
    await session.commit()
    await session.refresh(item)
    return _file_out(item)


async def _link_out(session, link: DataRoomLink) -> dict[str, Any]:
    views = await session.execute(
        select(DataRoomView.viewed_at, DataRoomFile.title)
        .outerjoin(DataRoomFile, DataRoomFile.id == DataRoomView.file_id)
        .where(DataRoomView.link_id == link.id)
        .order_by(DataRoomView.viewed_at.desc())
        .limit(100)
    )
    values = out(
        link,
        files=[
            {"id": f.id, "title": f.title} for f in await DataRoom(session, None).files_of(link)
        ],
        views=[{"at": json_safe(at), "file": title} for at, title in views],
        is_open=bool(link.issued_at and not link.revoked_at and link.expires_at > utcnow()),
    )
    values.pop("token_sha256")
    return values


@router.get("/links")
async def list_links(session: Session):
    rows = await session.execute(
        select(DataRoomLink, InvestorFirm.name)
        .join(InvestorTarget, InvestorTarget.id == DataRoomLink.target_id)
        .outerjoin(InvestorFirm, InvestorFirm.id == InvestorTarget.firm_id)
        .order_by(DataRoomLink.id.desc())
        .limit(200)
    )
    return {"items": [await _link_out(session, link) | {"firm": name} for link, name in rows]}


@router.post("/links", status_code=201)
async def propose_link(payload: LinkIn, session: Session, caller: Caller):
    """Ask for approval to show these files to one named investor."""
    target = await find(session, InvestorTarget, payload.target_id)
    async with refusals():
        link, request = await DataRoom(session, caller).propose(
            target, payload.recipient, payload.file_ids, payload.valid_days
        )
        await session.commit()
        await session.refresh(link)
    return await _link_out(session, link) | {"approval": approval_out(request, caller)}


@router.post("/links/{link_id}/issue")
async def issue_link(link_id: int, session: Session, caller: Caller):
    """Make an approved link work. The address is shown here once and not stored."""
    link = await session.scalar(
        select(DataRoomLink).where(DataRoomLink.id == link_id).with_for_update()
    )
    if link is None:
        raise HTTPException(status_code=404, detail=f"No link {link_id}")
    async with refusals():
        token = await DataRoom(session, caller).issue(link)
        await session.commit()
        await session.refresh(link)
    base = (get_settings().public_base_url or "").rstrip("/")
    return await _link_out(session, link) | {"url": f"{base}/api/public/data-room/{token}"}


@router.post("/links/{link_id}/revoke")
async def revoke_link(link_id: int, session: Session, caller: Caller):
    link = await find(session, DataRoomLink, link_id)
    await DataRoom(session, caller).revoke(link)
    await session.commit()
    await session.refresh(link)
    return await _link_out(session, link)


_ROOM_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><meta name="robots" content="noindex">
<title>{title}</title>
<body style="font-family:system-ui;max-width:42rem;margin:4rem auto;padding:0 1rem">
<h1>{title}</h1>{body}</body></html>"""
#: The address itself is the secret, so it must not travel in a Referer header.
_ROOM_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def _closed() -> HTMLResponse:
    # The same answer whether it never existed, ran out or was withdrawn.
    return HTMLResponse(
        _ROOM_PAGE.format(title="This link does not work", body="<p>Ask us for a new one.</p>"),
        status_code=404,
        headers=_ROOM_HEADERS,
    )


@public_router.get("/data-room/{token}", response_class=HTMLResponse)
async def room(token: str, session: Session):
    link = await dataroom.open_link(session, token)
    if link is None:
        return _closed()
    files = await dataroom.visible_files(session, link)
    dataroom.log_view(session, link)
    items = "".join(
        f'<li><a href="{escape(token)}/{f.id}">{escape(f.title)}</a> '
        f"({escape(f.category)}, {max(1, f.size // 1024)} KB)</li>"
        for f in files
    )
    page_ = _ROOM_PAGE.format(
        title=escape(get_settings().company_name),
        body=f"<p>For {escape(link.recipient)}. Confidential; please do not forward. "
        f"This page closes on {link.expires_at:%d %B %Y}.</p><ul>{items}</ul>",
    )
    await session.commit()
    return HTMLResponse(page_, headers=_ROOM_HEADERS)


@public_router.get("/data-room/{token}/{file_id}")
async def room_file(token: str, file_id: int, session: Session):
    link = await dataroom.open_link(session, token)
    item = await dataroom.open_file(session, link, file_id) if link else None
    if item is None:
        return _closed()
    dataroom.log_view(session, link, file_id)
    content, name = item.content, item.filename
    await session.commit()
    response = as_download(content, name)
    response.headers["Referrer-Policy"] = "no-referrer"
    return response
