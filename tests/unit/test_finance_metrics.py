"""Equivalence tests for the IR Kit financial maths port.

Every expected value here is hand-computed from the upstream algorithm in
``ir-kit@5f1c0b93`` ``public/js/metrics.js`` so the Python port can be checked
against the original semantics rather than against itself.
"""

from decimal import Decimal

import pytest

from src.finance.metrics import (
    add_months,
    cap_totals,
    derive,
    dilution_walk,
    latest_metrics,
    model_round,
    safe_implied_pct,
    waterfall,
)

D = Decimal

# Monetary results are exact, but ownership percentages come out of divisions
# that do not terminate in base 10 (e.g. shares / (post / 0.7)). Compare those
# at a precision far finer than any cap table needs rather than bit-exactly.
_RATIO_PLACES = D(1).scaleb(-20)


def q(value: Decimal) -> Decimal:
    """Quantize a derived ratio for comparison."""
    return value.quantize(_RATIO_PLACES)


# --------------------------------------------------------------------------
# derive
# --------------------------------------------------------------------------


def test_derive_accumulates_cash_across_months():
    fin = {
        "openingCash": 100_000,
        "months": [
            {"month": "2026-01", "saas": 10_000, "payroll": 30_000},
            {
                "month": "2026-02",
                "saas": 15_000,
                "payroll": 30_000,
                "infra": 5_000,
                "inflow": 50_000,
            },
        ],
    }

    rows = derive(fin)

    assert rows[0].revenue == D(10_000)
    assert rows[0].costs == D(30_000)
    assert rows[0].pnl == D(-20_000)
    # 100,000 - 20,000
    assert rows[0].cash == D(80_000)

    assert rows[1].revenue == D(15_000)
    assert rows[1].costs == D(35_000)
    assert rows[1].pnl == D(-20_000)
    # 80,000 - 20,000 + 50,000 inflow
    assert rows[1].cash == D(110_000)


def test_derive_sorts_months_before_accumulating():
    fin = {
        "openingCash": 0,
        "months": [
            {"month": "2026-02", "saas": 200},
            {"month": "2026-01", "saas": 100},
        ],
    }

    rows = derive(fin)

    assert [r.month for r in rows] == ["2026-01", "2026-02"]
    assert rows[0].cash == D(100)
    assert rows[1].cash == D(300)


def test_derive_leaves_empty_months_null_and_does_not_move_cash():
    """A month with no revenue or cost data must not read as break-even."""
    fin = {
        "openingCash": 50_000,
        "months": [
            {"month": "2026-01", "payroll": 10_000},
            {"month": "2026-02", "headcount": 4},  # no revenue/cost data
        ],
    }

    rows = derive(fin)

    assert rows[0].cash == D(40_000)
    assert rows[1].revenue is None
    assert rows[1].costs is None
    assert rows[1].pnl is None
    assert rows[1].cash is None


def test_derive_treats_explicit_zero_as_data():
    """Zero is real data; only absent/None fields mean 'no data'."""
    rows = derive({"openingCash": 1_000, "months": [{"month": "2026-01", "saas": 0}]})

    assert rows[0].pnl == D(0)
    assert rows[0].cash == D(1_000)


def test_derive_is_exact_where_binary_floats_are_not():
    """0.1 + 0.2 must be exactly 0.3; this is why the port uses Decimal."""
    rows = derive(
        {
            "openingCash": 0,
            "months": [{"month": "2026-01", "saas": D("0.1"), "ads": D("0.2")}],
        }
    )

    assert rows[0].revenue == D("0.3")


# --------------------------------------------------------------------------
# add_months
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "delta", "expected"),
    [
        ("2026-01", 1, "2026-02"),
        ("2026-12", 1, "2027-01"),
        ("2026-01", -1, "2025-12"),
        ("2026-03", 7, "2026-10"),
        ("2026-06", 0, "2026-06"),
        ("2026-11", 14, "2028-01"),
    ],
)
def test_add_months(start, delta, expected):
    assert add_months(start, delta) == expected


# --------------------------------------------------------------------------
# latest_metrics -- burn and runway
# --------------------------------------------------------------------------


def _three_burning_months():
    return {
        "openingCash": 100_000,
        "months": [
            {"month": "2026-01", "payroll": 10_000},
            {"month": "2026-02", "payroll": 10_000},
            {"month": "2026-03", "payroll": 10_000},
        ],
    }


