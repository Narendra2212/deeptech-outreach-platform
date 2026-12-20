"""Tests for the CFO agent.

The agent is a harness around a language model, so these tests use a stub model
that records the prompt it was handed. That is the point: the behaviour worth
testing is what the platform does around the model, not what a model says.
"""

from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.ai_engine.agents import AgentRefusalError, CFOAgent, SkillAgent
from src.config.constants import FinancialBasis, ReviewStatus
from src.database.connection import Base
from src.database.models import AgentRun, FinancialPeriod
from src.finance.service import FinancialService, UnapprovedDataError

D = Decimal

TABLES = [
    Base.metadata.tables[name]
    for name in (
        "financial_periods",
        "financial_evidence",
        "financial_audit_entries",
        "cap_table_stakeholders",
        "safe_instruments",
        "agent_runs",
    )
]


class StubModel:
    """Records the prompt and returns a fixed completion."""

    def __init__(self, reply: str = "Draft analysis."):
        self.reply = reply
        self.prompt: str | None = None
        self.system: str | None = None
        self.calls = 0

    async def complete(self, prompt: str, *, system: str | None = None) -> str:
        self.prompt = prompt
        self.system = system
        self.calls += 1
        return self.reply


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
async def service(session):
    return FinancialService(session)


@pytest.fixture
def model():
    return StubModel()


@pytest.fixture
def agent(model):
    return CFOAgent(model)


async def _seed(session, periods):
    session.add_all(periods)
    await session.flush()


def _period(month, *, payroll="10000", basis=FinancialBasis.ACTUAL, status=ReviewStatus.APPROVED):
    return FinancialPeriod(month=month, basis=basis, review_status=status, payroll=D(payroll))


# --------------------------------------------------------------------------
# Configuration and selection
# --------------------------------------------------------------------------


def test_agent_is_scoped_to_the_cfo_pack(agent):
    assert agent.pack == "cfo"
    # 36 CFO skills minus the 2 restricted ones.
    assert len(agent.available_skills()) == 34


def test_restricted_skills_are_not_offered(agent):
    available = agent.available_skills()
    assert "payroll-processing" not in available
    assert "tax-compliance-management" not in available


@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("what is our cash position right now", "cash-monitoring"),
        ("model our cap table dilution", "cap-table-management"),
    ],
)
def test_selection_is_deterministic(agent, request_text, expected):
    assert agent.select_skill(request_text) == expected


def test_selection_returns_none_rather_than_guessing(agent):
    assert agent.select_skill("zzzzz") is None


def test_agent_without_a_pack_is_rejected(model):
    class Unscoped(SkillAgent):
        pass

    with pytest.raises(ValueError, match="must define a skill pack"):
        Unscoped(model)


# --------------------------------------------------------------------------
# Refusals
# --------------------------------------------------------------------------


async def test_running_a_restricted_skill_is_refused(agent, service):
    with pytest.raises(AgentRefusalError, match="restricted"):
        await agent.run(
            "payroll-processing",
            "run payroll",
            actor="cfo@aerora.test",
            service=service,
            opening_cash=D("100000"),
        )


async def test_running_another_packs_skill_is_refused(agent, service):
    """The CFO agent must not reach into the fundraising pack."""
    with pytest.raises(AgentRefusalError, match="fundraising"):
        await agent.run(
            "deck",
            "build a deck",
            actor="cfo@aerora.test",
            service=service,
            opening_cash=D("100000"),
        )


async def test_unknown_skill_is_refused(agent, service):
    with pytest.raises(AgentRefusalError, match="No skill named"):
        await agent.run(
            "no-such-skill",
            "do something",
            actor="a",
            service=service,
            opening_cash=D("100000"),
        )


async def test_cfo_agent_refuses_to_run_without_financial_data(agent):
    """A CFO answer with no verified figures behind it is worse than none."""
    with pytest.raises(AgentRefusalError, match="requires verified financial data"):
        await agent.run("cash-monitoring", "cash position", actor="a")


async def test_refusal_happens_before_the_model_is_called(agent, model, service):
    with pytest.raises(AgentRefusalError):
        await agent.run(
            "payroll-processing",
            "run payroll",
            actor="a",
            service=service,
            opening_cash=D("100000"),
        )

    assert model.calls == 0


# --------------------------------------------------------------------------
# Prompt construction
# --------------------------------------------------------------------------


async def test_prompt_carries_request_figures_and_instructions(agent, model, session, service):
    await _seed(session, [_period("2026-01"), _period("2026-02"), _period("2026-03")])

    await agent.run(
        "cash-monitoring",
        "What is our cash position?",
        actor="cfo@aerora.test",
        service=service,
        opening_cash=D("100000"),
    )

    prompt = model.prompt
    assert "REQUEST" in prompt
    assert "What is our cash position?" in prompt
    assert "AUTHORITATIVE FIGURES" in prompt
    assert "70000.00" in prompt
    assert "Cash Monitoring" in prompt


