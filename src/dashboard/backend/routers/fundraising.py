"""API over the fundraising pipeline.

Exposes rounds, targets, outreach messages, approvals, meetings, diligence and
commitments. Mirrors the conventions already used by the finance router:
monetary values are serialised as **strings**, because JSON has no decimal type
and most parsers read numbers as IEEE-754 doubles.

Send safety at the boundary
---------------------------
Sending is deliberately split across two endpoints. ``/approve`` records human
consent bound to the message's exact content; ``/reserve-send`` checks that
consent is still valid, that the recipient is not suppressed, and that nobody
has been sent to already. There is no single "send" call that could skip the
review, and no endpoint dispatches mail: reservation is as far as the API goes,
so a test or a mistaken call cannot deliver anything.
"""

from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import (
    CommitmentStatus,
    InvestmentStage,
    MessageState,
    RoundStatus,
    SuppressionScope,
    SuppressionSource,
    TargetStage,
    TaskStatus,
)
from src.core.identity import recorded_actor
from src.database.connection import get_db
from src.database.models import (
    Commitment,
    DiligenceRequest,
    FundraisingRound,
    FundraisingTask,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
    OutreachMessage,
    WarmIntroduction,
)
from src.investors.pipeline import InvalidTransitionError, PipelineService
from src.investors.scoring import score_investor_fit
from src.outreach.sending import (
    OutreachGuardError,
    SendControls,
    normalize_address,
)

router = APIRouter(prefix="/api/fundraising", tags=["fundraising"])


async def get_session() -> AsyncSession:
    async for session in get_db():
        yield session


def _dec(value: Decimal | None) -> str | None:
    """Exact decimal string; scale reflects the stored column."""
    return None if value is None else str(value)


def _parse_decimal(raw: str, field: str) -> Decimal:
    try:
        return Decimal(raw)
    except InvalidOperation as exc:
        raise HTTPException(
            status_code=422, detail=f"{field} is not a valid decimal: {raw!r}"
        ) from exc


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


class RoundIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    stage: InvestmentStage
    target_amount: Decimal | None = Field(default=None, ge=0)
    minimum_check: Decimal | None = Field(default=None, ge=0)
    maximum_check: Decimal | None = Field(default=None, ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    thesis: str | None = None

    @field_validator("currency")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class TargetIn(BaseModel):
    firm_id: int | None = None
    person_id: int | None = None
    priority: int = Field(default=50, ge=0, le=100)
    owner_note: str | None = None


class TransitionIn(BaseModel):
    to_stage: TargetStage
    actor: str = Field(min_length=1, max_length=200)
    reason: str | None = None
    allow_regression: bool = False


class MessageIn(BaseModel):
    recipient_address: str = Field(min_length=3, max_length=300)
    subject: str = Field(min_length=1, max_length=500)
    body_text: str = Field(min_length=1)
    target_id: int | None = None
    recipient_person_id: int | None = None
    round_id: int | None = None


class MessageEditIn(BaseModel):
    subject: str | None = None
    body_text: str | None = None
    recipient_address: str | None = None


class ApproveIn(BaseModel):
    approved_by: str = Field(min_length=1, max_length=200)


class SuppressionIn(BaseModel):
    scope: SuppressionScope
    value: str = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1)
    source: SuppressionSource = SuppressionSource.FOUNDER


class CommitmentIn(BaseModel):
    investor_name: str = Field(min_length=1, max_length=300)
    amount: Decimal = Field(gt=0)
    status: CommitmentStatus = CommitmentStatus.SOFT_CIRCLED
    target_id: int | None = None
    currency: str = Field(default="INR", min_length=3, max_length=3)
    note: str | None = None


class ScoreIn(BaseModel):
    """Inputs for scoring a target against its round."""

    sectors: list[str] = Field(default_factory=list)
    investment_stages: list[str] = Field(default_factory=list)
    geographies: list[str] = Field(default_factory=list)
    ticket_size_min: Decimal | None = None
    ticket_size_max: Decimal | None = None
    company_sectors: list[str] = Field(default_factory=list)
    company_country: str | None = None
    claim_count: int = 0
    evidenced_claim_count: int = 0


# ---------------------------------------------------------------------------
# Serialisers
# ---------------------------------------------------------------------------