def test_latest_metrics_burn_runway_and_zero_cash():
    m = latest_metrics(_three_burning_months())

    assert m is not None
    assert m.month == "2026-03"
    # cash: 100,000 -> 90,000 -> 80,000 -> 70,000
    assert m.cash == D(70_000)
    # mean P&L over trailing three months, signed
    assert m.burn3 == D(-10_000)
    assert m.monthly_burn == D(10_000)
    assert m.cash_flow_positive is False
    # 70,000 / 10,000
    assert m.runway == D(7)
    assert m.zero_cash == "2026-10"


def test_latest_metrics_cash_flow_positive_has_no_runway():
    fin = {
        "openingCash": 10_000,
        "months": [
            {"month": "2026-01", "saas": 50_000, "payroll": 10_000},
            {"month": "2026-02", "saas": 50_000, "payroll": 10_000},
        ],
    }

    m = latest_metrics(fin)

    assert m is not None
    assert m.burn3 == D(40_000)
    assert m.cash_flow_positive is True
    assert m.runway is None
    assert m.zero_cash is None
    assert m.monthly_burn == D(0)


def test_latest_metrics_returns_none_without_data():
    assert latest_metrics({"openingCash": 1_000, "months": []}) is None
    assert latest_metrics({"openingCash": 1_000, "months": [{"month": "2026-01"}]}) is None


def test_latest_metrics_growth_and_derived_ratios():
    fin = {
        "openingCash": 0,
        "months": [
            {"month": "2026-01", "saas": 10_000, "invoices": 100, "users": 400},
            {
                "month": "2026-02",
                "saas": 12_000,
                "ads": 3_000,
                "invoices": 150,
                "users": 500,
            },
        ],
    }

    m = latest_metrics(fin)

    assert m is not None
    assert m.revenue == D(15_000)
    # (15,000 - 10,000) / 10,000
    assert m.mom == D("0.5")
    assert m.arr_run_rate == D(180_000)
    # saas 12,000 of 15,000 revenue
    assert m.saas_share == D("0.8")
    # 15,000 / 150
    assert m.rev_per_invoice == D(100)
    # previous was 10,000 / 100 = 100, so no change
    assert m.rev_per_invoice_mom == D(0)
    # (500 - 400) / 400
    assert m.users_mom == D("0.25")


def test_latest_metrics_year_over_year_traffic():
    fin = {
        "openingCash": 0,
        "months": [
            {"month": "2025-06", "saas": 1_000, "traffic": 1_000},
            {"month": "2026-06", "saas": 2_000, "traffic": 2_500},
        ],
    }

    m = latest_metrics(fin)

    assert m is not None
    # (2,500 - 1,000) / 1,000
    assert m.traffic_yoy == D("1.5")


def test_latest_metrics_guards_division_by_zero_revenue():
    fin = {
        "openingCash": 0,
        "months": [
            {"month": "2026-01", "payroll": 5_000},  # revenue 0
            {"month": "2026-02", "saas": 1_000},
        ],
    }

    m = latest_metrics(fin)

    assert m is not None
    assert m.mom is None  # prior revenue was zero


# --------------------------------------------------------------------------
# cap table
# --------------------------------------------------------------------------


def test_cap_totals_separates_pool():
    cap = {
        "stakeholders": [
            {"name": "Founder", "type": "Common", "shares": 8_000_000},
            {"name": "Option pool", "type": "Pool", "shares": 1_000_000},
        ]
    }

    shares, pool = cap_totals(cap)

    assert shares == D(9_000_000)
    assert pool == D(1_000_000)


@pytest.mark.parametrize(
    ("safe", "expected"),
    [
        ({"principal": 1_000_000, "cap": 5_000_000}, D("0.2")),
        ({"principal": 0, "cap": 5_000_000}, None),
        ({"principal": 1_000_000, "cap": 0}, None),
        ({"principal": 1_000_000}, None),
    ],
)
def test_safe_implied_pct(safe, expected):
    assert safe_implied_pct(safe) == expected


# --------------------------------------------------------------------------
# model_round -- post-money SAFE percentage method
# --------------------------------------------------------------------------


def _founder_only_cap():
    return {
        "stakeholders": [{"name": "Founder", "type": "Common", "shares": 8_000_000}],
        "safes": [],
    }


