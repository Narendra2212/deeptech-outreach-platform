"""Tests for investor updates, monthly close and data-room readiness.

The prospect-safe variant and the "real data only" rule get the most attention:
both exist to prevent a specific embarrassment in front of investors.
"""

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from src.finance.metrics import derive, latest_metrics
from src.finance.reporting import (
    DATA_ROOM_TIER_1,
    DATA_ROOM_TIER_2,
    Audience,
    ChecklistState,
    audit_data_room,
    close_month,
    compose_investor_update,
)

D = Decimal


def _metrics(**overrides):
    months = overrides.pop(
        "months",
        [
            {"month": "2026-01", "saas": 10_000, "payroll": 30_000},
            {"month": "2026-02", "saas": 15_000, "payroll": 30_000},
            {"month": "2026-03", "saas": 20_000, "payroll": 30_000},
        ],
    )
    return latest_metrics({"openingCash": D("500000"), "months": months})


# --------------------------------------------------------------------------
# Investor update composition
# --------------------------------------------------------------------------


def test_update_follows_the_upstream_skeleton():
    update = compose_investor_update(_metrics(), company_name="Aerora Dynamics")
    body = update.body_markdown

    assert "**TL;DR**" in body
    assert "## Metrics" in body
    assert "## Highlights" in body
    assert "## Lowlights" in body
    assert "## Asks" in body


def test_subject_carries_the_headline_metric():
    update = compose_investor_update(_metrics(), company_name="Aerora Dynamics")

    assert update.subject.startswith("Aerora Dynamics · 2026-03 Update")
    assert "MoM" in update.subject


def test_prospects_do_not_see_cash_or_runway():
    """Runway tells a prospect exactly when to time their offer."""
    update = compose_investor_update(
        _metrics(), company_name="Aerora", audience=Audience.PROSPECT
    )

    assert "Cash / runway" not in update.body_markdown
    assert "cash_runway" in update.withheld_metrics
    assert "zero_cash" in update.withheld_metrics
    assert "withheld from this version" in update.body_markdown


def test_prospects_still_see_burn():
    """Burn stays; the balance sheet is what is withheld."""
    update = compose_investor_update(
        _metrics(), company_name="Aerora", audience=Audience.PROSPECT
    )

    assert "Net burn" in update.body_markdown
    assert "burn" in update.included_metrics


@pytest.mark.parametrize("audience", [Audience.INVESTOR, Audience.BOARD])
def test_investors_and_board_see_the_balance_sheet(audience):
    update = compose_investor_update(
        _metrics(), company_name="Aerora", audience=audience
    )

    assert "Cash / runway" in update.body_markdown
    assert update.withheld_metrics == ()


def test_optional_rows_appear_only_with_real_data():
    """No placeholder dashes: a dash invites the question you least want."""
    without = compose_investor_update(_metrics(), company_name="Aerora")
    assert "Registered users" not in without.body_markdown
    assert "Monthly traffic" not in without.body_markdown

    with_data = compose_investor_update(
        _metrics(
            months=[
                {"month": "2026-01", "saas": 10_000, "payroll": 1_000, "users": 400},
                {"month": "2026-02", "saas": 15_000, "payroll": 1_000, "users": 500},
            ]
        ),
        company_name="Aerora",
    )
    assert "Registered users" in with_data.body_markdown
    assert "+25.0% MoM" in with_data.body_markdown


def test_unapproved_figures_mark_the_update_as_draft():
    update = compose_investor_update(
        _metrics(), company_name="Aerora", figures_approved=False
    )

    assert update.is_sendable is False
    assert "DRAFT — figures not yet reviewed" in update.body_markdown


def test_approved_figures_make_it_sendable():
    update = compose_investor_update(
        _metrics(), company_name="Aerora", figures_approved=True
    )

    assert update.is_sendable is True
    assert "DRAFT" not in update.body_markdown


def test_empty_lowlights_are_stated_not_dropped():
    """An update with no lowlights is a claim and should look like one."""
    update = compose_investor_update(_metrics(), company_name="Aerora")

    assert "No lowlights recorded" in update.body_markdown


def test_founder_narrative_is_used_verbatim():
    update = compose_investor_update(
        _metrics(),
        company_name="Aerora",
        highlights=["Signed first defence customer"],
        lowlights=["Hiring slower than planned"],
        asks=["Intros to aerospace primes"],
        tldr="Strong month on revenue, behind on hiring.",
    )
    body = update.body_markdown

    assert "Signed first defence customer" in body
    assert "Hiring slower than planned" in body
    assert "Intros to aerospace primes" in body
    assert "Strong month on revenue" in body


def test_cash_flow_positive_is_phrased_not_numeric():
    update = compose_investor_update(
        _metrics(
            months=[{"month": "2026-01", "saas": 50_000, "payroll": 1_000}]
        ),
        company_name="Aerora",
    )

    assert "cash-flow positive" in update.body_markdown


# --------------------------------------------------------------------------
# Monthly close
# --------------------------------------------------------------------------


def _series(months):
    return derive({"openingCash": D(0), "months": months})


def test_close_flags_material_variance():
    series = _series(
        [
            {"month": "2026-01", "saas": 10_000, "payroll": 10_000},
            {"month": "2026-02", "saas": 20_000, "payroll": 10_000},
        ]
    )

    result = close_month(series, month="2026-02")

    assert result.needs_explanation is True
    flags = {f.field: f for f in result.flags}
    assert "saas" in flags
    assert flags["saas"].direction == "up"
    assert flags["saas"].change_ratio == D(1)