def _round_out(r: FundraisingRound) -> dict[str, Any]:
    return {
        "id": r.id,
        "name": r.name,
        "stage": r.stage,
        "status": r.status,
        "is_open": r.is_open,
        "target_amount": _dec(r.target_amount),
        "minimum_check": _dec(r.minimum_check),
        "maximum_check": _dec(r.maximum_check),
        "currency": r.currency,
        "thesis": r.thesis,
        "opened_on": r.opened_on.isoformat() if r.opened_on else None,
        "closed_on": r.closed_on.isoformat() if r.closed_on else None,
    }


def _target_out(t: InvestorTarget) -> dict[str, Any]:
    return {
        "id": t.id,
        "round_id": t.round_id,
        "firm_id": t.firm_id,
        "person_id": t.person_id,
        "stage": t.stage,
        "is_terminal": t.is_terminal,
        "priority": t.priority,
        "fit_score": _dec(t.fit_score),
        "fit_rationale": t.fit_rationale,
        "owner_note": t.owner_note,
        "next_action_at": t.next_action_at.isoformat() if t.next_action_at else None,
    }


def _message_out(m: OutreachMessage) -> dict[str, Any]:
    return {
        "id": m.id,
        "round_id": m.round_id,
        "target_id": m.target_id,
        "recipient_address": m.recipient_address,
        "recipient_person_id": m.recipient_person_id,
        "subject": m.subject,
        "body_text": m.body_text,
        "state": m.state,
        "is_editable": m.state
        not in (MessageState.RESERVED, MessageState.SENT, MessageState.CANCELLED),
    }


# ---------------------------------------------------------------------------
# Rounds
# ---------------------------------------------------------------------------


@router.get("/rounds")
async def list_rounds(
    status: RoundStatus | None = Query(None),
    session: AsyncSession = Depends(get_session),
):
    """List fundraising rounds, newest first."""
    query = select(FundraisingRound)
    if status:
        query = query.where(FundraisingRound.status == status)
    result = await session.execute(query.order_by(FundraisingRound.id.desc()))
    rounds = result.scalars().all()
    return {"items": [_round_out(r) for r in rounds], "total": len(rounds)}


@router.post("/rounds", status_code=201)
async def create_round(payload: RoundIn, session: AsyncSession = Depends(get_session)):
    """Create a round.

    Cheque bounds are validated here as well as in the model: a reversed pair
    silently breaks target qualification rather than failing loudly.
    """
    if (
        payload.minimum_check is not None
        and payload.maximum_check is not None
        and payload.minimum_check > payload.maximum_check
    ):
        raise HTTPException(
            status_code=422,
            detail="minimum_check cannot exceed maximum_check",
        )

    fundraising_round = FundraisingRound(**payload.model_dump(), status=RoundStatus.PLANNING)
    session.add(fundraising_round)
    await session.commit()
    # Refresh so the response reports the stored NUMERIC scale. Without this a
    # POST would echo the submitted precision while a later GET showed the
    # column's, making the same field differ between endpoints.
    await session.refresh(fundraising_round)
    return _round_out(fundraising_round)


async def _get_round(session: AsyncSession, round_id: int) -> FundraisingRound:
    fundraising_round = await session.get(FundraisingRound, round_id)
    if fundraising_round is None:
        raise HTTPException(status_code=404, detail=f"No round {round_id}")
    return fundraising_round


@router.get("/rounds/{round_id}")
async def get_round(round_id: int = Path(ge=1), session: AsyncSession = Depends(get_session)):
    return _round_out(await _get_round(session, round_id))


@router.get("/rounds/{round_id}/progress")
async def get_round_progress(
    round_id: int = Path(ge=1), session: AsyncSession = Depends(get_session)
):
    """Round progress.

    Soft circles and hard commitments are reported separately, and
    ``remaining`` counts hard commitments only. Combining them would overstate
    how much of the round is actually closed.
    """
    await _get_round(session, round_id)
    progress = await PipelineService(session).progress(round_id)

    return {
        "round_id": progress.round_id,
        "target_amount": _dec(progress.target_amount),
        "soft_committed": _dec(progress.soft_committed),
        "hard_committed": _dec(progress.hard_committed),
        "remaining_against_hard": _dec(progress.remaining),
        "hard_pct": _dec(progress.hard_pct),
        "total_targets": progress.total_targets,
        "active_targets": progress.active_targets,
        "passed": progress.passed,
        "committed": progress.committed,
        "stage_counts": [{"stage": s.stage, "count": s.count} for s in progress.stage_counts],
    }