def test_model_round_simple_priced_round():
    """8M pre / 2M new on 8M shares: new money takes exactly 20%."""
    r = model_round(
        _founder_only_cap(), pre_money=8_000_000, new_money=2_000_000, pool_target=0
    )

    assert r is not None
    assert r.post == D(10_000_000)
    assert r.new_pct == D("0.2")
    assert r.total_shares == D(10_000_000)
    assert r.price_per_share == D(1)

    by_name = {row.name: row for row in r.rows}
    assert by_name["Founder"].pct == D("0.8")
    assert by_name["New investors"].pct == D("0.2")
    assert r.total_pct == D(1)


def test_model_round_with_pool_top_up():
    """A 10% post-round pool comes out of pre-round holders."""
    r = model_round(
        _founder_only_cap(),
        pre_money=8_000_000,
        new_money=2_000_000,
        pool_target=D("0.1"),
    )

    assert r is not None
    assert r.pool_top_up_pct == D("0.1")
    # 1 - 0.2 new - 0.1 pool
    assert r.dilution_factor == D("0.7")

    by_name = {row.name: row for row in r.rows}
    assert q(by_name["Founder"].pct) == q(D("0.7"))
    assert by_name["Pool top-up (new)"].pct == D("0.1")
    assert by_name["New investors"].pct == D("0.2")
    assert q(r.total_pct) == D(1).quantize(_RATIO_PLACES)


def test_model_round_converts_post_money_safe():
    """A 1M SAFE on a 5M cap locks 20% pre-round, then dilutes with founders."""
    cap = {
        "stakeholders": [{"name": "Founder", "type": "Common", "shares": 8_000_000}],
        "safes": [{"investor": "Angel", "principal": 1_000_000, "cap": 5_000_000}],
    }

    r = model_round(cap, pre_money=8_000_000, new_money=2_000_000, pool_target=0)

    assert r is not None
    assert r.safe_pct_total == D("0.2")
    assert r.total_shares == D(12_500_000)

    by_name = {row.name: row for row in r.rows}
    assert by_name["Founder"].pct == D("0.64")
    # 0.2 locked, diluted by the 0.8 round factor
    assert by_name["Angel (SAFE)"].pct == D("0.16")
    assert by_name["New investors"].pct == D("0.2")
    assert r.total_pct == D(1)


@pytest.mark.parametrize(
    ("cap_value", "discount", "expected_pre_pct"),
    [
        # cap below the discounted post-money: the cap binds
        (5_000_000, D("0.2"), D("0.2")),
        # cap above the discounted post-money: the discount binds (0.8 * 10M = 8M)
        (9_000_000, D("0.2"), D("0.125")),
        # discount only, no cap: 0.8 * 10M = 8M
        (0, D("0.2"), D("0.125")),
    ],
)
def test_model_round_effective_cap_selection(cap_value, discount, expected_pre_pct):
    cap = {
        "stakeholders": [{"name": "Founder", "type": "Common", "shares": 8_000_000}],
        "safes": [
            {
                "investor": "Angel",
                "principal": 1_000_000,
                "cap": cap_value,
                "discount": discount,
            }
        ],
    }

    r = model_round(cap, pre_money=8_000_000, new_money=2_000_000, pool_target=0)

    assert r is not None
    assert r.safe_pct_total == expected_pre_pct


def test_model_round_existing_pool_reduces_top_up():
    """An existing pool counts toward the target, shrinking the top-up."""
    cap = {
        "stakeholders": [
            {"name": "Founder", "type": "Common", "shares": 9_000_000},
            {"name": "Option pool", "type": "Pool", "shares": 1_000_000},
        ],
        "safes": [],
    }

    r = model_round(
        cap, pre_money=8_000_000, new_money=2_000_000, pool_target=D("0.1")
    )

    assert r is not None
    # existing pool is 1M/10M = 10% of the pre-round company
    assert r.existing_pool_pct == D("0.1")
    # 0.1 target - 0.1 * 0.8 surviving = 0.02, over (1 - 0.1)
    assert r.pool_top_up_pct == (D("0.1") - D("0.1") * D("0.8")) / D("0.9")
    assert q(r.total_pct) == D(1).quantize(_RATIO_PLACES)


def test_model_round_never_returns_negative_top_up():
    """An over-provisioned pool clamps the top-up at zero, not negative."""
    cap = {
        "stakeholders": [
            {"name": "Founder", "type": "Common", "shares": 7_000_000},
            {"name": "Option pool", "type": "Pool", "shares": 3_000_000},
        ],
        "safes": [],
    }

    r = model_round(
        cap, pre_money=8_000_000, new_money=2_000_000, pool_target=D("0.05")
    )

    assert r is not None
    assert r.pool_top_up_pct == D(0)


