"""Tests for the skill-to-finance join.

The controls under test are behavioural: an agent must receive figures it did
not compute, know their provenance, and be told plainly when they are
provisional or when none exist.
"""

from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.ai_engine.skills import SkillNotFoundError, build_skill_context
from src.config.constants import FinancialBasis, ReviewStatus
from src.database.connection import Base
from src.database.models import FinancialPeriod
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
async def service():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=FINANCIAL_TABLES)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield FinancialService(session)

    await engine.dispose()


async def _seed(service, periods):
    service.session.add_all(periods)
    await service.session.flush()


def _period(
    month, *, payroll="10000", saas=None, basis=FinancialBasis.ACTUAL, status=ReviewStatus.APPROVED
):
    return FinancialPeriod(
        month=month,
        basis=basis,
        review_status=status,
        payroll=D(payroll),
        saas=D(saas) if saas else None,
    )


# --------------------------------------------------------------------------
# Without a financial service
# --------------------------------------------------------------------------


async def test_context_without_service_carries_instructions_only():
    """Skills needing no company data should not require a database."""
    context = await build_skill_context("deck")

    assert context.skill.name == "deck"
    assert context.facts is None
    assert context.executable is True
    assert len(context.render()) > 200


async def test_unknown_skill_raises():
    with pytest.raises(SkillNotFoundError):
        await build_skill_context("no-such-skill")


async def test_restricted_skill_is_not_executable():
    context = await build_skill_context("payroll-processing")

    assert context.executable is False
    assert context.warnings
    assert "reference" in context.render().lower()


async def test_service_without_opening_cash_is_rejected(service):
    """Every cash figure depends on opening cash, so it cannot be guessed."""
    with pytest.raises(ValueError, match="opening_cash is required"):
        await build_skill_context("cash-monitoring", service=service)


# --------------------------------------------------------------------------
# Figures and provenance
# --------------------------------------------------------------------------


async def test_context_attaches_computed_figures(service):
    await _seed(service, [_period("2026-01"), _period("2026-02"), _period("2026-03")])

    context = await build_skill_context(
        "cash-monitoring", service=service, opening_cash=D("100000")
    )

    assert context.facts is not None
    assert context.facts.as_of_month == "2026-03"
    assert context.facts.figures["cash"] == "70000.00"
    assert context.facts.figures["monthly_burn"] == "10000.00"
    assert context.facts.figures["runway_months"] == "7"
    assert context.facts.figures["zero_cash_month"] == "2026-10"


async def test_rendered_context_forbids_recalculation(service):
    await _seed(service, [_period("2026-01")])

    context = await build_skill_context(
        "cash-monitoring", service=service, opening_cash=D("100000")
    )
    rendered = context.render()

    assert "AUTHORITATIVE FIGURES" in rendered
    assert "Do not recalculate" in rendered
    assert "FINANCIAL FACTS" in rendered
    # The skill's own instructions still follow the figures.
    assert "Cash Monitoring" in rendered


async def test_absent_figures_are_omitted_not_zeroed(service):
    """An agent must not read 'unknown' as 'nil'."""
    await _seed(service, [_period("2026-01", payroll="10000")])

    context = await build_skill_context(
        "cash-monitoring", service=service, opening_cash=D("100000")
    )

    # No invoices recorded, so no revenue-per-invoice figure should appear.
    assert "rev_per_invoice" not in context.facts.figures
    assert context.facts.figures.get("rev_per_invoice", None) != "0"


async def test_cash_flow_positive_states_runway_is_not_applicable(service):
    await _seed(service, [_period("2026-01", payroll="1000", saas="50000")])

    context = await build_skill_context(
        "cash-monitoring", service=service, opening_cash=D("100000")
    )

    assert context.facts.figures["runway_months"] == "not applicable (cash-flow positive)"


# --------------------------------------------------------------------------
# Provisional and projected data must be labelled
# --------------------------------------------------------------------------


async def test_unapproved_figures_carry_a_warning(service):
    await _seed(service, [_period("2026-01", status=ReviewStatus.DRAFT)])

    context = await build_skill_context(
        "cash-monitoring", service=service, opening_cash=D("100000")
    )

    assert context.facts is not None
    assert context.facts.is_publishable is False
    assert any("NOT completed financial review" in w for w in context.warnings)
    assert "investor update" in context.render()


async def test_forecast_basis_is_labelled_as_a_projection(service):
    await _seed(service, [_period("2026-01", basis=FinancialBasis.FORECAST)])

    context = await build_skill_context(
        "cash-forecasting",
        service=service,
        opening_cash=D("100000"),
        basis=FinancialBasis.FORECAST,
    )

    assert context.facts.basis == FinancialBasis.FORECAST
    assert context.facts.is_publishable is False
    assert any("projection" in w for w in context.warnings)


async def test_missing_data_warns_against_stating_figures(service):
    context = await build_skill_context(
        "cash-monitoring", service=service, opening_cash=D("100000")
    )

    assert context.facts is None
    assert any("Do not state any financial figure" in w for w in context.warnings)


# --------------------------------------------------------------------------
# External use
# --------------------------------------------------------------------------


async def test_external_use_requires_approved_actuals(service):
    await _seed(service, [_period("2026-01", status=ReviewStatus.DRAFT)])

    with pytest.raises(UnapprovedDataError):
        await build_skill_context(
            "investor-relations",
            service=service,
            opening_cash=D("100000"),
            for_external_use=True,
        )


async def test_external_use_marks_figures_publishable(service):
    await _seed(service, [_period("2026-01", payroll="10000")])

    context = await build_skill_context(
        "investor-relations",
        service=service,
        opening_cash=D("100000"),
        for_external_use=True,
    )

    assert context.facts is not None
    assert context.facts.is_publishable is True
    assert context.facts.approved_only is True
    assert not any("NOT completed" in w for w in context.warnings)


async def test_external_use_ignores_a_forecast_basis_argument(service):
    """for_external_use must win over a conflicting basis request."""
    await _seed(
        service,
        [
            _period("2026-01", payroll="10000"),
            _period("2026-02", payroll="99999", basis=FinancialBasis.FORECAST),
        ],
    )

    context = await build_skill_context(
        "investor-relations",
        service=service,
        opening_cash=D("100000"),
        basis=FinancialBasis.FORECAST,
        for_external_use=True,
    )

    assert context.facts.basis == FinancialBasis.ACTUAL
    assert context.facts.as_of_month == "2026-01"
