"""Tests for the CSV importer.

Concentrated on the rules that protect the books: nothing is auto-approved,
blank is not zero, decimals never pass through float, and a bad row aborts the
whole file rather than leaving it half-applied.
"""

from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.constants import (
    FinancialBasis,
    ReviewStatus,
    StakeholderType,
)
from src.database.connection import Base
from src.database.models import CapTableStakeholder, FinancialAuditEntry, FinancialPeriod
from src.imports import FinancialImporter, FinancialImportError

D = Decimal

TABLES = [
    Base.metadata.tables[n]
    for n in (
        "financial_periods",
        "financial_evidence",
        "financial_audit_entries",
        "cap_table_stakeholders",
        "safe_instruments",
    )
]

PERIOD_CSV = """month,saas,ads,payroll,infra,other,headcount,invoices
2027-01,"1,000,000.50",50000,3000000.25,120000,80000,12,40
2027-02,1200000,60000,3100000,125000,,13,45
"""


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=TABLES)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


@pytest.fixture
async def importer(session):
    return FinancialImporter(session)


# --------------------------------------------------------------------------
# Periods
# --------------------------------------------------------------------------


async def test_import_creates_draft_periods(session, importer):
    """An import is data entry, not review."""
    report = await importer.import_periods(PERIOD_CSV, actor="finance@aerora.test")

    assert report.ok
    assert report.created == 2

    periods = (await session.execute(select(FinancialPeriod))).scalars().all()
    assert all(p.review_status == ReviewStatus.DRAFT for p in periods)
    assert all(p.is_approved is False for p in periods)


async def test_decimal_precision_is_preserved_from_text(session, importer):
    """Parsing via float would corrupt cents before they reach the database."""
    await importer.import_periods(PERIOD_CSV, actor="a")

    period = (
        await session.execute(select(FinancialPeriod).where(FinancialPeriod.month == "2027-01"))
    ).scalar_one()

    assert period.saas == D("1000000.50")
    assert period.payroll == D("3000000.25")


async def test_blank_cell_is_unset_not_zero(session, importer):
    """A zero that was never entered reads as a real result."""
    await importer.import_periods(PERIOD_CSV, actor="a")

    february = (
        await session.execute(select(FinancialPeriod).where(FinancialPeriod.month == "2027-02"))
    ).scalar_one()

    assert february.other is None
    assert february.fde is None


async def test_import_is_audited(session, importer):
    await importer.import_periods(PERIOD_CSV, actor="finance@aerora.test")

    entries = (await session.execute(select(FinancialAuditEntry))).scalars().all()

    assert len(entries) == 2
    assert all(e.reason == "CSV import" for e in entries)
    assert all(e.actor == "finance@aerora.test" for e in entries)


async def test_dry_run_writes_nothing(session, importer):
    report = await importer.import_periods(PERIOD_CSV, actor="a", dry_run=True)

    assert report.created == 2
    assert report.dry_run is True
    assert (await session.execute(select(FinancialPeriod))).first() is None


async def test_a_bad_row_aborts_the_whole_file(session, importer):
    """A bad row at line 200 must not leave 199 rows behind."""
    csv_text = "month,saas,payroll\n" "2027-01,1000,2000\n" "2027-02,not-a-number,2000\n"

    report = await importer.import_periods(csv_text, actor="a")

    assert report.ok is False
    assert report.created == 0
    assert (await session.execute(select(FinancialPeriod))).first() is None
    assert "not a valid decimal" in report.errors[0].message


@pytest.mark.parametrize(
    ("month", "reason"),
    [("2027-13", "not YYYY-MM"), ("27-01", "not YYYY-MM"), ("", "is required")],
)
async def test_invalid_months_are_rejected(importer, month, reason):
    report = await importer.import_periods(f"month,saas\n{month},1000\n", actor="a")

    assert report.ok is False
    assert reason in report.errors[0].message


async def test_duplicate_month_in_one_file_is_rejected(importer):
    report = await importer.import_periods("month,saas\n2027-01,1000\n2027-01,2000\n", actor="a")

    assert report.ok is False
    assert "more than once" in report.errors[0].message


async def test_existing_month_is_skipped_not_overwritten(session, importer):
    """Amending an approved figure is a reviewed change, not an import."""
    session.add(
        FinancialPeriod(
            month="2027-01",
            basis=FinancialBasis.ACTUAL,
            saas=D("999"),
            review_status=ReviewStatus.APPROVED,
        )
    )
    await session.flush()

    report = await importer.import_periods("month,saas\n2027-01,1000\n2027-02,2000\n", actor="a")

    assert report.skipped == 1
    assert report.created == 1

    existing = (
        await session.execute(select(FinancialPeriod).where(FinancialPeriod.month == "2027-01"))
    ).scalar_one()
    assert existing.saas == D("999")
    assert existing.review_status == ReviewStatus.APPROVED