def test_close_ignores_movement_below_the_threshold():
    series = _series(
        [
            {"month": "2026-01", "saas": 10_000, "payroll": 10_000},
            {"month": "2026-02", "saas": 10_500, "payroll": 10_000},
        ]
    )

    result = close_month(series, month="2026-02")

    assert result.flags == ()
    assert result.needs_explanation is False


def test_close_reports_unset_fields_without_inventing_them():
    """A zero that was never entered reads as a real result."""
    series = _series([{"month": "2026-01", "payroll": 10_000}])

    result = close_month(series, month="2026-01")

    assert result.is_complete is False
    assert "saas" in result.missing_fields
    assert "unset, not inferred" in result.render()


def test_close_of_an_unknown_month_reports_everything_missing():
    result = close_month(_series([]), month="2026-05")

    assert result.is_complete is False
    assert len(result.missing_fields) == 7


def test_first_month_has_no_variance_to_compare():
    series = _series([{"month": "2026-01", "saas": 10_000, "payroll": 5_000}])

    result = close_month(series, month="2026-01")

    assert result.flags == ()


def test_variance_threshold_is_configurable():
    series = _series(
        [
            {"month": "2026-01", "saas": 10_000},
            {"month": "2026-02", "saas": 10_500},
        ]
    )

    strict = close_month(series, month="2026-02", threshold=D("0.01"))

    assert any(f.field == "saas" for f in strict.flags)


# --------------------------------------------------------------------------
# Data room
# --------------------------------------------------------------------------


def test_empty_data_room_reports_every_item_missing():
    audit = audit_data_room({})

    assert len(audit.items) == len(DATA_ROOM_TIER_1) + len(DATA_ROOM_TIER_2)
    assert len(audit.missing) == len(audit.items)
    assert audit.tier_1_complete is False


def test_hard_blockers_are_surfaced_first():
    """These are the items that stall wires."""
    audit = audit_data_room({})
    punch = audit.punch_list()

    assert audit.is_wire_ready is False
    assert "Hard blockers" in punch
    assert "IP assignments" in punch
    blocker_names = {b.name for b in audit.blockers}
    assert "Current cap table export" in blocker_names


def test_undated_document_is_stale_not_present():
    """Diligence cannot tell a current statement from a two-year-old one."""
    audit = audit_data_room(
        {"Bank statement supporting stated cash": "s3://docs/bank.pdf"}
    )

    item = next(
        i for i in audit.items if i.name == "Bank statement supporting stated cash"
    )
    assert item.state == ChecklistState.STALE
    assert item.note == "undated"


def test_old_document_is_stale():
    old = date.today() - timedelta(days=200)
    audit = audit_data_room(
        {"Current cap table export": {"uri": "s3://cap.csv", "dated": old}}
    )

    item = next(i for i in audit.items if i.name == "Current cap table export")
    assert item.state == ChecklistState.STALE


def test_recent_dated_document_is_present():
    recent = date.today() - timedelta(days=10)
    audit = audit_data_room(
        {"Current cap table export": {"uri": "s3://cap.csv", "dated": recent}}
    )

    item = next(i for i in audit.items if i.name == "Current cap table export")
    assert item.state == ChecklistState.PRESENT
    assert item.document_uri == "s3://cap.csv"


def test_cap_table_mismatch_is_reported_as_an_inconsistency():
    """Inconsistent numbers across documents are the #1 diligence red flag."""
    audit = audit_data_room(
        {},
        cap_table_shares=D("10000000"),
        data_room_cap_table_shares=D("9500000"),
    )

    assert audit.inconsistencies
    assert "9500000" in audit.inconsistencies[0]
    assert "Inconsistencies" in audit.punch_list()


def test_revenue_mismatch_is_reported():
    audit = audit_data_room(
        {}, metrics_revenue=D("20000"), data_room_revenue=D("25000")
    )

    assert any("one-pager" in i for i in audit.inconsistencies)


def test_matching_figures_produce_no_inconsistency():
    audit = audit_data_room(
        {},
        cap_table_shares=D("10000000"),
        data_room_cap_table_shares=D("10000000"),
        metrics_revenue=D("20000"),
        data_room_revenue=D("20000"),
    )

    assert audit.inconsistencies == ()


def test_complete_tier_1_is_recognised():
    recent = date.today() - timedelta(days=5)
    present = {name: {"uri": f"s3://{i}", "dated": recent} for i, name in enumerate(DATA_ROOM_TIER_1)}

    audit = audit_data_room(present)

    assert audit.tier_1_complete is True
    assert audit.is_wire_ready is True
    assert "Tier 1 complete" in audit.punch_list()


def test_punch_list_never_invents_placeholders():
    """Real gaps stay visibly open."""
    punch = audit_data_room({}).punch_list()

    assert "placeholder" not in punch.lower()
    assert "TODO" not in punch


# --------------------------------------------------------------------------
# Skill pack import
# --------------------------------------------------------------------------


def test_ir_prompt_playbooks_imported_as_skills():
    root = Path("src/ai_engine/skills/investor_relations")
    names = {p.parent.name for p in root.rglob("SKILL.md")}

    assert {"draft-update", "monthly-close", "data-room-audit", "board-meeting"} <= names
    assert len(names) == 11
