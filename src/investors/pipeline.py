"""Investor pipeline transitions and round progress.

Ported from outreachr @ 203b66ad (Apache-2.0), ``targets`` / ``pipeline_events``
in ``packages/core/src/migrations.ts``.

Stage changes go through :meth:`PipelineService.transition` so every change
writes a :class:`~src.database.models.PipelineEvent`. The event log is how round
progress and conversion are reconstructed, so a stage set directly on the model
would leave the history wrong.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import (
    COMMITTED_STAGES,
    TARGET_STAGE_ORDER,
    TERMINAL_TARGET_STAGES,
    CommitmentStatus,
    TargetStage,
)
from src.database.models import (
    Commitment,
    FundraisingRound,
    InvestorTarget,
    PipelineEvent,
)
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = ["PipelineService", "RoundProgress", "StageCount"]

_STAGE_RANK = {stage: i for i, stage in enumerate(TARGET_STAGE_ORDER)}


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@dataclass(frozen=True)
class StageCount:
    stage: TargetStage
    count: int


@dataclass(frozen=True)
class RoundProgress:
    """Where a round stands.

    ``hard_committed`` is money under a signed agreement, received or not.
    ``soft_committed`` is everything short of that. ``amounts`` gives each step on
    its own, so interest is never reported as money.
    """

    round_id: int
    target_amount: Decimal | None
    soft_committed: Decimal
    hard_committed: Decimal
    total_targets: int
    active_targets: int
    passed: int
    committed: int
    amount_requested: Decimal
    amounts: dict[CommitmentStatus, Decimal]
    stage_counts: tuple[StageCount, ...]

    @property
    def received(self) -> Decimal:
        return self.amounts[CommitmentStatus.WIRED]

    @property
    def promised(self) -> Decimal:
        """Firm in writing or signed, and not yet in the bank."""
        return self.amounts[CommitmentStatus.HARD] + self.amounts[CommitmentStatus.SIGNED]

    @property
    def hard_pct(self) -> Decimal | None:
        """Hard commitments as a fraction of target."""
        if not self.target_amount:
            return None
        return self.hard_committed / self.target_amount

    @property
    def remaining(self) -> Decimal | None:
        """Amount still to raise against hard commitments only."""
        if self.target_amount is None:
            return None
        return self.target_amount - self.hard_committed


class InvalidTransitionError(ValueError):
    """Raised for a stage change that the pipeline does not allow."""


class PipelineService:
    """Moves targets through the pipeline and reports round progress."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def transition(
        self,
        target: InvestorTarget,
        to_stage: TargetStage,
        *,
        actor: str,
        reason: str | None = None,
        allow_regression: bool = False,
    ) -> PipelineEvent:
        """Move a target to a new stage and record the event.

        Args:
            target: The target to move.
            to_stage: Destination stage.
            actor: Who made the change.
            reason: Why. Required when moving to a terminal stage, because
                "passed" without a reason cannot be learned from.
            allow_regression: Permit moving backwards. Off by default so an
                accidental reset is caught, but legitimate in practice, which is
                why it is a parameter rather than a prohibition.

        Raises:
            InvalidTransitionError: For a no-op, an unexplained terminal move, a
                move out of a terminal stage, or an unpermitted regression.
        """
        from_stage = target.stage

        if from_stage == to_stage:
            raise InvalidTransitionError(f"Target is already at {to_stage}")

        if to_stage in TERMINAL_TARGET_STAGES and not (reason and reason.strip()):
            raise InvalidTransitionError(f"A reason is required when moving a target to {to_stage}")

        if from_stage in TERMINAL_TARGET_STAGES and not allow_regression:
            raise InvalidTransitionError(
                f"Target is at terminal stage {from_stage}; pass allow_regression " f"to reopen it"
            )

        if (
            not allow_regression
            and from_stage in _STAGE_RANK
            and to_stage in _STAGE_RANK
            and _STAGE_RANK[to_stage] < _STAGE_RANK[from_stage]
        ):
            raise InvalidTransitionError(
                f"{to_stage} is behind {from_stage}; pass allow_regression to move back"
            )

        target.stage = to_stage
        event = PipelineEvent(
            target_id=target.id,
            from_stage=from_stage,
            to_stage=to_stage,
            reason=reason,
            actor=actor,
            occurred_at=_utcnow(),
        )
        self.session.add(event)
        await self.session.flush()

        logger.info(
            "Pipeline transition",
            target_id=target.id,
            from_stage=str(from_stage),
            to_stage=str(to_stage),
            actor=actor,
        )
        return event

    async def history(self, target_id: int) -> Sequence[PipelineEvent]:
        """Full transition history for a target, oldest first."""
        result = await self.session.execute(
            select(PipelineEvent)
            .where(PipelineEvent.target_id == target_id)
            .order_by(PipelineEvent.occurred_at, PipelineEvent.id)
        )
        return result.scalars().all()

    async def targets_for_round(
        self, round_id: int, *, stage: TargetStage | None = None
    ) -> Sequence[InvestorTarget]:
        """Targets in a round, highest priority first."""
        query = select(InvestorTarget).where(InvestorTarget.round_id == round_id)
        if stage is not None:
            query = query.where(InvestorTarget.stage == stage)
        result = await self.session.execute(
            query.order_by(InvestorTarget.priority.desc(), InvestorTarget.id)
        )
        return result.scalars().all()

    async def progress(self, round_id: int) -> RoundProgress:
        """Summarise a round: commitments, counts and stage distribution."""
        fundraising_round = await self.session.get(FundraisingRound, round_id)

        counts_result = await self.session.execute(
            select(InvestorTarget.stage, func.count(InvestorTarget.id))
            .where(InvestorTarget.round_id == round_id)
            .group_by(InvestorTarget.stage)
        )
        counts = dict(counts_result.all())

        commitments_result = await self.session.execute(
            select(Commitment).where(Commitment.round_id == round_id)
        )
        amounts = {s: Decimal(0) for s in CommitmentStatus if s != CommitmentStatus.WITHDRAWN}
        soft = Decimal(0)
        hard = Decimal(0)
        for commitment in commitments_result.scalars().all():
            if commitment.status == CommitmentStatus.WITHDRAWN:
                continue
            amounts[commitment.status] += commitment.amount
            if commitment.is_hard:
                hard += commitment.amount
            else:
                soft += commitment.amount
        requested = await self.session.scalar(
            select(func.sum(InvestorTarget.amount_requested)).where(
                InvestorTarget.round_id == round_id, InvestorTarget.stage != TargetStage.PASSED
            )
        )

        total = sum(counts.values())
        passed = counts.get(TargetStage.PASSED, 0)
        committed = sum(counts.get(s, 0) for s in COMMITTED_STAGES)

        return RoundProgress(
            round_id=round_id,
            target_amount=(fundraising_round.target_amount if fundraising_round else None),
            soft_committed=soft,
            hard_committed=hard,
            total_targets=total,
            active_targets=total - passed - committed,
            passed=passed,
            committed=committed,
            amount_requested=requested or Decimal(0),
            amounts=amounts,
            stage_counts=tuple(
                StageCount(stage=s, count=counts[s]) for s in sorted(counts, key=str)
            ),
        )