async def test_forecast_basis_is_recorded(session, importer):
    await importer.import_periods(
        "month,saas\n2027-01,5000\n", actor="a", basis=FinancialBasis.FORECAST
    )

    period = (await session.execute(select(FinancialPeriod))).scalar_one()
    assert period.basis == FinancialBasis.FORECAST


async def test_unknown_columns_are_ignored(session, importer):
    """Real exports carry extra fields; rejecting them would be unhelpful."""
    report = await importer.import_periods(
        "month,saas,department,cost_centre\n2027-01,1000,R&D,CC-1\n", actor="a"
    )

    assert report.ok
    assert report.created == 1


async def test_negative_headcount_is_rejected(importer):
    report = await importer.import_periods("month,saas,headcount\n2027-01,1000,-5\n", actor="a")

    assert report.ok is False
    assert "negative" in report.errors[0].message


async def test_missing_month_column_is_fatal(importer):
    with pytest.raises(FinancialImportError, match="must have a 'month' column"):
        await importer.import_periods("saas,payroll\n1000,2000\n", actor="a")


async def test_empty_file_is_fatal(importer):
    with pytest.raises(FinancialImportError, match="no header row"):
        await importer.import_periods("", actor="a")


async def test_report_renders_errors_with_line_numbers(importer):
    report = await importer.import_periods("month,saas\n2027-01,1000\n2027-99,2000\n", actor="a")

    rendered = report.render()
    assert "line 3" in rendered
    assert "month" in rendered


# --------------------------------------------------------------------------
# Cap table
# --------------------------------------------------------------------------


CAP_CSV = """name,type,shares,share_class
Founders,common,8000000,Common
Option pool,pool,"1,000,000",
Angel One,preferred,500000,Series Seed
"""


async def test_cap_table_import(session, importer):
    report = await importer.import_cap_table(CAP_CSV, actor="a")

    assert report.ok
    assert report.created == 3

    holders = (await session.execute(select(CapTableStakeholder))).scalars().all()
    by_name = {h.name: h for h in holders}

    assert by_name["Founders"].shares == D("8000000")
    assert by_name["Option pool"].stakeholder_type == StakeholderType.POOL
    assert by_name["Option pool"].shares == D("1000000")
    assert by_name["Angel One"].share_class == "Series Seed"


async def test_cap_table_rows_are_draft(session, importer):
    await importer.import_cap_table(CAP_CSV, actor="a")

    holders = (await session.execute(select(CapTableStakeholder))).scalars().all()
    assert all(h.review_status == ReviewStatus.DRAFT for h in holders)


async def test_cap_table_defaults_to_common(session, importer):
    await importer.import_cap_table("name,shares\nFounder,100\n", actor="a")

    holder = (await session.execute(select(CapTableStakeholder))).scalar_one()
    assert holder.stakeholder_type == StakeholderType.COMMON


async def test_cap_table_rejects_unknown_type(importer):
    report = await importer.import_cap_table("name,type,shares\nX,wizard,100\n", actor="a")

    assert report.ok is False
    assert "not one of" in report.errors[0].message


async def test_cap_table_requires_shares(importer):
    report = await importer.import_cap_table("name,shares\nX,\n", actor="a")

    assert report.ok is False
    assert "is required" in report.errors[0].message


async def test_cap_table_rejects_negative_shares(importer):
    report = await importer.import_cap_table("name,shares\nX,-100\n", actor="a")

    assert report.ok is False
    assert "negative" in report.errors[0].message


async def test_cap_table_skips_existing_holders(session, importer):
    session.add(CapTableStakeholder(name="Founders", shares=D("1")))
    await session.flush()

    report = await importer.import_cap_table(CAP_CSV, actor="a")

    assert report.skipped == 1
    assert report.created == 2


async def test_imported_cap_table_feeds_the_round_model(session, importer):
    """The point of importing: real data reaching the calculation engine."""
    from src.finance.service import FinancialService

    await importer.import_cap_table("name,type,shares\nFounders,common,8000000\n", actor="a")

    model = await FinancialService(session).model_round(
        pre_money=D("8000000"), new_money=D("2000000"), pool_target=D("0")
    )

    assert model is not None
    by_name = {r.name: r for r in model.rows}
    assert by_name["Founders"].pct == D("0.8")
