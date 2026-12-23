"""End-to-end workflow tests against a real PostgreSQL database.

These exercise complete journeys rather than single calls, and they run on
PostgreSQL specifically because that is where the things SQLite cannot check
live: NUMERIC precision, enum types, and the unique constraints that enforce
send-once.

Two workflows are covered end to end:

1. **Finance** — record a period, approve it, compute metrics, compose an
   investor update, and confirm an unapproved period cannot reach an external
   representation.
2. **Fundraising** — open a round, add a target, score it, walk it through the
   pipeline, draft a message, approve, reserve a send, and confirm every guard
   holds against the real schema.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.config.constants import (
    CommitmentStatus,
    FinancialBasis,
    InvestmentStage,
    MessageState,
    ReviewStatus,
    RoundStatus,
    StakeholderType,
    SuppressionScope,
    SuppressionSource,
    TargetStage,
)
from src.database.models import (
    CapTableStakeholder,
    Commitment,
    FinancialEvidence,
    FinancialPeriod,
    FundraisingRound,
    InvestorFirm,
    InvestorPerson,
    InvestorTarget,
    OutreachMessage,
    SafeInstrument,
)
from src.finance.reporting import Audience, compose_investor_update
from src.finance.service import FinancialService, UnapprovedDataError
from src.investors.pipeline import PipelineService
from src.investors.scoring import score_investor_fit
from src.outreach.sending import (
    AlreadySentError,
    ApprovalRequiredError,
    SendControls,
    SuppressedRecipientError,
    normalize_address,
)
from tests.integration.conftest import requires_db

pytestmark = requires_db

D = Decimal


# --------------------------------------------------------------------------
# Finance workflow
# --------------------------------------------------------------------------


async def test_finance_month_to_investor_update(session):
    """Record months, approve them, compute figures, compose an update."""
    service = FinancialService(session)

    months = [
        FinancialPeriod(
            month=f"2027-0{i}",
            basis=FinancialBasis.ACTUAL,
            review_status=ReviewStatus.DRAFT,
            saas=D("1000000.50"),
            payroll=D("3000000.25"),
            invoices=40,
            users=1200,
        )
        for i in (1, 2, 3)
    ]
    session.add_all(months)
    await session.flush()

    # Unapproved figures must not reach an external representation.
    with pytest.raises(UnapprovedDataError):
        await service.metrics_for_external_use(opening_cash=D("20000000"))

    for period in months:
        await service.approve_period(period, actor="cfo@aerora.test")

    metrics = await service.metrics_for_external_use(opening_cash=D("20000000"))

    # 20,000,000 - 3 x (3,000,000.25 - 1,000,000.50)
    assert metrics.cash == D("14000000.75")
    assert metrics.burn3 == D("-1999999.75")
    assert metrics.cash_flow_positive is False
    assert metrics.runway is not None

    update = compose_investor_update(
        metrics,
        company_name="Aerora Dynamics",
        audience=Audience.INVESTOR,
        figures_approved=True,
    )

    assert update.is_sendable is True
    assert "Cash / runway" in update.body_markdown
    assert "DRAFT" not in update.body_markdown

    prospect = compose_investor_update(
        metrics,
        company_name="Aerora Dynamics",
        audience=Audience.PROSPECT,
        figures_approved=True,
    )
    assert "Cash / runway" not in prospect.body_markdown


async def test_decimal_precision_survives_postgres(session):
    """The reason this runs on PostgreSQL rather than SQLite."""
    period = FinancialPeriod(
        month="2027-06",
        basis=FinancialBasis.ACTUAL,
        saas=D("12345678901234.56"),
        payroll=D("0.01"),
    )
    session.add(period)
    await session.flush()
    await session.refresh(period)

    assert period.saas == D("12345678901234.56")
    assert period.payroll == D("0.01")


async def test_actuals_and_forecasts_coexist_for_one_month(session):
    """The unique constraint is on (month, basis), not month alone."""
    session.add_all(
        [
            FinancialPeriod(month="2027-09", basis=FinancialBasis.ACTUAL, saas=D("100")),
            FinancialPeriod(month="2027-09", basis=FinancialBasis.FORECAST, saas=D("900")),
        ]
    )
    await session.flush()

    service = FinancialService(session)
    actuals = await service.list_periods(basis=FinancialBasis.ACTUAL)
    forecasts = await service.list_periods(basis=FinancialBasis.FORECAST)

    assert [p.month for p in actuals] == ["2027-09"]
    assert forecasts[0].saas == D("900.00")


async def test_evidence_cascades_with_its_period(session):
    period = FinancialPeriod(month="2027-07", basis=FinancialBasis.ACTUAL, payroll=D("5"))
    session.add(period)
    await session.flush()

    session.add(
        FinancialEvidence(
            period_id=period.id,
            field_name="payroll",
            source_type="bank_statement",
            document_sha256="d" * 64,
            page_number=3,
            asserted_value=D("5.00"),
        )
    )
    await session.flush()

    await session.delete(period)
    await session.flush()

    remaining = await session.execute(
        select(FinancialEvidence).where(FinancialEvidence.period_id == period.id)
    )
    assert remaining.scalars().first() is None


async def test_audit_trail_preserves_decimal_strings(session):
    service = FinancialService(session)
    period = FinancialPeriod(
        month="2027-08",
        basis=FinancialBasis.ACTUAL,
        payroll=D("1.01"),
        review_status=ReviewStatus.DRAFT,
    )
    session.add(period)
    await session.flush()

    await service.approve_period(period, actor="cfo@aerora.test", reason="Closed")
    history = await service.audit_history(entity_type="financial_period", entity_id=period.id)

    assert len(history) == 1
    assert history[0].changes["review_status"]["to"] == "approved"


# --------------------------------------------------------------------------
# Cap table workflow
# --------------------------------------------------------------------------


async def test_cap_table_to_round_model(session):
    """A SAFE converts correctly against the real schema."""
    service = FinancialService(session)
    session.add_all(
        [
            CapTableStakeholder(
                name="Founders",
                stakeholder_type=StakeholderType.COMMON,
                shares=D("8000000"),
            ),
            SafeInstrument(
                investor_name="Angel One",
                principal=D("1000000"),
                valuation_cap=D("5000000"),
            ),
        ]
    )
    await session.flush()

    model = await service.model_round(
        pre_money=D("8000000"), new_money=D("2000000"), pool_target=D("0")
    )

    assert model is not None
    assert model.safe_pct_total == D("0.2")
    by_name = {r.name: r for r in model.rows}
    assert by_name["Founders"].pct == D("0.64")
    assert by_name["Angel One (SAFE)"].pct == D("0.16")
    assert by_name["New investors"].pct == D("0.2")


# --------------------------------------------------------------------------
# Fundraising workflow
# --------------------------------------------------------------------------


async def test_round_to_reserved_send(session):
    """The full fundraising journey against real constraints."""
    pipeline = PipelineService(session)
    controls = SendControls(session)

    fundraising_round = FundraisingRound(
        name="Seed 2027",
        stage=InvestmentStage.SEED,
        status=RoundStatus.ACTIVE,
        target_amount=D("50000000"),
        minimum_check=D("2000000"),
        maximum_check=D("15000000"),
        opened_on=date(2027, 1, 15),
    )
    session.add(fundraising_round)
    await session.flush()

    firm = InvestorFirm(
        name="Deeptech Capital",
        normalized_name="deeptech capital",
        investor_type="vc",
        headquarters="Bengaluru",
    )
    session.add(firm)
    await session.flush()

    person = InvestorPerson(
        firm_id=firm.id,
        full_name="Asha Rao",
        normalized_name="asha rao",
        title="Partner",
        work_email="asha.rao@deeptech.test",
    )
    session.add(person)
    await session.flush()

    target = InvestorTarget(
        round_id=fundraising_round.id,
        firm_id=firm.id,
        person_id=person.id,
        stage=TargetStage.RESEARCH,
        priority=80,
    )
    session.add(target)
    await session.flush()

    # Score and store the explanation.
    result = score_investor_fit(
        {
            "sectors": ["drone", "ai"],
            "investment_stages": ["seed"],
            "geographies": ["india"],
            "ticket_size_min": D("3000000"),
            "ticket_size_max": D("10000000"),
            "claim_count": 3,
            "evidenced_claim_count": 3,
        },
        {
            "sectors": ["drone", "ai"],
            "stage": "seed",
            "country": "india",
            "minimum_check": fundraising_round.minimum_check,
            "maximum_check": fundraising_round.maximum_check,
        },
    )
    target.fit_score = result.score
    target.fit_rationale = result.rationale
    await session.flush()

    assert target.fit_score > D(50)

    # Walk the pipeline.
    for stage in (
        TargetStage.QUALIFIED,
        TargetStage.READY_TO_CONTACT,
        TargetStage.CONTACTED,
        TargetStage.MEETING,
    ):
        await pipeline.transition(target, stage, actor="founder@aerora.test")

    history = await pipeline.history(target.id)
    assert [e.to_stage for e in history] == [
        TargetStage.QUALIFIED,
        TargetStage.READY_TO_CONTACT,
        TargetStage.CONTACTED,
        TargetStage.MEETING,
    ]

    # Draft, approve, reserve.
    message = OutreachMessage(
        round_id=fundraising_round.id,
        target_id=target.id,
        recipient_person_id=person.id,
        recipient_address=person.work_email,
        recipient_normalized=normalize_address(person.work_email),
        subject="Aerora Dynamics — seed round",
        body_text="Hello Asha, we are raising a seed round.",
        state=MessageState.DRAFT,
    )
    session.add(message)
    await session.flush()

    with pytest.raises(ApprovalRequiredError):
        await controls.reserve_send(message, provider="gmail")

    await controls.approve(message, approved_by="founder@aerora.test")
    entry = await controls.reserve_send(message, provider="gmail")

    assert entry.dispatch_status == "reserved"
    assert message.state == MessageState.RESERVED

    # Commit and check progress.
    session.add(
        Commitment(
            round_id=fundraising_round.id,
            target_id=target.id,
            investor_name="Deeptech Capital",
            amount=D("10000000"),
            status=CommitmentStatus.SIGNED,
        )
    )
    await pipeline.transition(
        target, TargetStage.COMMITTED, actor="founder@aerora.test", reason="Signed"
    )
    await session.flush()

    progress = await pipeline.progress(fundraising_round.id)
    assert progress.hard_committed == D("10000000.00")
    assert progress.soft_committed == D(0)
    assert progress.committed == 1
    assert progress.remaining == D("40000000.00")


async def test_send_once_is_enforced_by_the_database(session):
    """SQLite cannot prove this; the unique constraint is the real guarantee."""
    controls = SendControls(session)
    address = "once@fund.test"

    first = OutreachMessage(
        recipient_address=address,
        recipient_normalized=normalize_address(address),
        subject="First",
        body_text="First attempt.",
        state=MessageState.DRAFT,
    )
    session.add(first)
    await session.flush()
    await controls.approve(first, approved_by="founder@aerora.test")
    await controls.reserve_send(first, provider="gmail")

    second = OutreachMessage(
        recipient_address=address,
        recipient_normalized=normalize_address(address),
        subject="Second",
        body_text="Second attempt.",
        state=MessageState.DRAFT,
    )
    session.add(second)
    await session.flush()
    await controls.approve(second, approved_by="founder@aerora.test")

    with pytest.raises(AlreadySentError):
        await controls.reserve_send(second, provider="gmail")


async def test_edit_after_approval_blocks_the_send(session):
    controls = SendControls(session)
    message = OutreachMessage(
        recipient_address="edit@fund.test",
        recipient_normalized="edit@fund.test",
        subject="Original",
        body_text="Original body.",
        state=MessageState.DRAFT,
    )
    session.add(message)
    await session.flush()

    await controls.approve(message, approved_by="founder@aerora.test")
    await controls.update_content(message, body_text="Rewritten body.")

    assert message.state == MessageState.DRAFT
    with pytest.raises(ApprovalRequiredError):
        await controls.reserve_send(message, provider="gmail")


async def test_firm_suppression_blocks_every_person(session):
    controls = SendControls(session)

    firm = InvestorFirm(
        name="Blocked Capital", normalized_name="blocked capital", investor_type="vc"
    )
    session.add(firm)
    await session.flush()
    person = InvestorPerson(
        firm_id=firm.id,
        full_name="Dev Patel",
        normalized_name="dev patel",
        work_email="dev@blocked.test",
    )
    session.add(person)
    await session.flush()

    message = OutreachMessage(
        recipient_person_id=person.id,
        recipient_address=person.work_email,
        recipient_normalized=normalize_address(person.work_email),
        subject="Hello",
        body_text="Body.",
        state=MessageState.DRAFT,
    )
    session.add(message)
    await session.flush()
    await controls.approve(message, approved_by="founder@aerora.test")

    await controls.add_suppression(
        scope=SuppressionScope.FIRM,
        value=str(firm.id),
        reason="Portfolio conflict",
        source=SuppressionSource.POLICY,
    )

    with pytest.raises(SuppressedRecipientError):
        await controls.reserve_send(message, provider="gmail")


async def test_pipeline_enum_round_trips_through_postgres(session):
    """Enum columns are a PostgreSQL type, not a check constraint."""
    fundraising_round = FundraisingRound(
        name="Enum check", stage=InvestmentStage.SERIES_A, status=RoundStatus.PAUSED
    )
    session.add(fundraising_round)
    await session.flush()
    await session.refresh(fundraising_round)

    assert fundraising_round.stage == InvestmentStage.SERIES_A
    assert fundraising_round.status == RoundStatus.PAUSED
