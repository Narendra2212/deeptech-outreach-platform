"""Financial service: bridges stored records to the calculation engine.

:mod:`src.finance.metrics` is pure arithmetic and knows nothing about the
database. This module loads records, hands them to the engine, and enforces the
controls that make a resulting figure safe to publish:

* **Actuals are not mixed with forecasts.** Every query selects one
  :class:`~src.config.constants.FinancialBasis`. There is no "all periods" read,
  because combining an actual January with a forecast February produces a number
  that is neither.
* **External figures require approval.** :meth:`FinancialService.metrics_for_external_use`
  restricts to approved actuals. Anything leaving the company goes through it.
* **Mutations are audited.** Approval and rejection append to the immutable
  trail rather than only setting a column.

No LLM participates in any of this. Agents read the results; they never compute
them.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import (
    FinancialAuditAction,
    FinancialBasis,
    ReviewStatus,
    StakeholderType,
)
from src.database.models import (
    CapTableStakeholder,
    FinancialAuditEntry,
    FinancialPeriod,
    SafeInstrument,
)
from src.finance.metrics import (
    LatestMetrics,
    MonthDerived,
    RoundModel,
    derive,
    latest_metrics,
    model_round,
)
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = ["FinancialService", "UnapprovedDataError"]


class UnapprovedDataError(RuntimeError):
    """Raised when unapproved figures are requested for external use."""


def _json_safe(value: Any) -> Any:
    """Render a value for the audit trail without losing precision.

    Decimals become strings; floats would silently round them.
    """
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


class FinancialService:
    """Read and approve financial records, and compute figures from them."""

    def __init__(self, session: AsyncSession):
        self.session = session

    # -- reads -----------------------------------------------------------

    async def list_periods(
        self,
        *,
        basis: FinancialBasis = FinancialBasis.ACTUAL,
        approved_only: bool = False,
    ) -> Sequence[FinancialPeriod]:
        """Return periods for a single basis, ordered by month.

        Args:
            basis: Exactly one basis. Mixing actuals and forecasts is not
                offered, by design.
            approved_only: Restrict to approved records.
        """
        query = select(FinancialPeriod).where(FinancialPeriod.basis == basis)
        if approved_only:
            query = query.where(FinancialPeriod.review_status == ReviewStatus.APPROVED)

        result = await self.session.execute(query.order_by(FinancialPeriod.month))
        return result.scalars().all()

    async def build_financials(
        self,
        *,
        opening_cash: Decimal,
        basis: FinancialBasis = FinancialBasis.ACTUAL,
        approved_only: bool = False,
    ) -> dict[str, Any]:
        """Assemble the input mapping the calculation engine expects.

        Args:
            opening_cash: Cash balance before the first period. This is a
                company-level figure the caller must supply explicitly; it is
                not inferred, because guessing it silently shifts every
                subsequent cash balance and the runway derived from it.
        """
        periods = await self.list_periods(basis=basis, approved_only=approved_only)
        return {
            "openingCash": opening_cash,
            "months": [p.to_month_row() for p in periods],
        }

    async def derived_months(
        self,
        *,
        opening_cash: Decimal,
        basis: FinancialBasis = FinancialBasis.ACTUAL,
        approved_only: bool = False,
    ) -> list[MonthDerived]:
        """Per-month revenue, costs, P&L and cumulative cash."""
        financials = await self.build_financials(
            opening_cash=opening_cash, basis=basis, approved_only=approved_only
        )
        return derive(financials)

    async def latest_metrics(
        self,
        *,
        opening_cash: Decimal,
        basis: FinancialBasis = FinancialBasis.ACTUAL,
        approved_only: bool = False,
    ) -> LatestMetrics | None:
        """Headline metrics: burn, runway, zero-cash month and growth ratios.

        Returns ``None`` when no period carries data.
        """
        financials = await self.build_financials(
            opening_cash=opening_cash, basis=basis, approved_only=approved_only
        )
        return latest_metrics(financials)

    async def metrics_for_external_use(
        self, *, opening_cash: Decimal
    ) -> LatestMetrics:
        """Metrics safe to put in front of an investor or board.

        Restricted to approved actuals. Use this for investor updates, board
        reports and data-room documents.

        Raises:
            UnapprovedDataError: If no approved actual period exists. Failing is
                deliberate: silently falling back to draft or forecast figures is
                how a projection ends up presented as a result.
        """
        metrics = await self.latest_metrics(
            opening_cash=opening_cash,
            basis=FinancialBasis.ACTUAL,
            approved_only=True,
        )
        if metrics is None:
            raise UnapprovedDataError(
                "No approved actual financial period is available. Approve the "
                "relevant period before using these figures externally."
            )
        return metrics

    # -- cap table -------------------------------------------------------

    async def cap_table(self, *, approved_only: bool = False) -> dict[str, Any]:
        """Assemble the cap table in the shape the round model expects.

        Only active stakeholders and outstanding (unconverted) SAFEs are
        included; a converted SAFE has already become shares and would
        otherwise be counted twice.
        """
        holder_query = select(CapTableStakeholder).where(
            CapTableStakeholder.is_active.is_(True)
        )
        safe_query = select(SafeInstrument).where(SafeInstrument.converted_on.is_(None))

        if approved_only:
            holder_query = holder_query.where(
                CapTableStakeholder.review_status == ReviewStatus.APPROVED
            )
            safe_query = safe_query.where(
                SafeInstrument.review_status == ReviewStatus.APPROVED
            )

        holders = (await self.session.execute(holder_query)).scalars().all()
        safes = (await self.session.execute(safe_query)).scalars().all()

        return {
            "stakeholders": [h.to_cap_entry() for h in holders],
            "safes": [s.to_safe_entry() for s in safes],
        }

    async def model_round(
        self,
        *,
        pre_money: Decimal,
        new_money: Decimal,
        pool_target: Decimal,
        approved_only: bool = False,
    ) -> RoundModel | None:
        """Model a priced round against the stored cap table.

        Returns ``None`` when the cap table has no shares or the post-money
        valuation is zero.
        """
        cap = await self.cap_table(approved_only=approved_only)
        return model_round(
            cap,
            pre_money=pre_money,
            new_money=new_money,
            pool_target=pool_target,
        )

    async def unallocated_pool_shares(self) -> Decimal:
        """Total shares sitting in the unallocated option pool."""
        query = select(CapTableStakeholder).where(
            CapTableStakeholder.is_active.is_(True),
            CapTableStakeholder.stakeholder_type == StakeholderType.POOL,
        )
        holders = (await self.session.execute(query)).scalars().all()
        return sum((h.shares for h in holders), Decimal(0))

    # -- audit and approval ----------------------------------------------

    async def record_audit(
        self,
        *,
        entity_type: str,
        entity_id: int,
        action: FinancialAuditAction,
        actor: str,
        changes: dict[str, Any] | None = None,
        reason: str | None = None,
    ) -> FinancialAuditEntry:
        """Append an entry to the immutable financial audit trail.

        Existing entries are never updated or deleted.
        """
        entry = FinancialAuditEntry(
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            actor=actor,
            changes=json.loads(json.dumps(changes or {}, default=_json_safe)),
            reason=reason,
        )
        self.session.add(entry)
        await self.session.flush()

        logger.info(
            "Financial audit entry recorded",
            entity_type=entity_type,
            entity_id=entity_id,
            action=str(action),
            actor=actor,
        )
        return entry

    async def approve_period(
        self, period: FinancialPeriod, *, actor: str, reason: str | None = None
    ) -> FinancialPeriod:
        """Approve a period for external use and audit the transition.

        Raises:
            ValueError: If the period is already approved. Re-approving would
                add a misleading second approval to the trail.
        """
        if period.review_status == ReviewStatus.APPROVED:
            raise ValueError(f"Period {period.month} is already approved")

        previous = period.review_status
        period.review_status = ReviewStatus.APPROVED
        period.approved_by = actor
        # Naive UTC, matching the DateTime columns used across the schema.
        # datetime.utcnow() is deprecated in 3.12 and slated for removal.
        period.approved_at = datetime.now(UTC).replace(tzinfo=None)

        await self.record_audit(
            entity_type="financial_period",
            entity_id=period.id,
            action=FinancialAuditAction.APPROVED,
            actor=actor,
            changes={
                "review_status": {"from": str(previous), "to": str(ReviewStatus.APPROVED)}
            },
            reason=reason,
        )
        return period

    async def reject_period(
        self, period: FinancialPeriod, *, actor: str, reason: str
    ) -> FinancialPeriod:
        """Reject a period and audit the transition.

        A reason is required: an unexplained rejection is not reviewable.
        """
        if not reason or not reason.strip():
            raise ValueError("A reason is required when rejecting a financial period")

        previous = period.review_status
        period.review_status = ReviewStatus.REJECTED
        period.approved_by = None
        period.approved_at = None

        await self.record_audit(
            entity_type="financial_period",
            entity_id=period.id,
            action=FinancialAuditAction.REJECTED,
            actor=actor,
            changes={
                "review_status": {"from": str(previous), "to": str(ReviewStatus.REJECTED)}
            },
            reason=reason,
        )
        return period

    async def audit_history(
        self, *, entity_type: str, entity_id: int
    ) -> Sequence[FinancialAuditEntry]:
        """Full audit history for one record, oldest first."""
        query = (
            select(FinancialAuditEntry)
            .where(
                FinancialAuditEntry.entity_type == entity_type,
                FinancialAuditEntry.entity_id == entity_id,
            )
            .order_by(FinancialAuditEntry.created_at, FinancialAuditEntry.id)
        )
        result = await self.session.execute(query)
        return result.scalars().all()
