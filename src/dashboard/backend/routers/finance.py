"""API over Aerora's financial records.

Serialisation note
------------------
Monetary values are emitted as **strings**, not JSON numbers. JSON has no
decimal type and most parsers read numbers as IEEE-754 doubles, so returning
``70000.10`` as a number would hand the client a value that cannot represent
cents exactly. Strings preserve the precision the database and calculation
engine maintain. Clients should parse them with a decimal type.

Ratios (growth rates, ownership percentages) are also strings for the same
reason.
"""

from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import FinancialAuditAction, FinancialBasis, ReviewStatus
from src.core.identity import recorded_actor
from src.database.connection import get_db
from src.database.models import FinancialPeriod
from src.finance.metrics import LatestMetrics, RoundModel
from src.finance.service import FinancialService, UnapprovedDataError

router = APIRouter(prefix="/api/finance", tags=["finance"])


async def get_session() -> AsyncSession:
    async for session in get_db():
        yield session


async def get_service(session: AsyncSession = Depends(get_session)) -> FinancialService:
    return FinancialService(session)


def _money(value: Decimal | None) -> str | None:
    """Render a decimal as an exact string, without altering its scale.

    The scale reflects the stored column or the computation that produced the
    value, so currency read from ``NUMERIC(20,2)`` serialises as ``"70000.00"``
    while an exact ratio serialises as ``"0.8"``. Values are deliberately not
    re-quantised: forcing a scale here would either invent precision or discard
    it, and price-per-share can legitimately run below a cent.
    """
    return None if value is None else str(value)


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


class PeriodIn(BaseModel):
    """A month of financials submitted for recording.

    Component fields accept strings so callers can send exact decimals without
    a float round trip. Omitting a component means "no data", which the
    calculation engine treats differently from zero.
    """

    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")
    basis: FinancialBasis = FinancialBasis.ACTUAL
    currency: str = Field(default="INR", min_length=3, max_length=3)

    saas: Decimal | None = None
    ads: Decimal | None = None
    fde: Decimal | None = None
    other_rev: Decimal | None = None
    payroll: Decimal | None = None
    infra: Decimal | None = None
    other: Decimal | None = None
    inflow: Decimal | None = None

    headcount: int | None = Field(default=None, ge=0)
    traffic: int | None = Field(default=None, ge=0)
    pages: int | None = Field(default=None, ge=0)
    platforms: int | None = Field(default=None, ge=0)
    paying: int | None = Field(default=None, ge=0)
    invoices: int | None = Field(default=None, ge=0)
    users: int | None = Field(default=None, ge=0)

    notes: str | None = None

    @field_validator("currency")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class ReviewIn(BaseModel):
    """Who is approving or rejecting, and why."""

    actor: str = Field(min_length=1, max_length=200)
    reason: str | None = None


class RoundModelIn(BaseModel):
    """Inputs for modelling a priced round."""

    pre_money: Decimal = Field(gt=0)
    new_money: Decimal = Field(gt=0)
    pool_target: Decimal = Field(default=Decimal(0), ge=0, lt=1)
    approved_only: bool = False


# ---------------------------------------------------------------------------
# Serialisers
# ---------------------------------------------------------------------------


def _period_out(period: FinancialPeriod) -> dict[str, Any]:
    return {
        "id": period.id,
        "month": period.month,
        "basis": period.basis,
        "review_status": period.review_status,
        "is_approved": period.is_approved,
        "currency": period.currency,
        "saas": _money(period.saas),
        "ads": _money(period.ads),
        "fde": _money(period.fde),
        "other_rev": _money(period.other_rev),
        "payroll": _money(period.payroll),
        "infra": _money(period.infra),
        "other": _money(period.other),
        "inflow": _money(period.inflow),
        "headcount": period.headcount,
        "traffic": period.traffic,
        "pages": period.pages,
        "platforms": period.platforms,
        "paying": period.paying,
        "invoices": period.invoices,
        "users": period.users,
        "notes": period.notes,
        "approved_by": period.approved_by,
        "approved_at": period.approved_at.isoformat() if period.approved_at else None,
    }


