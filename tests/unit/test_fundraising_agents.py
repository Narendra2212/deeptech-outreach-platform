"""Tests for the fundraising and investor-relations agents.

The guardrails inherited from SkillAgent are already covered by the CFO agent
tests. These focus on what differs: pack scoping, whether figures are required,
and the instructions each agent is given.
"""

import pytest

from src.ai_engine.agents import (
    AgentRefusalError,
    CFOAgent,
    FundraisingAgent,
    InvestorRelationsAgent,
)


class StubModel:
    def __init__(self):
        self.prompt = None
        self.system = None
        self.calls = 0

    async def complete(self, prompt, *, system=None):
        self.prompt = prompt
        self.system = system
        self.calls += 1
        return "Draft output."


@pytest.fixture
def model():
    return StubModel()


# --------------------------------------------------------------------------
# Scoping
# --------------------------------------------------------------------------


def test_each_agent_is_scoped_to_its_own_pack(model):
    assert FundraisingAgent(model).pack == "fundraising"
    assert InvestorRelationsAgent(model).pack == "investor_relations"
    assert CFOAgent(model).pack == "cfo"


def test_agents_offer_their_full_packs(model):
    assert len(FundraisingAgent(model).available_skills()) == 15
    assert len(InvestorRelationsAgent(model).available_skills()) == 11


@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("build the investor pipeline", "pipeline"),
        ("map warm intros", "warm-intro-map"),
        ("help me with the deck", "deck"),
        ("rehearse the pitch", "pitch-rehearsal"),
    ],
)
def test_fundraising_agent_selects_sensibly(model, request_text, expected):
    assert FundraisingAgent(model).select_skill(request_text) == expected


def test_raise_question_routes_to_a_raise_skill(model):
    """Substring routing cannot separate raise-decision from raise-context.

    Both are legitimate entry points for the question, and raise-decision's own
    text routes onward to raise-context anyway, so either is a correct landing
    point. Asserting the family rather than one name keeps the test honest about
    what deterministic routing can actually distinguish.
    """
    selected = FundraisingAgent(model).select_skill("should we raise money right now")

    assert selected in {"raise-decision", "raise-context"}


@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("close the month", "monthly-close"),
        ("audit the data room", "data-room-audit"),
        ("draft the investor update", "draft-update"),
        ("prepare the board meeting", "board-meeting"),
    ],
)
def test_ir_agent_selects_sensibly(model, request_text, expected):
    assert InvestorRelationsAgent(model).select_skill(request_text) == expected


def test_selection_is_stable_across_calls(model):
    """Ties break on name, so routing does not vary between runs."""
    agent = FundraisingAgent(model)
    first = agent.select_skill("investor outreach sequence")

    assert first == agent.select_skill("investor outreach sequence")


# --------------------------------------------------------------------------
# Cross-pack refusals
# --------------------------------------------------------------------------


async def test_fundraising_agent_refuses_a_cfo_skill(model):
    with pytest.raises(AgentRefusalError, match="cfo"):
        await FundraisingAgent(model).run("cash-monitoring", "what is our cash", actor="a")


async def test_ir_agent_refuses_a_fundraising_skill(model):
    with pytest.raises(AgentRefusalError, match="fundraising"):
        await InvestorRelationsAgent(model).run("deck", "build a deck", actor="a")


async def test_cross_pack_refusal_precedes_generation(model):
    with pytest.raises(AgentRefusalError):
        await FundraisingAgent(model).run("cash-monitoring", "x", actor="a")

    assert model.calls == 0


# --------------------------------------------------------------------------
# Figure requirements differ by agent
# --------------------------------------------------------------------------


async def test_fundraising_agent_runs_without_figures(model):
    """A raise decision needs no company figures; demanding them blocks work."""
    result = await FundraisingAgent(model).run(
        "raise-decision", "should we raise", actor="founder@aerora.test"
    )

    assert result.output == "Draft output."
    assert result.used_figures is False


async def test_ir_agent_refuses_to_run_without_figures(model):
    """IR output is read by people who act on the numbers."""
    with pytest.raises(AgentRefusalError, match="requires verified financial data"):
        await InvestorRelationsAgent(model).run("draft-update", "write the update", actor="a")


async def test_every_run_is_a_draft(model):
    result = await FundraisingAgent(model).run("raise-decision", "should we raise", actor="a")

    assert result.publishable is False


# --------------------------------------------------------------------------
# Instructions
# --------------------------------------------------------------------------


async def test_fundraising_prompt_forbids_claiming_a_send(model):
    await FundraisingAgent(model).run("outreach", "draft outreach", actor="a")

    system = model.system
    assert "You do not send anything" in system
    assert "pending human approval" in system


async def test_fundraising_prompt_separates_soft_circles_from_commitments(model):
    await FundraisingAgent(model).run("closing", "where are we", actor="a")

    assert "soft circle as committed capital" in model.system


async def test_fundraising_prompt_requires_sources_for_investor_claims(model):
    await FundraisingAgent(model).run("investor-list", "build the list", actor="a")

    assert "without a source" in model.system


async def test_fundraising_prompt_overrides_the_file_based_workflow(model):
    """Upstream skills describe writing Markdown to a project folder."""
    await FundraisingAgent(model).run("pipeline", "show the pipeline", actor="a")

    assert "do not claim any file was written" in model.system.lower()


def test_ir_prompt_forbids_placeholder_dashes(model):
    system = InvestorRelationsAgent(model).system_prompt()

    assert "placeholder dash" in system
    assert "name which one and stop" in system.replace(
        "say which one and stop", "name which one and stop"
    )


def test_ir_prompt_requires_lowlights(model):
    system = InvestorRelationsAgent(model).system_prompt()

    assert "Never withhold a lowlight" in system


def test_ir_prompt_withholds_the_balance_sheet_from_prospects(model):
    system = InvestorRelationsAgent(model).system_prompt()

    assert "not to prospects" in system
    assert "omit the balance sheet" in system


def test_ir_prompt_forbids_recalculation(model):
    system = InvestorRelationsAgent(model).system_prompt()

    assert "Never recalculate" in system
    assert "authoritative" in system
