"""Tests for FinancialService against a real async database.

Uses in-memory SQLite via aiosqlite rather than mocks, so the queries, filters
and ordering are genuinely exercised. Only the five financial tables are
created; the wider schema uses PostgreSQL-specific column types that SQLite
cannot express and none of it is needed here.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.constants import (
    FinancialAuditAction,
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
from src.finance.service import FinancialService, UnapprovedDataError

D = Decimal

FINANCIAL_TABLES = [
    Base.metadata.tables[name]
    for name in (
        "financial_periods",
        "financial_evidence",
        "financial_audit_entries",
        "cap_table_stakeholders",
        "safe_instruments",
    )
]


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=FINANCIAL_TABLES)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s

    await engine.dispose()


@pytest.fixture
async def service(session):
    return FinancialService(session)


def _period(month: str, *, payroll="10000", basis=FinancialBasis.ACTUAL, status=ReviewStatus.APPROVED, **kw):
    return FinancialPeriod(
        month=month,
        basis=basis,
        review_status=status,
        payroll=D(payroll),
        **kw,
    )


# --------------------------------------------------------------------------
# Reads and metrics
# --------------------------------------------------------------------------


async def test_latest_metrics_from_stored_periods(session, service):
    session.add_all(
        [_period("2026-01"), _period("2026-02"), _period("2026-03")]
    )
    await session.flush()

    metrics = await service.latest_metrics(opening_cash=D("100000"))

    assert metrics is not None
    assert metrics.month == "2026-03"
    assert metrics.cash == D("70000")
    assert metrics.burn3 == D("-10000")
    assert metrics.runway == D(7)
    assert metrics.zero_cash == "2026-10"


async def test_no_periods_yields_no_metrics(service):
    assert await service.latest_metrics(opening_cash=D("1000")) is None


async def test_periods_are_returned_in_month_order(session, service):
    session.add_all([_period("2026-03"), _period("2026-01"), _period("2026-02")])
    await session.flush()

    periods = await service.list_periods()

    assert [p.month for p in periods] == ["2026-01", "2026-02", "2026-03"]


# --------------------------------------------------------------------------
# Actuals must not mix with forecasts
# --------------------------------------------------------------------------


async def test_forecast_periods_excluded_from_actuals(session, service):
    """A forecast month must never inflate an actual cash balance."""
    session.add_all(
        [
            _period("2026-01", payroll="10000"),
            _period("2026-02", payroll="99999", basis=FinancialBasis.FORECAST),
        ]
    )
    await session.flush()

    actual = await service.latest_metrics(opening_cash=D("100000"))

    assert actual is not None
    assert actual.month == "2026-01"
    assert actual.cash == D("90000")


async def test_forecast_basis_can_be_queried_separately(session, service):
    session.add_all(
        [
            _period("2026-01", payroll="10000"),
            _period("2026-02", payroll="20000", basis=FinancialBasis.FORECAST),
        ]
    )
    await session.flush()

    forecast = await service.latest_metrics(
        opening_cash=D("100000"), basis=FinancialBasis.FORECAST
    )

    assert forecast is not None
    assert forecast.month == "2026-02"
    assert forecast.cash == D("80000")


async def test_same_month_can_hold_both_an_actual_and_a_forecast(session, service):
    session.add_all(
        [
            _period("2026-01", payroll="10000"),
            _period("2026-01", payroll="12000", basis=FinancialBasis.FORECAST),
        ]
    )
    await session.flush()

    actuals = await service.list_periods(basis=FinancialBasis.ACTUAL)
    forecasts = await service.list_periods(basis=FinancialBasis.FORECAST)

    assert len(actuals) == 1
    assert len(forecasts) == 1


# --------------------------------------------------------------------------
# Approval gate
# --------------------------------------------------------------------------


async def test_approved_only_filters_drafts(session, service):
    session.add_all(
        [
            _period("2026-01", payroll="10000"),
            _period("2026-02", payroll="10000", status=ReviewStatus.DRAFT),
        ]
    )
    await session.flush()

    approved = await service.list_periods(approved_only=True)

    assert [p.month for p in approved] == ["2026-01"]


async def test_external_use_requires_approved_actuals(session, service):
    session.add(_period("2026-01", status=ReviewStatus.DRAFT))
    await session.flush()

    with pytest.raises(UnapprovedDataError, match="No approved actual"):
        await service.metrics_for_external_use(opening_cash=D("100000"))


async def test_external_use_rejects_approved_forecasts(session, service):
    """An approved forecast is still a forecast and must not be published."""
    session.add(_period("2026-01", basis=FinancialBasis.FORECAST))
    await session.flush()

    with pytest.raises(UnapprovedDataError):
        await service.metrics_for_external_use(opening_cash=D("100000"))


async def test_external_use_returns_approved_actuals(session, service):
    session.add(_period("2026-01", payroll="10000"))
    await session.flush()

    metrics = await service.metrics_for_external_use(opening_cash=D("100000"))

    assert metrics.cash == D("90000")


# --------------------------------------------------------------------------
# Cap table and round modelling
# --------------------------------------------------------------------------


async def test_cap_table_excludes_converted_safes(session, service):
    """A converted SAFE is already shares; counting it again double-dilutes."""
    session.add_all(
        [
            SafeInstrument(investor_name="Open", principal=D("1000000")),
            SafeInstrument(
                investor_name="Converted",
                principal=D("500000"),
                converted_on=date(2026, 6, 1),
            ),
        ]
    )
    await session.flush()

    cap = await service.cap_table()

    assert [s["investor"] for s in cap["safes"]] == ["Open"]


async def test_cap_table_excludes_inactive_stakeholders(session, service):
    session.add_all(
        [
            CapTableStakeholder(name="Current", shares=D("100")),
            CapTableStakeholder(name="Departed", shares=D("50"), is_active=False),
        ]
    )
    await session.flush()

    cap = await service.cap_table()

    assert [s["name"] for s in cap["stakeholders"]] == ["Current"]


async def test_model_round_against_stored_cap_table(session, service):
    session.add(
        CapTableStakeholder(
            name="Founder",
            stakeholder_type=StakeholderType.COMMON,
            shares=D("8000000"),
        )
    )
    await session.flush()

    result = await service.model_round(
        pre_money=D("8000000"), new_money=D("2000000"), pool_target=D("0")
    )

    assert result is not None
    assert result.post == D("10000000")
    by_name = {r.name: r for r in result.rows}
    assert by_name["Founder"].pct == D("0.8")
    assert by_name["New investors"].pct == D("0.2")


async def test_model_round_converts_stored_safe(session, service):
    session.add_all(
        [
            CapTableStakeholder(
                name="Founder",
                stakeholder_type=StakeholderType.COMMON,
                shares=D("8000000"),
            ),
            SafeInstrument(
                investor_name="Angel",
                principal=D("1000000"),
                valuation_cap=D("5000000"),
            ),
        ]
    )
    await session.flush()

    result = await service.model_round(
        pre_money=D("8000000"), new_money=D("2000000"), pool_target=D("0")
    )

    assert result is not None
    assert result.safe_pct_total == D("0.2")
    by_name = {r.name: r for r in result.rows}
    assert by_name["Angel (SAFE)"].pct == D("0.16")
    assert by_name["Founder"].pct == D("0.64")


async def test_model_round_without_shares_returns_none(service):
    assert (
        await service.model_round(
            pre_money=D("8000000"), new_money=D("2000000"), pool_target=D("0")
        )
        is None
    )


async def test_unallocated_pool_shares(session, service):
    session.add_all(
        [
            CapTableStakeholder(name="Founder", shares=D("8000000")),
            CapTableStakeholder(
                name="Pool",
                stakeholder_type=StakeholderType.POOL,
                shares=D("1000000"),
            ),
        ]
    )
    await session.flush()

    assert await service.unallocated_pool_shares() == D("1000000")


# --------------------------------------------------------------------------
# Audit trail
# --------------------------------------------------------------------------


async def test_approval_writes_an_audit_entry(session, service):
    period = _period("2026-01", status=ReviewStatus.DRAFT)
    session.add(period)
    await session.flush()

    await service.approve_period(period, actor="cfo@aerora.test", reason="Month closed")

    assert period.review_status == ReviewStatus.APPROVED
    assert period.approved_by == "cfo@aerora.test"
    assert period.approved_at is not None

    history = await service.audit_history(
        entity_type="financial_period", entity_id=period.id
    )
    assert len(history) == 1
    assert history[0].action == FinancialAuditAction.APPROVED
    assert history[0].actor == "cfo@aerora.test"
    assert history[0].changes["review_status"]["to"] == "approved"


async def test_double_approval_is_rejected(session, service):
    period = _period("2026-01", status=ReviewStatus.DRAFT)
    session.add(period)
    await session.flush()
    await service.approve_period(period, actor="cfo@aerora.test")

    with pytest.raises(ValueError, match="already approved"):
        await service.approve_period(period, actor="cfo@aerora.test")


async def test_rejection_requires_a_reason(session, service):
    period = _period("2026-01", status=ReviewStatus.UNDER_REVIEW)
    session.add(period)
    await session.flush()

    with pytest.raises(ValueError, match="reason is required"):
        await service.reject_period(period, actor="cfo@aerora.test", reason="  ")


async def test_rejection_clears_approval_and_audits(session, service):
    period = _period("2026-01")
    session.add(period)
    await session.flush()

    await service.reject_period(
        period, actor="cfo@aerora.test", reason="Payroll figure unverified"
    )

    assert period.review_status == ReviewStatus.REJECTED
    assert period.approved_by is None
    assert period.approved_at is None

    history = await service.audit_history(
        entity_type="financial_period", entity_id=period.id
    )
    assert history[-1].reason == "Payroll figure unverified"


async def test_audit_preserves_decimal_precision(session, service):
    entry = await service.record_audit(
        entity_type="financial_period",
        entity_id=1,
        action=FinancialAuditAction.UPDATED,
        actor="tester",
        changes={"payroll": {"from": D("10000.01"), "to": D("10000.02")}},
    )

    # Stored as strings so no rounding can occur in the trail.
    assert entry.changes["payroll"]["from"] == "10000.01"
    assert entry.changes["payroll"]["to"] == "10000.02"


async def test_audit_history_is_chronological(session, service):
    period = _period("2026-01", status=ReviewStatus.DRAFT)
    session.add(period)
    await session.flush()

    await service.record_audit(
        entity_type="financial_period",
        entity_id=period.id,
        action=FinancialAuditAction.CREATED,
        actor="importer",
    )
    await service.approve_period(period, actor="cfo@aerora.test")

    history = await service.audit_history(
        entity_type="financial_period", entity_id=period.id
    )

    assert [h.action for h in history] == [
        FinancialAuditAction.CREATED,
        FinancialAuditAction.APPROVED,
    ]


async def test_audit_history_is_scoped_to_one_entity(session, service):
    await service.record_audit(
        entity_type="financial_period",
        entity_id=1,
        action=FinancialAuditAction.CREATED,
        actor="a",
    )
    await service.record_audit(
        entity_type="financial_period",
        entity_id=2,
        action=FinancialAuditAction.CREATED,
        actor="b",
    )

    history = await service.audit_history(entity_type="financial_period", entity_id=1)

    assert len(history) == 1
    assert history[0].actor == "a"