# ---------------------------------------------------------------------------
# Targets and pipeline
# ---------------------------------------------------------------------------


@router.get("/rounds/{round_id}/targets")
async def list_targets(
    round_id: int = Path(ge=1),
    stage: TargetStage | None = Query(None),
    session: AsyncSession = Depends(get_session),
):
    """Targets in a round, highest priority first."""
    await _get_round(session, round_id)
    targets = await PipelineService(session).targets_for_round(round_id, stage=stage)
    return {"items": [_target_out(t) for t in targets], "total": len(targets)}


@router.post("/rounds/{round_id}/targets", status_code=201)
async def create_target(
    payload: TargetIn,
    round_id: int = Path(ge=1),
    session: AsyncSession = Depends(get_session),
):
    """Add an investor to a round's pipeline."""
    await _get_round(session, round_id)

    if payload.firm_id is None and payload.person_id is None:
        raise HTTPException(
            status_code=422, detail="A target needs either a firm_id or a person_id"
        )
    if payload.firm_id is not None and await session.get(InvestorFirm, payload.firm_id) is None:
        raise HTTPException(status_code=404, detail=f"No firm {payload.firm_id}")
    if (
        payload.person_id is not None
        and await session.get(InvestorPerson, payload.person_id) is None
    ):
        raise HTTPException(status_code=404, detail=f"No person {payload.person_id}")

    existing = await session.execute(
        select(InvestorTarget).where(
            InvestorTarget.round_id == round_id,
            InvestorTarget.firm_id == payload.firm_id,
            InvestorTarget.person_id == payload.person_id,
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=409, detail="This investor is already a target in the round"
        )

    target = InvestorTarget(round_id=round_id, stage=TargetStage.RESEARCH, **payload.model_dump())
    session.add(target)
    await session.flush()
    await session.commit()
    return _target_out(target)


async def _get_target(session: AsyncSession, target_id: int) -> InvestorTarget:
    target = await session.get(InvestorTarget, target_id)
    if target is None:
        raise HTTPException(status_code=404, detail=f"No target {target_id}")
    return target


@router.post("/targets/{target_id}/transition")
async def transition_target(
    payload: TransitionIn,
    target_id: int = Path(ge=1),
    session: AsyncSession = Depends(get_session),
):
    """Move a target to a new pipeline stage.

    Every transition is journalled. A terminal move requires a reason, and
    moving backwards requires ``allow_regression``.
    """
    target = await _get_target(session, target_id)

    try:
        event = await PipelineService(session).transition(
            target,
            payload.to_stage,
            actor=payload.actor,
            reason=payload.reason,
            allow_regression=payload.allow_regression,
        )
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    await session.commit()
    return {
        "target": _target_out(target),
        "event": {
            "from_stage": event.from_stage,
            "to_stage": event.to_stage,
            "reason": event.reason,
            "actor": event.actor,
            "occurred_at": event.occurred_at.isoformat(),
        },
    }


@router.get("/targets/{target_id}/history")
async def target_history(target_id: int = Path(ge=1), session: AsyncSession = Depends(get_session)):
    """Pipeline history for a target, oldest first."""
    await _get_target(session, target_id)
    events = await PipelineService(session).history(target_id)
    return {
        "items": [
            {
                "from_stage": e.from_stage,
                "to_stage": e.to_stage,
                "reason": e.reason,
                "actor": e.actor,
                "occurred_at": e.occurred_at.isoformat(),
            }
            for e in events
        ],
        "total": len(events),
    }


@router.post("/targets/{target_id}/score")
async def score_target(
    payload: ScoreIn,
    target_id: int = Path(ge=1),
    session: AsyncSession = Depends(get_session),
):
    """Score a target's fit and store the explanation.

    The score is computed deterministically and the rationale is persisted
    alongside it, so a ranking can always be explained to whoever acts on it.
    """
    target = await _get_target(session, target_id)
    fundraising_round = await _get_round(session, target.round_id)

    result = score_investor_fit(
        {
            "sectors": payload.sectors,
            "investment_stages": payload.investment_stages,
            "geographies": payload.geographies,
            "ticket_size_min": payload.ticket_size_min,
            "ticket_size_max": payload.ticket_size_max,
            "claim_count": payload.claim_count,
            "evidenced_claim_count": payload.evidenced_claim_count,
            "warm_introductions": [
                {"connector_name": i.connector_name, "strength": i.strength}
                for i in (
                    await session.execute(
                        select(WarmIntroduction).where(WarmIntroduction.target_id == target_id)
                    )
                )
                .scalars()
                .all()
            ],
        },
        {
            "sectors": payload.company_sectors,
            "stage": str(fundraising_round.stage),
            "country": payload.company_country,
            "minimum_check": fundraising_round.minimum_check,
            "maximum_check": fundraising_round.maximum_check,
        },
    )

    target.fit_score = result.score
    target.fit_rationale = result.rationale
    await session.commit()

    return {"target": _target_out(target), "score": result.as_dict()}


# ---------------------------------------------------------------------------
# Outreach
# ---------------------------------------------------------------------------


@router.post("/messages", status_code=201)
async def create_message(payload: MessageIn, session: AsyncSession = Depends(get_session)):
    """Draft an outreach message. Always created as a draft."""
    message = OutreachMessage(
        recipient_address=payload.recipient_address,
        recipient_normalized=normalize_address(payload.recipient_address),
        subject=payload.subject,
        body_text=payload.body_text,
        target_id=payload.target_id,
        recipient_person_id=payload.recipient_person_id,
        round_id=payload.round_id,
        state=MessageState.DRAFT,
    )
    session.add(message)
    await session.flush()
    await session.commit()
    return _message_out(message)


async def _get_message(session: AsyncSession, message_id: int) -> OutreachMessage:
    message = await session.get(OutreachMessage, message_id)
    # Sales messages share the table but need sales permissions, so they are
    # out of reach here.
    if message is None or message.sales_contact_id is not None:
        raise HTTPException(status_code=404, detail=f"No message {message_id}")
    return message


@router.patch("/messages/{message_id}")
async def edit_message(
    payload: MessageEditIn,
    message_id: int = Path(ge=1),
    session: AsyncSession = Depends(get_session),
):
    """Edit a message.

    Any change to the recipient, subject or body revokes an existing approval
    and returns the message to draft, so consent never carries over to wording a
    reviewer did not see.
    """
    message = await _get_message(session, message_id)
    controls = SendControls(session)

    try:
        await controls.update_content(
            message,
            subject=payload.subject,
            body_text=payload.body_text,
            recipient_address=payload.recipient_address,
        )
    except OutreachGuardError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    await session.commit()
    return _message_out(message)


@router.post("/messages/{message_id}/approve")
async def approve_message(
    request: Request,
    payload: ApproveIn,
    message_id: int = Path(ge=1),
    session: AsyncSession = Depends(get_session),
):
    """Record human approval, bound to the message's exact current content."""
    message = await _get_message(session, message_id)
    controls = SendControls(session)

    try:
        approval = await controls.approve(
            message, approved_by=recorded_actor(request, payload.approved_by)
        )
    except OutreachGuardError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    await session.commit()
    return {
        "message": _message_out(message),
        "approval": {
            "id": approval.id,
            "content_sha256": approval.content_sha256,
            "approved_by": approval.approved_by,
            "approved_at": approval.approved_at.isoformat(),
            "status": approval.status,
        },
    }


@router.post("/messages/{message_id}/reserve-send")
async def reserve_send(
    message_id: int = Path(ge=1),
    provider: str = Query("gmail", min_length=1),
    session: AsyncSession = Depends(get_session),
):
    """Reserve a send after checking every guard.

    This writes the send-ledger row; it does **not** dispatch mail. Dispatch is
    a separate worker concern, so no API call can deliver a message.

    Returns 409 when approval is missing or stale, the recipient is suppressed,
    or a send has already been reserved for this recipient.
    """
    message = await _get_message(session, message_id)
    controls = SendControls(session)

    try:
        entry = await controls.reserve_send(message, provider=provider)
    except OutreachGuardError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    await session.commit()
    return {
        "message": _message_out(message),
        "ledger": {
            "id": entry.id,
            "dispatch_status": entry.dispatch_status,
            "provider": entry.provider,
            "recipient_normalized": entry.recipient_normalized,
            "reserved_at": entry.reserved_at.isoformat(),
        },
    }


@router.post("/suppressions", status_code=201)
async def add_suppression(payload: SuppressionIn, session: AsyncSession = Depends(get_session)):
    """Add a do-not-contact entry, or reactivate an existing one."""
    suppression = await SendControls(session).add_suppression(
        scope=payload.scope,
        value=payload.value,
        reason=payload.reason,
        source=payload.source,
    )
    await session.commit()
    return {
        "id": suppression.id,
        "scope": suppression.scope,
        "value": suppression.value,
        "reason": suppression.reason,
        "active": suppression.active,
    }


# ---------------------------------------------------------------------------
# Meetings, diligence, commitments, tasks
# ---------------------------------------------------------------------------


@router.get("/targets/{target_id}/meetings")
async def list_meetings(target_id: int = Path(ge=1), session: AsyncSession = Depends(get_session)):
    await _get_target(session, target_id)
    result = await session.execute(
        select(InvestorMeeting)
        .where(InvestorMeeting.target_id == target_id)
        .order_by(InvestorMeeting.starts_at)
    )
    meetings = result.scalars().all()
    return {
        "items": [
            {
                "id": m.id,
                "title": m.title,
                "starts_at": m.starts_at.isoformat(),
                "ends_at": m.ends_at.isoformat(),
                "status": m.status,
                "location": m.location,
                "outcome_note": m.outcome_note,
            }
            for m in meetings
        ],
        "total": len(meetings),
    }


@router.get("/targets/{target_id}/diligence")
async def list_diligence(
    target_id: int = Path(ge=1),
    status: TaskStatus | None = Query(None),
    session: AsyncSession = Depends(get_session),
):
    """Diligence requests for a target, with overdue items flagged."""
    await _get_target(session, target_id)
    query = select(DiligenceRequest).where(DiligenceRequest.target_id == target_id)
    if status:
        query = query.where(DiligenceRequest.status == status)
    result = await session.execute(query.order_by(DiligenceRequest.due_at))
    items = result.scalars().all()

    return {
        "items": [
            {
                "id": d.id,
                "item": d.item,
                "category": d.category,
                "status": d.status,
                "due_at": d.due_at.isoformat() if d.due_at else None,
                "provided_at": d.provided_at.isoformat() if d.provided_at else None,
                "artifact_uri": d.artifact_uri,
                "is_overdue": d.is_overdue,
            }
            for d in items
        ],
        "total": len(items),
        "overdue": sum(1 for d in items if d.is_overdue),
    }


@router.get("/rounds/{round_id}/commitments")
async def list_commitments(
    round_id: int = Path(ge=1), session: AsyncSession = Depends(get_session)
):
    await _get_round(session, round_id)
    result = await session.execute(select(Commitment).where(Commitment.round_id == round_id))
    commitments = result.scalars().all()
    return {
        "items": [
            {
                "id": c.id,
                "investor_name": c.investor_name,
                "amount": _dec(c.amount),
                "currency": c.currency,
                "status": c.status,
                "is_hard": c.is_hard,
                "note": c.note,
            }
            for c in commitments
        ],
        "total": len(commitments),
    }


@router.post("/rounds/{round_id}/commitments", status_code=201)
async def create_commitment(
    payload: CommitmentIn,
    round_id: int = Path(ge=1),
    session: AsyncSession = Depends(get_session),
):
    """Record a soft circle or firm commitment."""
    await _get_round(session, round_id)

    commitment = Commitment(round_id=round_id, **payload.model_dump())
    session.add(commitment)
    await session.commit()
    await session.refresh(commitment)
    return {
        "id": commitment.id,
        "investor_name": commitment.investor_name,
        "amount": _dec(commitment.amount),
        "status": commitment.status,
        "is_hard": commitment.is_hard,
    }


@router.get("/rounds/{round_id}/tasks")
async def list_tasks(
    round_id: int = Path(ge=1),
    status: TaskStatus | None = Query(None),
    session: AsyncSession = Depends(get_session),
):
    await _get_round(session, round_id)
    query = select(FundraisingTask).where(FundraisingTask.round_id == round_id)
    if status:
        query = query.where(FundraisingTask.status == status)
    result = await session.execute(query.order_by(FundraisingTask.due_at))
    tasks = result.scalars().all()
    return {
        "items": [
            {
                "id": t.id,
                "title": t.title,
                "assignee": t.assignee,
                "status": t.status,
                "due_at": t.due_at.isoformat() if t.due_at else None,
            }
            for t in tasks
        ],
        "total": len(tasks),
    }
