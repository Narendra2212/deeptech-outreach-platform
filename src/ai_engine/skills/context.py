"""Assembles the context an agent receives when it runs a skill.

This is the join between the two halves of the platform: the skill packs supply
instructions, and :mod:`src.finance` supplies figures. Without it an agent
holding a CFO skill would have no company data and would be tempted to invent or
derive numbers.

The central rule: **figures are supplied, never computed by the model.** Every
value in :class:`FinancialFacts` comes from the deterministic engine, carries its
provenance, and is accompanied by an instruction telling the agent not to
recalculate it. An agent that needs a figure which is not present must ask for
it rather than deriving one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from src.ai_engine.skills.registry import Skill, SkillRegistry, get_registry
from src.config.constants import FinancialBasis
from src.finance.metrics import LatestMetrics
from src.finance.service import FinancialService, UnapprovedDataError
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "FinancialFacts",
    "SkillContext",
    "build_skill_context",
]

#: Prefixed to every context carrying figures. Stated as an instruction rather
#: than a note, because it is a constraint on the agent's behaviour.
_FIGURE_DIRECTIVE = (
    "AUTHORITATIVE FIGURES. The values in FINANCIAL FACTS were computed by the "
    "platform's deterministic financial engine from reviewed company records. "
    "Use them exactly as given. Do not recalculate, re-derive, round or "
    "extrapolate them, and do not substitute your own arithmetic. If you need a "
    "figure that is not listed, say which one and stop; do not estimate it."
)

#: Added when figures come from unapproved records.
_UNAPPROVED_WARNING = (
    "These figures include records that have NOT completed financial review. "
    "They are provisional. Do not put them in an investor update, board report "
    "or data-room document."
)

#: Added when figures are projections rather than recorded results.
_FORECAST_WARNING = (
    "These figures are a {basis}, not recorded actuals. Label them as a "
    "projection wherever they appear and never present them as results."
)


@dataclass(frozen=True)
class FinancialFacts:
    """Verified figures plus the provenance needed to judge their standing.

    Values are exact decimal strings rather than floats, matching how the API
    serialises money, so nothing is lost passing them through a prompt.
    """

    as_of_month: str
    basis: FinancialBasis
    approved_only: bool
    currency: str
    figures: dict[str, str] = field(default_factory=dict)

    @property
    def is_publishable(self) -> bool:
        """Whether these figures may appear in an external representation."""
        return self.basis == FinancialBasis.ACTUAL and self.approved_only

    def render(self) -> str:
        """Format as a block for inclusion in an agent prompt."""
        lines = [
            "FINANCIAL FACTS",
            f"  as of month   : {self.as_of_month}",
            f"  basis         : {self.basis}",
            f"  review state  : {'approved' if self.approved_only else 'includes unapproved records'}",
            f"  currency      : {self.currency}",
        ]
        for name, value in self.figures.items():
            lines.append(f"  {name:<14}: {value}")
        return "\n".join(lines)


def _facts_from_metrics(
    metrics: LatestMetrics,
    *,
    basis: FinancialBasis,
    approved_only: bool,
    currency: str,
) -> FinancialFacts:
    """Project engine output into the fact set handed to an agent.

    Only figures the engine actually computed are included; absent values are
    omitted rather than rendered as zero, so an agent cannot mistake "unknown"
    for "nil".
    """
    candidates: dict[str, Decimal | str | None] = {
        "revenue": metrics.revenue,
        "arr_run_rate": metrics.arr_run_rate,
        "pnl": metrics.pnl,
        "cash": metrics.cash,
        "monthly_burn": metrics.monthly_burn,
        "runway_months": metrics.runway,
        "zero_cash_month": metrics.zero_cash,
        "mom_growth": metrics.mom,
        "saas_share": metrics.saas_share,
        "rev_per_invoice": metrics.rev_per_invoice,
    }

    figures = {
        name: str(value) for name, value in candidates.items() if value is not None
    }

    if metrics.cash_flow_positive:
        # Runway is absent in this case; say why rather than leaving a gap.
        figures["runway_months"] = "not applicable (cash-flow positive)"
    if metrics.headcount is not None:
        figures["headcount"] = str(metrics.headcount)

    return FinancialFacts(
        as_of_month=metrics.month,
        basis=basis,
        approved_only=approved_only,
        currency=currency,
        figures=figures,
    )


@dataclass(frozen=True)
class SkillContext:
    """Everything an agent needs to run one skill."""

    skill: Skill
    facts: FinancialFacts | None = None
    warnings: tuple[str, ...] = ()

    @property
    def executable(self) -> bool:
        """Whether the agent may act on this skill.

        Restricted skills are reference-only, so a context built for one is not
        executable no matter what data accompanies it.
        """
        return not self.skill.restricted

    def render(self) -> str:
        """Assemble the full prompt payload: warnings, figures, instructions."""
        blocks: list[str] = []

        if self.warnings:
            blocks.append("\n".join(f"WARNING: {w}" for w in self.warnings))

        if self.facts is not None:
            blocks.append(_FIGURE_DIRECTIVE)
            blocks.append(self.facts.render())

        blocks.append(self.skill.instructions())
        return "\n\n".join(blocks)


async def build_skill_context(
    skill_name: str,
    *,
    service: FinancialService | None = None,
    opening_cash: Decimal | None = None,
    basis: FinancialBasis = FinancialBasis.ACTUAL,
    for_external_use: bool = False,
    currency: str = "INR",
    registry: SkillRegistry | None = None,
) -> SkillContext:
    """Build the context for running one skill.

    Args:
        skill_name: Skill to run, as registered.
        service: Financial service. When omitted, no figures are attached and
            the skill is returned with its instructions alone, which suits
            skills that need no company data.
        opening_cash: Cash before the first recorded period. Required whenever
            ``service`` is given, because every cash figure depends on it.
        basis: Which basis to read. Actuals and forecasts are never combined.
        for_external_use: When true, figures are restricted to approved actuals
            and the call fails rather than returning provisional numbers.
        currency: Currency label for the rendered facts.
        registry: Skill registry, defaulting to the process-wide one.

    Returns:
        The assembled context. Check :attr:`SkillContext.executable` before
        acting on it.

    Raises:
        SkillNotFoundError: If the skill is not registered.
        ValueError: If a service is supplied without ``opening_cash``.
        UnapprovedDataError: If ``for_external_use`` is set and no approved
            actual period exists.
    """
    registry = registry or get_registry()
    skill = registry.get(skill_name)

    if service is None:
        if skill.restricted:
            return SkillContext(
                skill=skill, warnings=(skill.restriction_reason or "Restricted skill.",)
            )
        return SkillContext(skill=skill)

    if opening_cash is None:
        raise ValueError(
            "opening_cash is required when a financial service is supplied; it is "
            "never inferred because every cash figure depends on it"
        )

    warnings: list[str] = []
    if skill.restricted:
        warnings.append(skill.restriction_reason or "Restricted skill.")

    if for_external_use:
        # Raises UnapprovedDataError rather than degrading to draft figures.
        metrics = await service.metrics_for_external_use(opening_cash=opening_cash)
        effective_basis, approved_only = FinancialBasis.ACTUAL, True
    else:
        metrics = await service.latest_metrics(
            opening_cash=opening_cash, basis=basis, approved_only=False
        )
        effective_basis, approved_only = basis, False

    if metrics is None:
        warnings.append(
            f"No {basis} financial period carries data, so no figures are "
            "available. Do not state any financial figure in your output."
        )
        logger.info("Skill context built without figures", skill=skill_name, basis=str(basis))
        return SkillContext(skill=skill, warnings=tuple(warnings))

    if not approved_only:
        warnings.append(_UNAPPROVED_WARNING)
    if effective_basis != FinancialBasis.ACTUAL:
        warnings.append(_FORECAST_WARNING.format(basis=effective_basis))

    facts = _facts_from_metrics(
        metrics,
        basis=effective_basis,
        approved_only=approved_only,
        currency=currency,
    )

    logger.info(
        "Skill context built",
        skill=skill_name,
        basis=str(effective_basis),
        approved_only=approved_only,
        figures=len(facts.figures),
        restricted=skill.restricted,
    )
    return SkillContext(skill=skill, facts=facts, warnings=tuple(warnings))