def _metrics_out(metrics: LatestMetrics, *, basis: FinancialBasis, approved_only: bool) -> dict:
    return {
        "month": metrics.month,
        "basis": basis,
        "approved_only": approved_only,
        "revenue": _money(metrics.revenue),
        "arr_run_rate": _money(metrics.arr_run_rate),
        "pnl": _money(metrics.pnl),
        "cash": _money(metrics.cash),
        "burn3": _money(metrics.burn3),
        "monthly_burn": _money(metrics.monthly_burn),
        "cash_flow_positive": metrics.cash_flow_positive,
        "runway_months": _money(metrics.runway),
        "zero_cash_month": metrics.zero_cash,
        "mom_revenue_growth": _money(metrics.mom),
        "saas_share": _money(metrics.saas_share),
        "traffic_yoy": _money(metrics.traffic_yoy),
        "rev_per_invoice": _money(metrics.rev_per_invoice),
        "users_mom": _money(metrics.users_mom),
        "headcount": metrics.headcount,
        "months_of_data": len(metrics.series),
    }


def _round_out(model: RoundModel) -> dict:
    return {
        "post_money": _money(model.post),
        "price_per_share": _money(model.price_per_share),
        "total_shares": _money(model.total_shares),
        "new_investor_pct": _money(model.new_pct),
        "safe_pct_total": _money(model.safe_pct_total),
        "pool_top_up_pct": _money(model.pool_top_up_pct),
        "dilution_factor": _money(model.dilution_factor),
        "total_pct": _money(model.total_pct),
        "rows": [
            {
                "name": r.name,
                "group": r.group,
                "shares": _money(r.shares),
                "pct": _money(r.pct),
            }
            for r in model.rows
        ],
    }


# ---------------------------------------------------------------------------
# Periods
# ---------------------------------------------------------------------------


@router.get("/periods")
async def list_periods(
    basis: FinancialBasis = Query(
        FinancialBasis.ACTUAL,
        description="Exactly one basis. Actuals and forecasts are never combined.",
    ),
    approved_only: bool = Query(False),
    service: FinancialService = Depends(get_service),
):
    """List financial periods for a single basis, ordered by month."""
    periods = await service.list_periods(basis=basis, approved_only=approved_only)
    return {"items": [_period_out(p) for p in periods], "total": len(periods)}


