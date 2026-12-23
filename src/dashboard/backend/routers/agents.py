"""API over agent runs: listing, review, and execution.

Execution is a separate, explicit endpoint because it costs money and calls an
external provider. Reading and reviewing past runs does neither, so those are
kept apart from it.

Review semantics
----------------
Approving a run marks the *write-up* as reviewed. It does not upgrade the
figures the run quoted: a run that cited provisional numbers stays
unpublishable however many times it is approved. ``is_publishable`` on the
record is the authority, and it is returned on every response so a caller never
has to infer it.
"""

from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai_engine.agents.base import AgentRefusalError
from src.ai_engine.agents.cfo import CFOAgent
from src.ai_engine.agents.providers import (
    ModelCallError,
    ModelNotConfiguredError,
    get_default_model,
)
from src.config.constants import (
    FinancialAuditAction,
    FinancialBasis,
    ReviewStatus,
)
from src.core.identity import recorded_actor
from src.database.connection import get_db
from src.database.models import AgentRun
from src.finance.service import FinancialService, UnapprovedDataError

router = APIRouter(prefix="/api/agents", tags=["agents"])


async def get_session() -> AsyncSession:
    async for session in get_db():
        yield session


def get_model():
    """Provider dependency, overridable in tests and by deployment wiring."""
    return get_default_model()


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class RunIn(BaseModel):
    """A request to run one CFO skill."""

    request: str = Field(min_length=1, max_length=4000)
    actor: str = Field(min_length=1, max_length=200)
    opening_cash: str = Field(
        description="Decimal string. Required: every cash figure depends on it."
    )
    skill: str | None = Field(
        default=None,
        description="Skill to run. When omitted, one is selected from the request.",
    )
    basis: FinancialBasis = FinancialBasis.ACTUAL
    for_external_use: bool = False


class ReviewIn(BaseModel):
    actor: str = Field(min_length=1, max_length=200)
    reason: str | None = None


def _run_out(run: AgentRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "created_at": run.created_at.isoformat(),
        "agent_name": run.agent_name,
        "skill_name": run.skill_name,
        "skill_pack": run.skill_pack,
        "actor": run.actor,
        "request": run.request,
        "output": run.output,
        "figures_used": run.figures_used,
        "figures_month": run.figures_month,
        "figures_basis": run.figures_basis,
        "figures_approved": run.figures_approved,
        "review_status": run.review_status,
        "is_publishable": run.is_publishable,
        "warnings": (run.warnings or {}).get("items", []),
    }


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


@router.get("/runs")
async def list_runs(
    agent_name: str | None = Query(None),
    skill_name: str | None = Query(None),
    review_status: ReviewStatus | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    """List agent runs, newest first."""
    # Runs of the named agents hold investor and customer records. They are listed
    # apart, to people who may see those.
    query = select(AgentRun).where(AgentRun.area.is_(None))
    if agent_name:
        query = query.where(AgentRun.agent_name == agent_name)
    if skill_name:
        query = query.where(AgentRun.skill_name == skill_name)
    if review_status:
        query = query.where(AgentRun.review_status == review_status)

    query = query.order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
    result = await session.execute(query.offset(offset).limit(limit))
    runs = result.scalars().all()

    return {
        "items": [_run_out(r) for r in runs],
        "total": len(runs),
        "offset": offset,
        "limit": limit,
    }


@router.get("/runs/{run_id}")
async def get_run(run_id: int = Path(ge=1), session: AsyncSession = Depends(get_session)):
    """Return one agent run."""
    run = await session.get(AgentRun, run_id)
    if run is None or run.area:
        raise HTTPException(status_code=404, detail=f"No agent run {run_id}")
    return _run_out(run)


# ---------------------------------------------------------------------------
# Review
# ---------------------------------------------------------------------------


async def _reviewed(
    session: AsyncSession,
    run_id: int,
    *,
    status: ReviewStatus,
    action: FinancialAuditAction,
    payload: ReviewIn,
    actor: str,
) -> dict[str, Any]:
    run = await session.get(AgentRun, run_id)
    if run is None or run.area:
        raise HTTPException(status_code=404, detail=f"No agent run {run_id}")
    if run.review_status == status:
        raise HTTPException(status_code=409, detail=f"Run {run_id} is already {status}")

    previous = run.review_status
    run.review_status = status

    # Agent output that quotes company finances is a financial representation,
    # so its review belongs in the financial audit trail alongside the periods.
    await FinancialService(session).record_audit(
        entity_type="agent_run",
        entity_id=run.id,
        action=action,
        actor=actor,
        changes={"review_status": {"from": str(previous), "to": str(status)}},
        reason=payload.reason,
    )
    await session.commit()
    return _run_out(run)


@router.post("/runs/{run_id}/approve")
async def approve_run(
    request: Request,
    payload: ReviewIn,
    run_id: int = Path(ge=1),
    session: AsyncSession = Depends(get_session),
):
    """Approve an agent's write-up.

    This reviews the text, not the figures. A run that quoted unapproved or
    forecast figures remains unpublishable; check ``is_publishable``.
    """
    return await _reviewed(
        session,
        run_id,
        status=ReviewStatus.APPROVED,
        action=FinancialAuditAction.APPROVED,
        payload=payload,
        actor=recorded_actor(request, payload.actor),
    )


@router.post("/runs/{run_id}/reject")
async def reject_run(
    request: Request,
    payload: ReviewIn,
    run_id: int = Path(ge=1),
    session: AsyncSession = Depends(get_session),
):
    """Reject an agent's write-up. A reason is required."""
    if not payload.reason or not payload.reason.strip():
        raise HTTPException(status_code=422, detail="A reason is required when rejecting a run")
    return await _reviewed(
        session,
        run_id,
        status=ReviewStatus.REJECTED,
        action=FinancialAuditAction.REJECTED,
        payload=payload,
        actor=recorded_actor(request, payload.actor),
    )


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


@router.get("/cfo/skills")
async def list_cfo_skills(model=Depends(get_model)):
    """Skills the CFO agent may run, excluding restricted ones."""
    agent = CFOAgent(model)
    return {"items": list(agent.available_skills()), "pack": agent.pack}


@router.post("/cfo/run", status_code=201)
async def run_cfo_skill(
    payload: RunIn,
    session: AsyncSession = Depends(get_session),
    model=Depends(get_model),
):
    """Run a CFO skill and record the result as a draft.

    Calls an external language model provider. The resulting record is always
    DRAFT and requires review before its content may be used externally.
    """
    try:
        opening_cash = Decimal(payload.opening_cash)
    except InvalidOperation as exc:
        raise HTTPException(
            status_code=422,
            detail=f"opening_cash is not a valid decimal: {payload.opening_cash!r}",
        ) from exc

    agent = CFOAgent(model)

    skill = payload.skill or agent.select_skill(payload.request)
    if skill is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "No CFO skill matched the request. Name one explicitly via "
                "'skill', or see GET /api/agents/cfo/skills."
            ),
        )

    service = FinancialService(session)

    try:
        result = await agent.run(
            skill,
            payload.request,
            actor=payload.actor,
            session=session,
            service=service,
            opening_cash=opening_cash,
            basis=payload.basis,
            for_external_use=payload.for_external_use,
        )
    except AgentRefusalError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except UnapprovedDataError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ModelNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ModelCallError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    await session.commit()

    run = await session.get(AgentRun, result.run_id)
    return _run_out(run)
