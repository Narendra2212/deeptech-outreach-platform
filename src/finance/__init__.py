"""Deterministic financial calculation engine.

All authoritative financial figures (burn, runway, cap table, dilution,
liquidation waterfall) are computed here with :class:`decimal.Decimal`.

LLM agents must never compute these values themselves; they call into this
package and report what it returns.
"""

from src.finance.metrics import (
    LatestMetrics,
    MonthDerived,
    RoundModel,
    RoundModelRow,
    WaterfallResult,
    add_months,
    cap_totals,
    derive,
    dilution_walk,
    latest_metrics,
    model_round,
    safe_implied_pct,
    waterfall,
)
from src.finance.service import FinancialService, UnapprovedDataError

__all__ = [
    "FinancialService",
    "LatestMetrics",
    "MonthDerived",
    "RoundModel",
    "RoundModelRow",
    "UnapprovedDataError",
    "WaterfallResult",
    "add_months",
    "cap_totals",
    "derive",
    "dilution_walk",
    "latest_metrics",
    "model_round",
    "safe_implied_pct",
    "waterfall",
]
