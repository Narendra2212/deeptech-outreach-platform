"""Deterministic financial and cap-table mathematics.

Ported from IR Kit ``public/js/metrics.js`` -- "Shared financial + cap table
math. Pure functions -- the numbers investors see all come from here."

Upstream provenance
-------------------
Repository : https://github.com/howieyoung/ir-kit
Commit     : 5f1c0b93c29c5171be9de9ae6fef97d9ac2edddf (branch ``main``)
Retrieved  : 2026-02-14
Licence    : MIT -- Copyright (c) 2026 Howie Young
Source path: ``public/js/metrics.js``
Full licence text: ``licenses/third_party/ir-kit-LICENSE.txt``

Modifications relative to upstream
----------------------------------
* JavaScript ``Number`` (IEEE-754 binary float) replaced with
  :class:`decimal.Decimal` so monetary results are exact and auditable.
* ``Infinity`` runway replaced with ``runway is None`` plus the explicit
  :attr:`LatestMetrics.cash_flow_positive` flag; Python has no idiomatic
  numeric infinity for money.
* Plain objects replaced with frozen dataclasses so results are immutable.
* Naming converted to ``snake_case``.

Calculation semantics (null handling, cumulative-cash advance, the post-money
SAFE percentage method, and the closed-form option-pool top-up) are preserved
exactly; see ``tests/unit/test_finance_metrics.py`` for the equivalence cases.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

__all__ = [
    "LatestMetrics",
    "MonthDerived",
    "RoundModel",
    "RoundModelRow",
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

ZERO = Decimal(0)
ONE = Decimal(1)

# Revenue and cost components that determine whether a month carries real data.
# Mirrors the upstream ``hasData`` probe exactly.
_DATA_KEYS = ("saas", "ads", "fde", "otherRev", "payroll", "infra", "other")

_REVENUE_KEYS = ("saas", "ads", "fde", "otherRev")
_COST_KEYS = ("payroll", "infra", "other")


def _to_decimal(value: Any) -> Decimal | None:
    """Coerce a JSON-ish scalar to Decimal, or ``None`` if it is not a number.

    Mirrors the upstream guard ``v === null || undefined || isNaN(v)``.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return None if value.is_nan() else value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return Decimal(str(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = Decimal(text)
        except InvalidOperation:
            return None
        return None if parsed.is_nan() else parsed
    return None


def _n(value: Any) -> Decimal:
    """Upstream ``n()``: treat null / undefined / NaN as zero."""
    coerced = _to_decimal(value)
    return ZERO if coerced is None else coerced


def _has_value(row: Mapping[str, Any], key: str) -> bool:
    """Upstream truthiness probe: present, non-null and non-zero."""
    return _to_decimal(row.get(key)) not in (None, ZERO)


@dataclass(frozen=True)
class MonthDerived:
    """One month of financials with derived totals.

    ``revenue``, ``costs``, ``pnl`` and ``cash`` are ``None`` for months that
    carry no revenue or cost data, matching upstream behaviour so that empty
    future months are not reported as breaking even on zero cash.
    """

    month: str
    revenue: Decimal | None
    costs: Decimal | None
    pnl: Decimal | None
    cash: Decimal | None
    source: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def get(self, key: str) -> Any:
        """Read a passthrough input field (headcount, traffic, users, ...)."""
        return self.source.get(key)


def derive(financials: Mapping[str, Any]) -> list[MonthDerived]:
    """Expand monthly rows into revenue, costs, P&L and cumulative cash.

    Cash is carried forward across months and only advances for months that
    carry data; a data-less month leaves the balance untouched rather than
    resetting it.

    Args:
        financials: Mapping with ``openingCash`` and a ``months`` sequence of
            row mappings keyed as in the upstream schema.

    Returns:
        Derived months sorted ascending by ``month`` (``"YYYY-MM"``).
    """
    rows: Sequence[Mapping[str, Any]] = financials.get("months") or []
    ordered = sorted(rows, key=lambda r: str(r.get("month", "")))

    cash = _n(financials.get("openingCash"))
    out: list[MonthDerived] = []

    for row in ordered:
        revenue = sum((_n(row.get(k)) for k in _REVENUE_KEYS), ZERO)
        costs = sum((_n(row.get(k)) for k in _COST_KEYS), ZERO)
        has_data = any(_to_decimal(row.get(k)) is not None for k in _DATA_KEYS)

        pnl = (revenue - costs) if has_data else None
        if pnl is not None:
            cash = cash + pnl + _n(row.get("inflow"))

        out.append(
            MonthDerived(
                month=str(row.get("month", "")),
                revenue=revenue if has_data else None,
                costs=costs if has_data else None,
                pnl=pnl,
                cash=cash if has_data else None,
                source=dict(row),
            )
        )

    return out


def add_months(year_month: str, k: int) -> str:
    """Shift a ``"YYYY-MM"`` label by ``k`` calendar months."""
    year_text, month_text = year_month.split("-")[:2]
    year, month = int(year_text), int(month_text)
    index = year * 12 + (month - 1) + k
    return f"{index // 12}-{index % 12 + 1:02d}"


def _same_month_last_year(candidate: str, current: str) -> bool:
    cy, cm = candidate.split("-")[:2]
    ny, nm = current.split("-")[:2]
    return cm == nm and int(cy) == int(ny) - 1


@dataclass(frozen=True)
class LatestMetrics:
    """Headline metrics for the most recent month carrying data."""

    month: str
    revenue: Decimal | None
    mom: Decimal | None
    arr_run_rate: Decimal | None
    saas_share: Decimal | None
    pnl: Decimal | None
    burn3: Decimal
    cash: Decimal | None
    runway: Decimal | None
    cash_flow_positive: bool
    zero_cash: str | None
    traffic: Any
    traffic_yoy: Decimal | None
    pages: Any
    platforms: Any
    paying: Any
    invoices: Any
    rev_per_invoice: Decimal | None
    rev_per_invoice_mom: Decimal | None
    users: Any
    users_mom: Decimal | None
    headcount: Any
    series: list[MonthDerived] = field(default_factory=list, repr=False)

    @property
    def monthly_burn(self) -> Decimal:
        """Positive magnitude of monthly net burn; zero when cash-flow positive."""
        return ZERO if self.burn3 >= ZERO else -self.burn3


def latest_metrics(financials: Mapping[str, Any]) -> LatestMetrics | None:
    """Compute headline metrics, including 3-month average burn and runway.

    ``burn3`` is the mean P&L across the trailing three months with data and is
    signed: negative means burning cash. Runway is ``cash / -burn3``; when
    ``burn3 >= 0`` the company is cash-flow positive, so ``runway`` is ``None``
    and :attr:`LatestMetrics.cash_flow_positive` is ``True``.

    Returns:
        Metrics for the latest month with data, or ``None`` when no month has data.
    """
    series = [m for m in derive(financials) if m.pnl is not None]
    if not series:
        return None

    cur = series[-1]
    prev = series[-2] if len(series) > 1 else None
    yoy = next((m for m in series if _same_month_last_year(m.month, cur.month)), None)

    last3 = series[-3:]
    burn3 = sum((m.pnl for m in last3), ZERO) / Decimal(len(last3))

    cash_flow_positive = burn3 >= ZERO
    cur_cash = cur.cash if cur.cash is not None else ZERO
    runway = None if cash_flow_positive else cur_cash / -burn3

    zero_cash = None
    if runway is not None:
        zero_cash = add_months(cur.month, int(math.floor(runway)))

    revenue = cur.revenue
    cur_invoices = _to_decimal(cur.get("invoices"))
    prev_invoices = _to_decimal(prev.get("invoices")) if prev else None
    cur_traffic = _to_decimal(cur.get("traffic"))
    cur_users = _to_decimal(cur.get("users"))

    mom = None
    if prev is not None and prev.revenue not in (None, ZERO) and revenue is not None:
        mom = (revenue - prev.revenue) / prev.revenue

    saas_share = None
    if revenue not in (None, ZERO):
        saas_share = _n(cur.get("saas")) / revenue

    traffic_yoy = None
    if cur_traffic is not None and yoy is not None:
        yoy_traffic = _to_decimal(yoy.get("traffic"))
        if yoy_traffic not in (None, ZERO):
            traffic_yoy = (cur_traffic - yoy_traffic) / yoy_traffic

    rev_per_invoice = None
    if cur_invoices not in (None, ZERO) and revenue is not None:
        rev_per_invoice = revenue / cur_invoices

    rev_per_invoice_mom = None
    if (
        rev_per_invoice is not None
        and prev is not None
        and prev_invoices not in (None, ZERO)
        and prev.revenue not in (None, ZERO)
    ):
        prev_rpi = prev.revenue / prev_invoices
        rev_per_invoice_mom = (rev_per_invoice - prev_rpi) / prev_rpi

    users_mom = None
    if cur_users is not None and prev is not None:
        prev_users = _to_decimal(prev.get("users"))
        if prev_users not in (None, ZERO):
            users_mom = (cur_users - prev_users) / prev_users

    return LatestMetrics(
        month=cur.month,
        revenue=revenue,
        mom=mom,
        arr_run_rate=None if revenue is None else revenue * Decimal(12),
        saas_share=saas_share,
        pnl=cur.pnl,
        burn3=burn3,
        cash=cur.cash,
        runway=runway,
        cash_flow_positive=cash_flow_positive,
        zero_cash=zero_cash,
        traffic=cur.get("traffic"),
        traffic_yoy=traffic_yoy,
        pages=cur.get("pages"),
        platforms=cur.get("platforms"),
        paying=cur.get("paying"),
        invoices=cur.get("invoices"),
        rev_per_invoice=rev_per_invoice,
        rev_per_invoice_mom=rev_per_invoice_mom,
        users=cur.get("users"),
        users_mom=users_mom,
        headcount=cur.get("headcount"),
        series=series,
    )


def cap_totals(cap: Mapping[str, Any]) -> tuple[Decimal, Decimal]:
    """Return ``(total_shares, unallocated_pool_shares)`` from a cap table."""
    stakeholders: Sequence[Mapping[str, Any]] = cap.get("stakeholders") or []
    shares = sum((_n(r.get("shares")) for r in stakeholders), ZERO)
    pool_shares = sum(
        (_n(r.get("shares")) for r in stakeholders if r.get("type") == "Pool"), ZERO
    )
    return shares, pool_shares


def safe_implied_pct(safe: Mapping[str, Any]) -> Decimal | None:
    """Ownership a SAFE implies on its own cap: ``principal / cap``."""
    principal = _n(safe.get("principal"))
    cap_value = _n(safe.get("cap"))
    if principal > ZERO and cap_value > ZERO:
        return principal / cap_value
    return None


@dataclass(frozen=True)
class RoundModelRow:
    """One holder's post-round position."""

    name: str
    group: str
    shares: Decimal
    pct: Decimal


@dataclass(frozen=True)
class RoundModel:
    """Modelled priced round under the post-money SAFE percentage method."""

    post: Decimal
    new_pct: Decimal
    safe_pct_total: Decimal
    existing_pool_pct: Decimal
    pool_top_up_pct: Decimal
    dilution_factor: Decimal
    total_shares: Decimal
    price_per_share: Decimal
    rows: list[RoundModelRow]
    total_pct: Decimal


def model_round(
    cap: Mapping[str, Any],
    *,
    pre_money: Decimal | int | float | str,
    new_money: Decimal | int | float | str,
    pool_target: Decimal | int | float | str,
) -> RoundModel | None:
    """Model a priced round using the post-money SAFE percentage method.

    Each post-money SAFE locks ``principal / effective_cap`` immediately
    pre-round and is then diluted by the new money and any pool top-up. The
    effective cap is ``min(cap, (1 - discount) * post_money)`` when both a cap
    and a discount exist. The option-pool top-up is solved in closed form so
    the post-round unallocated pool lands on ``pool_target``.

    Args:
        cap: Cap table with ``stakeholders`` and ``safes`` sequences.
        pre_money: Pre-money valuation.
        new_money: New capital invested in this round.
        pool_target: Desired post-round unallocated pool, as a fraction of post.

    Returns:
        The modelled round, or ``None`` when the cap table has no shares or the
        post-money valuation is zero.
    """
    pre = _n(pre_money)
    new = _n(new_money)
    target = _n(pool_target)

    existing_shares, pool_shares = cap_totals(cap)
    post = pre + new
    if existing_shares == ZERO or post == ZERO:
        return None

    new_pct = new / post

    safes: list[dict[str, Any]] = []
    for s in cap.get("safes") or []:
        principal = _n(s.get("principal"))
        if principal <= ZERO:
            continue
        cap_value = _n(s.get("cap"))
        discount = _n(s.get("discount"))

        if cap_value > ZERO and discount > ZERO:
            eff = min(cap_value, (ONE - discount) * post)
        elif cap_value > ZERO:
            eff = cap_value
        elif discount > ZERO:
            eff = (ONE - discount) * post
        else:
            eff = None

        safes.append(
            {
                "investor": s.get("investor"),
                "eff_cap": eff,
                "pre_pct": (principal / eff) if eff not in (None, ZERO) else ZERO,
            }
        )

    safe_pct_total = sum((s["pre_pct"] for s in safes), ZERO)

    # Existing unallocated pool as a share of the pre-round company,
    # measured after SAFE conversion.
    existing_pool_pct = (pool_shares / existing_shares) * (ONE - safe_pct_total)

    # Closed-form pool top-up as a percentage of post-money. The upstream
    # `(1 - e || 1)` idiom guards a zero denominator, so preserve it.
    denominator = ONE - existing_pool_pct
    if denominator == ZERO:
        denominator = ONE
    pool_top_up_pct = max(
        ZERO, (target - existing_pool_pct * (ONE - new_pct)) / denominator
    )

    # Dilution applied to every pre-round holder.
    dilution_factor = ONE - new_pct - pool_top_up_pct
    total_shares = existing_shares / ((ONE - safe_pct_total) * dilution_factor)
    price_per_share = post / total_shares

    rows: list[RoundModelRow] = []
    for st in cap.get("stakeholders") or []:
        shares = _n(st.get("shares"))
        rows.append(
            RoundModelRow(
                name=str(st.get("name", "")),
                group="existing",
                shares=shares,
                pct=shares / total_shares,
            )
        )

    for s in safes:
        pct = s["pre_pct"] * dilution_factor
        rows.append(
            RoundModelRow(
                name=f"{s['investor']} (SAFE)",
                group="safe",
                shares=pct * total_shares,
                pct=pct,
            )
        )

    if pool_top_up_pct > ZERO:
        rows.append(
            RoundModelRow(
                name="Pool top-up (new)",
                group="pool",
                shares=pool_top_up_pct * total_shares,
                pct=pool_top_up_pct,
            )
        )

    rows.append(
        RoundModelRow(
            name="New investors",
            group="new",
            shares=new_pct * total_shares,
            pct=new_pct,
        )
    )

    return RoundModel(
        post=post,
        new_pct=new_pct,
        safe_pct_total=safe_pct_total,
        existing_pool_pct=existing_pool_pct,
        pool_top_up_pct=pool_top_up_pct,
        dilution_factor=dilution_factor,
        total_shares=total_shares,
        price_per_share=price_per_share,
        rows=rows,
        total_pct=sum((r.pct for r in rows), ZERO),
    )


@dataclass(frozen=True)
class DilutionWalk:
    """Founder ownership through a SAFE -> Seed -> Series A sequence."""

    after_safe: Decimal
    after_seed: Decimal
    after_a: Decimal
    value_at_a: Decimal


def dilution_walk(
    founder_pct: Decimal | int | float | str, scenario: Mapping[str, Any]
) -> DilutionWalk:
    """Walk founder ownership through three sequential rounds.

    This is a planning approximation, not a substitute for a modelled priced
    round; use :func:`model_round` for the authoritative round outcome.
    """
    pct = _n(founder_pct)

    safe_raised = _n(scenario.get("safeRaised"))
    safe_cap = _n(scenario.get("safeCap"))
    safe_dilution = (safe_raised / safe_cap) if safe_raised and safe_cap else ZERO
    after_safe = pct * (ONE - safe_dilution)

    seed_money = _n(scenario.get("seedMoney"))
    seed_post = _n(scenario.get("seedPost"))
    seed_dilution = (seed_money / seed_post) if seed_money and seed_post else ZERO
    after_seed = after_safe * (ONE - seed_dilution - _n(scenario.get("seedPool")))

    a_money = _n(scenario.get("aMoney"))
    a_post = _n(scenario.get("aPost"))
    a_dilution = (a_money / a_post) if a_money and a_post else ZERO
    after_a = after_seed * (ONE - a_dilution - _n(scenario.get("aPool")))

    return DilutionWalk(
        after_safe=after_safe,
        after_seed=after_seed,
        after_a=after_a,
        value_at_a=after_a * _n(a_post),
    )


@dataclass(frozen=True)
class WaterfallResult:
    """Outcome of a 1x non-participating preference waterfall."""

    pref_take: Decimal
    converts: bool
    common: Decimal
    founder: Decimal
    moic: Decimal | None


def waterfall(
    exit_value: Decimal | int | float | str,
    *,
    pref_invested: Decimal | int | float | str,
    pref_pct: Decimal | int | float | str,
    founder_pct: Decimal | int | float | str,
    multiple: Decimal | int | float | str = 1,
) -> WaterfallResult:
    """Split an exit under a 1x non-participating liquidation preference.

    Preferred holders take the greater of their preference and their
    as-converted share, capped by the exit value. ``converts`` is ``True`` when
    converting to common beats taking the preference.
    """
    exit_amount = _n(exit_value)
    invested = _n(pref_invested)
    pref_share = _n(pref_pct)
    founder_share = _n(founder_pct)
    mult = _n(multiple)

    preference = invested * mult
    as_converted = pref_share * exit_amount
    pref_take = max(min(exit_amount, preference), as_converted)
    common = exit_amount - pref_take

    founder = ZERO
    if common > ZERO and pref_share != ONE:
        founder = common * (founder_share / (ONE - pref_share))

    return WaterfallResult(
        pref_take=pref_take,
        converts=as_converted > min(exit_amount, preference),
        common=common,
        founder=founder,
        moic=(pref_take / invested) if invested != ZERO else None,
    )
