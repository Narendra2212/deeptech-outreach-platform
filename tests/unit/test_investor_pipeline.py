"""Tests for pipeline transitions, round progress and fit scoring."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.constants import (
    CommitmentStatus,
    InvestmentStage,
    RoundStatus,
    TargetStage,
)
from src.database.connection import Base
from src.database.models import (
    Commitment,
    FundraisingRound,
    InvestorFirm,
    InvestorTarget,
)
from src.investors.pipeline import InvalidTransitionError, PipelineService
from src.investors.scoring import FIT_CRITERIA, score_investor_fit

D = Decimal

TABLES = [
    Base.metadata.tables[n]
    for n in (
        "fundraising_rounds",
        "investor_firms",
        "investor_people",
        "investor_targets",
        "pipeline_events",
        "commitments",
    )
]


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
    return PipelineService(session)


async def _round(session, **kw):
    r = FundraisingRound(
        name=kw.pop("name", "Seed 2027"),
        stage=InvestmentStage.SEED,
        status=RoundStatus.ACTIVE,
        target_amount=kw.pop("target_amount", D("50000000")),
        **kw,
    )
    session.add(r)
    await session.flush()
    return r


async def _target(session, round_id, *, stage=TargetStage.RESEARCH, priority=50, name="Fund A"):
    firm = InvestorFirm(name=name, normalized_name=name.lower(), investor_type="vc")
    session.add(firm)
    await session.flush()
    t = InvestorTarget(round_id=round_id, firm_id=firm.id, stage=stage, priority=priority)
    session.add(t)
    await session.flush()
    return t


# --------------------------------------------------------------------------
# Transitions
# --------------------------------------------------------------------------


async def test_transition_records_an_event(session, service):
    r = await _round(session)
    t = await _target(session, r.id)

    event = await service.transition(t, TargetStage.QUALIFIED, actor="founder@aerora.test")

    assert t.stage == TargetStage.QUALIFIED
    assert event.from_stage == TargetStage.RESEARCH
    assert event.to_stage == TargetStage.QUALIFIED
    assert event.actor == "founder@aerora.test"


async def test_history_is_chronological(session, service):
    r = await _round(session)
    t = await _target(session, r.id)

    await service.transition(t, TargetStage.QUALIFIED, actor="a")
    await service.transition(t, TargetStage.READY_TO_CONTACT, actor="a")
    await service.transition(t, TargetStage.CONTACTED, actor="a")

    stages = [e.to_stage for e in await service.history(t.id)]
    assert stages == [
        TargetStage.QUALIFIED,
        TargetStage.READY_TO_CONTACT,
        TargetStage.CONTACTED,
    ]


async def test_transition_to_same_stage_is_rejected(session, service):
    r = await _round(session)
    t = await _target(session, r.id)

    with pytest.raises(InvalidTransitionError, match="already at"):
        await service.transition(t, TargetStage.RESEARCH, actor="a")


async def test_terminal_stage_requires_a_reason(session, service):
    """A pass without a reason cannot be learned from."""
    r = await _round(session)
    t = await _target(session, r.id)

    with pytest.raises(InvalidTransitionError, match="reason is required"):
        await service.transition(t, TargetStage.PASSED, actor="a")

    event = await service.transition(t, TargetStage.PASSED, actor="a", reason="Out of thesis")
    assert event.reason == "Out of thesis"


async def test_regression_is_blocked_by_default(session, service):
    r = await _round(session)
    t = await _target(session, r.id, stage=TargetStage.DILIGENCE)

    with pytest.raises(InvalidTransitionError, match="is behind"):
        await service.transition(t, TargetStage.CONTACTED, actor="a")


async def test_regression_is_allowed_when_requested(session, service):
    r = await _round(session)
    t = await _target(session, r.id, stage=TargetStage.DILIGENCE)

    await service.transition(t, TargetStage.CONTACTED, actor="a", allow_regression=True)

    assert t.stage == TargetStage.CONTACTED


async def test_reopening_a_terminal_target_needs_permission(session, service):
    r = await _round(session)
    t = await _target(session, r.id, stage=TargetStage.PASSED)

    with pytest.raises(InvalidTransitionError, match="terminal stage"):
        await service.transition(t, TargetStage.MEETING, actor="a")

    await service.transition(t, TargetStage.MEETING, actor="a", allow_regression=True)
    assert t.stage == TargetStage.MEETING


# --------------------------------------------------------------------------
# Round progress
# --------------------------------------------------------------------------


async def test_progress_separates_soft_from_hard_commitments(session, service):
    """Reporting soft circles as money overstates a round."""
    r = await _round(session, target_amount=D("50000000"))
    session.add_all(
        [
            Commitment(
                round_id=r.id,
                investor_name="Soft Fund",
                amount=D("10000000"),
                status=CommitmentStatus.SOFT_CIRCLED,
            ),
            Commitment(
                round_id=r.id,
                investor_name="Signed Fund",
                amount=D("15000000"),
                status=CommitmentStatus.SIGNED,
            ),
            Commitment(
                round_id=r.id,
                investor_name="Wired Fund",
                amount=D("5000000"),
                status=CommitmentStatus.WIRED,
            ),
        ]
    )
    await session.flush()

    progress = await service.progress(r.id)

    assert progress.soft_committed == D("10000000")
    assert progress.hard_committed == D("20000000")
    assert progress.remaining == D("30000000")
    assert progress.hard_pct == D("0.4")


async def test_withdrawn_commitments_are_excluded(session, service):
    r = await _round(session)
    session.add(
        Commitment(
            round_id=r.id,
            investor_name="Gone",
            amount=D("9000000"),
            status=CommitmentStatus.WITHDRAWN,
        )
    )
    await session.flush()

    progress = await service.progress(r.id)

    assert progress.soft_committed == D(0)
    assert progress.hard_committed == D(0)


async def test_progress_counts_pipeline_stages(session, service):
    r = await _round(session)
    await _target(session, r.id, stage=TargetStage.RESEARCH, name="A")
    await _target(session, r.id, stage=TargetStage.CONTACTED, name="B")
    t = await _target(session, r.id, stage=TargetStage.CONTACTED, name="C")
    await service.transition(t, TargetStage.PASSED, actor="a", reason="No fit")

    progress = await service.progress(r.id)

    assert progress.total_targets == 3
    assert progress.passed == 1
    assert progress.active_targets == 2


async def test_progress_without_target_amount_has_no_percentage(session, service):
    r = await _round(session, target_amount=None)
    progress = await service.progress(r.id)

    assert progress.hard_pct is None
    assert progress.remaining is None


async def test_targets_are_ordered_by_priority(session, service):
    r = await _round(session)
    await _target(session, r.id, priority=10, name="Low")
    await _target(session, r.id, priority=90, name="High")

    targets = await service.targets_for_round(r.id)

    assert [t.priority for t in targets] == [90, 10]


# --------------------------------------------------------------------------
# Fit scoring
# --------------------------------------------------------------------------


def test_criteria_weights_sum_to_one_hundred():
    assert sum(c.weight for c in FIT_CRITERIA) == D(100)


def test_perfect_fit_scores_near_maximum():
    result = score_investor_fit(
        {
            "sectors": ["drone", "ai", "deep tech", "aerospace", "manufacturing"],
            "related_portfolio": ["Test Robots", "Test Drones"],
            "strategic_value": "Customers in infrastructure",
            "last_investment_on": date.today().isoformat(),
            "reachable_people": 1,
            "investment_stages": ["seed"],
            "ticket_size_min": 250000,
            "ticket_size_max": 1000000,
            "geographies": ["india"],
            "warm_introductions": [{"connector_name": "Asha", "strength": 100}],
            "claim_count": 4,
            "evidenced_claim_count": 4,
        },
        {
            "sectors": ["drone", "ai"],
            "stage": "seed",
            "minimum_check": 200000,
            "maximum_check": 1500000,
            "country": "india",
        },
    )

    assert result.score == D(100)


def test_empty_investor_scores_zero_not_null():
    """An unresearched investor must never outrank a researched one."""
    result = score_investor_fit({}, {"sectors": ["drone"], "stage": "seed"})

    assert result.score == D(0)
    assert len(result.contributions) == len(FIT_CRITERIA)


def test_score_is_deterministic():
    investor = {"sectors": ["ai"], "investment_stages": ["seed"]}
    company = {"sectors": ["ai"], "stage": "seed"}

    assert (
        score_investor_fit(investor, company).score == score_investor_fit(investor, company).score
    )


def test_every_contribution_carries_an_explanation():
    result = score_investor_fit({"sectors": ["ai"]}, {"sectors": ["ai", "drone"], "stage": "seed"})

    assert all(c.detail for c in result.contributions)
    assert "Fit score" in result.rationale
    points = {c.key: c.points for c in result.contributions}
    assert (points["ai_vision"], points["drones_robotics"]) == (D("7.00"), D(0))


def test_theme_words_are_matched_whole():
    result = score_investor_fit({"sectors": ["retail", "spacex fans"], "thesis": "Chairs"}, {})
    assert result.score == D(0)


@pytest.mark.parametrize(
    "last, points", [("2026-06-01", 7), ("2025-06-01", 3.5), ("2020-01-01", 0)]
)
def test_an_old_investment_is_not_a_sign_of_activity(last, points):
    result = score_investor_fit({"last_investment_on": last}, {"today": date(2026, 12, 1)})
    assert next(c for c in result.contributions if c.key == "activity").points == D(str(points))


def test_cheque_size_outside_round_bounds_scores_zero():
    result = score_investor_fit(
        {"ticket_size_min": 50_000_000, "ticket_size_max": 100_000_000},
        {"minimum_check": 100_000, "maximum_check": 1_000_000},
    )

    cheque = next(c for c in result.contributions if c.key == "check_size")
    assert cheque.points == D(0)
    assert "above" in cheque.detail


def test_weak_warm_intro_scores_proportionally():
    result = score_investor_fit(
        {"warm_introductions": [{"connector_name": "Dev", "strength": 30}]}, {}
    )

    intro = next(c for c in result.contributions if c.key == "contact")
    assert intro.points == D("0.72")


def test_score_serialises_for_storage():
    result = score_investor_fit({"sectors": ["ai"]}, {"sectors": ["ai"]})
    payload = result.as_dict()

    assert payload["score"] == str(result.score)
    assert len(payload["contributions"]) == len(FIT_CRITERIA)
    assert all(isinstance(c["points"], str) for c in payload["contributions"])