@router.post("/periods", status_code=201)
async def create_period(
    request: Request,
    payload: PeriodIn,
    actor: str = Query(..., min_length=1, description="Who is recording this period"),
    session: AsyncSession = Depends(get_session),
):
    """Record a financial period.

    Created as DRAFT regardless of what the caller sends: a figure becomes
    usable externally only through explicit review.
    """
    service = FinancialService(session)

    existing = await session.execute(
        select(FinancialPeriod).where(
            FinancialPeriod.month == payload.month,
            FinancialPeriod.basis == payload.basis,
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=409,
            detail=f"A {payload.basis} period already exists for {payload.month}",
        )

    period = FinancialPeriod(
        **payload.model_dump(exclude_none=False),
        review_status=ReviewStatus.DRAFT,
    )
    session.add(period)
    await session.flush()

    await service.record_audit(
        entity_type="financial_period",
        entity_id=period.id,
        action=FinancialAuditAction.CREATED,
        actor=recorded_actor(request, actor),
        changes={k: v for k, v in payload.model_dump().items() if v is not None},
    )
    await session.commit()
    return _period_out(period)


async def _get_period(session: AsyncSession, period_id: int) -> FinancialPeriod:
    period = await session.get(FinancialPeriod, period_id)
    if period is None:
        raise HTTPException(status_code=404, detail=f"No financial period {period_id}")
    return period


@router.post("/periods/{period_id}/approve")
async def approve_period(
    request: Request,
    payload: ReviewIn,
    period_id: int = Path(ge=1),
    session: AsyncSession = Depends(get_session),
):
    """Approve a period, making its figures usable externally."""
    service = FinancialService(session)
    period = await _get_period(session, period_id)

    try:
        await service.approve_period(
            period, actor=recorded_actor(request, payload.actor), reason=payload.reason
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    await session.commit()
    return _period_out(period)


@router.post("/periods/{period_id}/reject")
async def reject_period(
    request: Request,
    payload: ReviewIn,
    period_id: int = Path(ge=1),
    session: AsyncSession = Depends(get_session),
):
    """Reject a period. A reason is required."""
    service = FinancialService(session)
    period = await _get_period(session, period_id)

    if not payload.reason or not payload.reason.strip():
        raise HTTPException(status_code=422, detail="A reason is required when rejecting a period")

    await service.reject_period(
        period, actor=recorded_actor(request, payload.actor), reason=payload.reason
    )
    await session.commit()
    return _period_out(period)


# ---------------------------------------------------------------------------
# Derived figures
# ---------------------------------------------------------------------------


def _parse_opening_cash(raw: str) -> Decimal:
    """Parse opening cash from a string to avoid a float round trip."""
    try:
        return Decimal(raw)
    except InvalidOperation as exc:
        raise HTTPException(
            status_code=422, detail=f"opening_cash is not a valid decimal: {raw!r}"
        ) from exc


@router.get("/metrics")
async def get_metrics(
    opening_cash: str = Query(
        ...,
        description=(
            "Cash balance before the first period, as a decimal string. Required "
            "and never inferred: guessing it shifts every later cash balance and "
            "the runway derived from it."
        ),
    ),
    basis: FinancialBasis = Query(FinancialBasis.ACTUAL),
    approved_only: bool = Query(False),
    service: FinancialService = Depends(get_service),
):
    """Burn, runway, zero-cash month and growth ratios.

    Figures are computed by the deterministic engine in ``src.finance``; no
    language model participates.
    """
    metrics = await service.latest_metrics(
        opening_cash=_parse_opening_cash(opening_cash),
        basis=basis,
        approved_only=approved_only,
    )
    if metrics is None:
        raise HTTPException(
            status_code=404,
            detail=f"No {basis} period carries financial data",
        )
    return _metrics_out(metrics, basis=basis, approved_only=approved_only)


@router.get("/metrics/external")
async def get_external_metrics(
    opening_cash: str = Query(...),
    service: FinancialService = Depends(get_service),
):
    """Figures cleared for investor updates, board reports and data rooms.

    Restricted to approved actuals. Returns 409 rather than falling back to
    draft or forecast figures, so a projection cannot be published as a result.
    """
    try:
        metrics = await service.metrics_for_external_use(
            opening_cash=_parse_opening_cash(opening_cash)
        )
    except UnapprovedDataError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return _metrics_out(metrics, basis=FinancialBasis.ACTUAL, approved_only=True)


# ---------------------------------------------------------------------------
# Cap table
# ---------------------------------------------------------------------------


@router.get("/cap-table")
async def get_cap_table(
    approved_only: bool = Query(False),
    service: FinancialService = Depends(get_service),
):
    """Current cap table: active stakeholders and outstanding SAFEs.

    Converted SAFEs are excluded; they have already become shares and counting
    them again would double-count dilution.
    """
    cap = await service.cap_table(approved_only=approved_only)
    return {
        "stakeholders": [
            {"name": s["name"], "type": s["type"], "shares": _money(s["shares"])}
            for s in cap["stakeholders"]
        ],
        "safes": [
            {
                "investor": s["investor"],
                "principal": _money(s["principal"]),
                "cap": _money(s["cap"]),
                "discount": _money(s["discount"]),
            }
            for s in cap["safes"]
        ],
        "unallocated_pool_shares": _money(await service.unallocated_pool_shares()),
    }


@router.post("/round-model")
async def post_round_model(
    payload: RoundModelIn = Body(...),
    service: FinancialService = Depends(get_service),
):
    """Model a priced round against the stored cap table.

    Uses the post-money SAFE percentage method with a closed-form option-pool
    top-up. This is a model, not a recorded transaction; nothing is persisted.
    """
    model = await service.model_round(
        pre_money=payload.pre_money,
        new_money=payload.new_money,
        pool_target=payload.pool_target,
        approved_only=payload.approved_only,
    )
    if model is None:
        raise HTTPException(
            status_code=409,
            detail="Cap table has no shares; record stakeholders before modelling a round",
        )
    return _round_out(model)


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


@router.get("/audit/{entity_type}/{entity_id}")
async def get_audit_history(
    entity_type: str = Path(min_length=1, max_length=100),
    entity_id: int = Path(ge=1),
    service: FinancialService = Depends(get_service),
):
    """Immutable audit history for one financial record, oldest first."""
    entries = await service.audit_history(entity_type=entity_type, entity_id=entity_id)
    return {
        "items": [
            {
                "id": e.id,
                "created_at": e.created_at.isoformat(),
                "action": e.action,
                "actor": e.actor,
                "changes": e.changes,
                "reason": e.reason,
            }
            for e in entries
        ],
        "total": len(entries),
    }