def test_model_round_ignores_zero_principal_safes():
    cap = {
        "stakeholders": [{"name": "Founder", "type": "Common", "shares": 8_000_000}],
        "safes": [{"investor": "Lapsed", "principal": 0, "cap": 5_000_000}],
    }

    r = model_round(cap, pre_money=8_000_000, new_money=2_000_000, pool_target=0)

    assert r is not None
    assert r.safe_pct_total == D(0)
    assert not any(row.group == "safe" for row in r.rows)


@pytest.mark.parametrize(
    "cap",
    [
        {"stakeholders": [], "safes": []},
        {"stakeholders": [{"name": "F", "shares": 0}], "safes": []},
    ],
)
def test_model_round_returns_none_without_shares(cap):
    assert model_round(cap, pre_money=8_000_000, new_money=2_000_000, pool_target=0) is None


def test_model_round_returns_none_on_zero_post_money():
    assert model_round(_founder_only_cap(), pre_money=0, new_money=0, pool_target=0) is None


# --------------------------------------------------------------------------
# dilution_walk
# --------------------------------------------------------------------------


def test_dilution_walk_three_rounds():
    scenario = {
        "safeRaised": 1_000_000,
        "safeCap": 5_000_000,
        "seedMoney": 2_000_000,
        "seedPost": 10_000_000,
        "seedPool": D("0.1"),
        "aMoney": 5_000_000,
        "aPost": 25_000_000,
        "aPool": D("0.05"),
    }

    w = dilution_walk(D("0.8"), scenario)

    # 0.8 * (1 - 0.2)
    assert w.after_safe == D("0.64")
    # 0.64 * (1 - 0.2 - 0.1)
    assert w.after_seed == D("0.448")
    # 0.448 * (1 - 0.2 - 0.05)
    assert w.after_a == D("0.336")
    assert w.value_at_a == D("8400000.000")


def test_dilution_walk_with_no_rounds_is_flat():
    w = dilution_walk(D("0.9"), {})

    assert w.after_safe == D("0.9")
    assert w.after_seed == D("0.9")
    assert w.after_a == D("0.9")
    assert w.value_at_a == D(0)


# --------------------------------------------------------------------------
# waterfall -- 1x non-participating
# --------------------------------------------------------------------------


def test_waterfall_takes_preference_at_low_exit():
    w = waterfall(
        1_000_000, pref_invested=2_000_000, pref_pct=D("0.2"), founder_pct=D("0.6")
    )

    # exit is below the preference, so preferred takes the whole exit
    assert w.pref_take == D(1_000_000)
    assert w.common == D(0)
    assert w.founder == D(0)
    assert w.converts is False


def test_waterfall_is_indifferent_at_the_crossover():
    w = waterfall(
        10_000_000, pref_invested=2_000_000, pref_pct=D("0.2"), founder_pct=D("0.6")
    )

    # preference 2M equals as-converted 0.2 * 10M
    assert w.pref_take == D(2_000_000)
    assert w.converts is False
    assert w.common == D(8_000_000)
    # 8M * (0.6 / 0.8)
    assert w.founder == D(6_000_000)
    assert w.moic == D(1)


def test_waterfall_converts_at_high_exit():
    w = waterfall(
        50_000_000, pref_invested=2_000_000, pref_pct=D("0.2"), founder_pct=D("0.6")
    )

    # as-converted 10M beats the 2M preference
    assert w.pref_take == D(10_000_000)
    assert w.converts is True
    assert w.common == D(40_000_000)
    # 40M * (0.6 / 0.8)
    assert w.founder == D(30_000_000)
    assert w.moic == D(5)


def test_waterfall_honours_a_participation_multiple():
    w = waterfall(
        10_000_000,
        pref_invested=2_000_000,
        pref_pct=D("0.2"),
        founder_pct=D("0.6"),
        multiple=2,
    )

    # 2x preference of 4M beats as-converted 2M
    assert w.pref_take == D(4_000_000)
    assert w.common == D(6_000_000)
    assert w.moic == D(2)


def test_waterfall_without_investment_has_no_moic():
    w = waterfall(1_000_000, pref_invested=0, pref_pct=0, founder_pct=D("1"))

    assert w.moic is None
    assert w.founder == D(1_000_000)