async def test_system_prompt_forbids_recomputation(agent, model, session, service):
    await _seed(session, [_period("2026-01")])

    await agent.run(
        "cash-monitoring",
        "cash position",
        actor="a",
        service=service,
        opening_cash=D("100000"),
    )

    system = model.system
    assert "authoritative" in system.lower()
    assert "Never recompute" in system
    assert "name it and stop" in system
    assert "draft pending review" in system


async def test_unapproved_figures_warn_inside_the_prompt(agent, model, session, service):
    await _seed(session, [_period("2026-01", status=ReviewStatus.DRAFT)])

    await agent.run(
        "cash-monitoring",
        "cash position",
        actor="a",
        service=service,
        opening_cash=D("100000"),
    )

    assert "NOT completed financial review" in model.prompt


# --------------------------------------------------------------------------
# Persistence
# --------------------------------------------------------------------------


async def test_run_is_persisted_with_figure_provenance(agent, session, service):
    await _seed(session, [_period("2026-01", payroll="10000")])

    result = await agent.run(
        "cash-monitoring",
        "cash position",
        actor="cfo@aerora.test",
        session=session,
        service=service,
        opening_cash=D("100000"),
    )

    assert result.run_id is not None
    run = (await session.execute(select(AgentRun))).scalar_one()

    assert run.agent_name == "cfo-agent"
    assert run.skill_name == "cash-monitoring"
    assert run.skill_pack == "cfo"
    assert run.actor == "cfo@aerora.test"
    assert run.output == "Draft analysis."
    assert run.figures_month == "2026-01"
    assert run.figures_basis == FinancialBasis.ACTUAL
    assert run.figures_used["cash"] == "90000.00"


async def test_run_is_recorded_as_draft(agent, session, service):
    await _seed(session, [_period("2026-01")])

    await agent.run(
        "cash-monitoring",
        "cash position",
        actor="a",
        session=session,
        service=service,
        opening_cash=D("100000"),
    )

    run = (await session.execute(select(AgentRun))).scalar_one()
    assert run.review_status == ReviewStatus.DRAFT
    assert run.is_publishable is False


async def test_draft_figures_make_the_run_unpublishable(agent, session, service):
    """Even an approved write-up of provisional numbers stays provisional."""
    await _seed(session, [_period("2026-01", status=ReviewStatus.DRAFT)])

    await agent.run(
        "cash-monitoring",
        "cash position",
        actor="a",
        session=session,
        service=service,
        opening_cash=D("100000"),
    )

    run = (await session.execute(select(AgentRun))).scalar_one()
    run.review_status = ReviewStatus.APPROVED

    assert run.figures_approved is False
    assert run.is_publishable is False


async def test_approved_run_on_approved_actuals_is_publishable(agent, session, service):
    await _seed(session, [_period("2026-01", payroll="10000")])

    await agent.run(
        "cash-monitoring",
        "cash position",
        actor="a",
        session=session,
        service=service,
        opening_cash=D("100000"),
        for_external_use=True,
    )

    run = (await session.execute(select(AgentRun))).scalar_one()
    assert run.figures_approved is True

    run.review_status = ReviewStatus.APPROVED
    assert run.is_publishable is True


async def test_warnings_are_persisted_with_the_run(agent, session, service):
    await _seed(session, [_period("2026-01", status=ReviewStatus.DRAFT)])

    await agent.run(
        "cash-monitoring",
        "cash position",
        actor="a",
        session=session,
        service=service,
        opening_cash=D("100000"),
    )

    run = (await session.execute(select(AgentRun))).scalar_one()
    assert any("NOT completed" in w for w in run.warnings["items"])


async def test_run_without_session_is_not_persisted(agent, session, service):
    await _seed(session, [_period("2026-01")])

    result = await agent.run(
        "cash-monitoring",
        "cash position",
        actor="a",
        service=service,
        opening_cash=D("100000"),
    )

    assert result.run_id is None
    assert (await session.execute(select(AgentRun))).first() is None


async def test_external_use_still_requires_approved_actuals(agent, session, service):
    await _seed(session, [_period("2026-01", status=ReviewStatus.DRAFT)])

    with pytest.raises(UnapprovedDataError):
        await agent.run(
            "cash-monitoring",
            "figures for the investor update",
            actor="a",
            session=session,
            service=service,
            opening_cash=D("100000"),
            for_external_use=True,
        )
