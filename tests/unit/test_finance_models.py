"""Schema invariants for the financial tables.

These assert the properties that make stored figures trustworthy, so a future
change that weakens them fails the build rather than silently shipping.
"""

from decimal import Decimal

import pytest
from sqlalchemy import Float, Numeric

from src.config.constants import (
    FinancialBasis,
    ReviewStatus,
    StakeholderType,
)
from src.database.connection import Base
from src.database.models import (
    CapTableStakeholder,
    FinancialPeriod,
    SafeInstrument,
)

FINANCIAL_TABLES = (
    "financial_periods",
    "financial_evidence",
    "financial_audit_entries",
    "cap_table_stakeholders",
    "safe_instruments",
)

MONEY_COLUMNS = {
    "financial_periods": (
        "saas",
        "ads",
        "fde",
        "other_rev",
        "payroll",
        "infra",
        "other",
        "inflow",
    ),
    "financial_evidence": ("asserted_value",),
    "cap_table_stakeholders": ("shares",),
    "safe_instruments": ("principal", "valuation_cap", "discount"),
}


def test_all_financial_tables_registered():
    for name in FINANCIAL_TABLES:
        assert name in Base.metadata.tables


@pytest.mark.parametrize("table_name", sorted(MONEY_COLUMNS))
def test_monetary_columns_are_numeric_never_float(table_name):
    """Binary floats cannot represent decimal currency exactly.

    These figures reach investors, so the column type is the control, not a
    convention in the application layer.
    """
    table = Base.metadata.tables[table_name]
    for column_name in MONEY_COLUMNS[table_name]:
        column = table.columns[column_name]
        assert isinstance(column.type, Numeric), f"{table_name}.{column_name}"
        assert not isinstance(column.type, Float), f"{table_name}.{column_name} is Float"


def test_money_precision_keeps_cents():
    table = Base.metadata.tables["financial_periods"]
    payroll = table.columns["payroll"].type
    assert payroll.precision == 20
    assert payroll.scale == 2


def test_period_is_unique_per_month_and_basis():
    """An actual and a forecast for the same month must be able to coexist."""
    table = Base.metadata.tables["financial_periods"]
    uniques = [
        tuple(sorted(c.name for c in con.columns))
        for con in table.constraints
        if con.__class__.__name__ == "UniqueConstraint"
    ]
    assert ("basis", "month") in uniques


def test_audit_table_has_no_update_path():
    """The audit trail is append-only, so it carries no updated_at column."""
    table = Base.metadata.tables["financial_audit_entries"]
    assert "created_at" in table.columns
    assert "updated_at" not in table.columns


def test_revenue_and_cost_components_are_nullable():
    """NULL means 'no data', which the engine treats differently from zero."""
    table = Base.metadata.tables["financial_periods"]
    for name in ("saas", "ads", "fde", "other_rev", "payroll", "infra", "other"):
        assert table.columns[name].nullable is True


def test_evidence_cascades_with_its_period():
    table = Base.metadata.tables["financial_evidence"]
    fk = next(iter(table.columns["period_id"].foreign_keys))
    assert fk.ondelete == "CASCADE"


def test_safe_survives_investor_deletion():
    """A SAFE is a financial record and must not vanish with a CRM row."""
    table = Base.metadata.tables["safe_instruments"]
    fk = next(iter(table.columns["investor_id"].foreign_keys))
    assert fk.ondelete == "SET NULL"


# --------------------------------------------------------------------------
# Mapping into the calculation engine
# --------------------------------------------------------------------------


def test_period_maps_to_engine_row():
    """Keys must match the ported engine's upstream camelCase names."""
    period = FinancialPeriod(
        month="2026-01",
        saas=Decimal("10000.00"),
        payroll=Decimal("30000.00"),
        inflow=Decimal("50000.00"),
        headcount=4,
    )
    row = period.to_month_row()

    assert row["month"] == "2026-01"
    assert row["saas"] == Decimal("10000.00")
    assert row["otherRev"] is None
    assert row["payroll"] == Decimal("30000.00")
    assert row["inflow"] == Decimal("50000.00")
    assert row["headcount"] == 4


def test_period_row_feeds_the_engine_unchanged():
    """The DB row shape must need no adapter before the engine consumes it."""
    from src.finance.metrics import derive

    periods = [
        FinancialPeriod(month="2026-01", saas=Decimal("10000"), payroll=Decimal("30000")),
        FinancialPeriod(month="2026-02", saas=Decimal("15000"), payroll=Decimal("30000")),
    ]
    rows = derive(
        {"openingCash": Decimal("100000"), "months": [p.to_month_row() for p in periods]}
    )

    assert rows[0].pnl == Decimal("-20000")
    assert rows[0].cash == Decimal("80000")
    assert rows[1].cash == Decimal("65000")


def test_pool_stakeholder_maps_to_pool_type():
    """The engine matches the literal 'Pool' when separating the option pool."""
    pool = CapTableStakeholder(
        name="Option pool",
        stakeholder_type=StakeholderType.POOL,
        shares=Decimal("1000000"),
    )
    assert pool.to_cap_entry()["type"] == "Pool"


def test_non_pool_stakeholder_maps_to_common():
    founder = CapTableStakeholder(
        name="Founder",
        stakeholder_type=StakeholderType.COMMON,
        shares=Decimal("8000000"),
    )
    assert founder.to_cap_entry()["type"] == "Common"


def test_safe_maps_to_engine_entry():
    safe = SafeInstrument(
        investor_name="Angel",
        principal=Decimal("1000000"),
        valuation_cap=Decimal("5000000"),
        discount=Decimal("0.20"),
    )
    entry = safe.to_safe_entry()

    assert entry == {
        "investor": "Angel",
        "principal": Decimal("1000000"),
        "cap": Decimal("5000000"),
        "discount": Decimal("0.20"),
    }


def test_safe_is_outstanding_until_converted():
    import datetime

    safe = SafeInstrument(investor_name="Angel", principal=Decimal("1000000"))
    assert safe.is_outstanding is True

    safe.converted_on = datetime.date(2026, 6, 1)
    assert safe.is_outstanding is False


def test_period_approval_flag_reflects_review_status():
    period = FinancialPeriod(month="2026-01", review_status=ReviewStatus.DRAFT)
    assert period.is_approved is False

    period.review_status = ReviewStatus.APPROVED
    assert period.is_approved is True


def test_basis_defaults_to_actual_in_schema():
    column = Base.metadata.tables["financial_periods"].columns["basis"]
    assert column.default.arg == FinancialBasis.ACTUAL
