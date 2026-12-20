"""Tests for the outreach send controls.

These cover the five invariants ported from outreachr. They are the reason the
module exists, so each has a test named after the failure it prevents.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.constants import (
    ApprovalStatus,
    DispatchStatus,
    MessageState,
    SuppressionScope,
    SuppressionSource,
)
from src.database.connection import Base
from src.database.models import InvestorFirm, InvestorPerson, OutreachMessage
from src.outreach.sending import (
    AlreadySentError,
    ApprovalRequiredError,
    OutreachGuardError,
    SendControls,
    SuppressedRecipientError,
    content_hash,
    normalize_address,
)

TABLES = [
    Base.metadata.tables[n]
    for n in (
        "fundraising_rounds",
        "investor_firms",
        "investor_people",
        "investor_targets",
        "outreach_messages",
        "outreach_approvals",
        "suppressions",
        "send_ledger",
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
async def controls(session):
    return SendControls(session)


async def _message(session, address="partner@fund.test", **kw):
    msg = OutreachMessage(
        recipient_address=address,
        recipient_normalized=normalize_address(address),
        subject=kw.pop("subject", "Aerora Dynamics — seed round"),
        body_text=kw.pop("body_text", "Hello, we are raising."),
        state=MessageState.DRAFT,
        **kw,
    )
    session.add(msg)
    await session.flush()
    return msg


# --------------------------------------------------------------------------
# Hashing and normalisation
# --------------------------------------------------------------------------


def test_address_normalisation_is_case_insensitive():
    assert normalize_address("  Partner@Fund.TEST ") == "partner@fund.test"


def test_hash_changes_with_every_content_field():
    base = {
        "recipient_normalized": "a@b.test",
        "subject": "s",
        "body_text": "b",
        "attachments": {},
    }
    original = content_hash(**base)

    assert content_hash(**{**base, "subject": "s2"}) != original
    assert content_hash(**{**base, "body_text": "b2"}) != original
    assert content_hash(**{**base, "recipient_normalized": "c@d.test"}) != original
    assert content_hash(**{**base, "attachments": {"f": 1}}) != original


def test_hash_is_stable_for_equivalent_attachments():
    a = content_hash(
        recipient_normalized="a@b.test", subject="s", body_text="b", attachments={"x": 1, "y": 2}
    )
    b = content_hash(
        recipient_normalized="a@b.test", subject="s", body_text="b", attachments={"y": 2, "x": 1}
    )
    assert a == b


# --------------------------------------------------------------------------
# Invariant 1 and 2: approval binds to content; editing revokes
# --------------------------------------------------------------------------


async def test_approval_records_the_content_hash(session, controls):
    msg = await _message(session)

    approval = await controls.approve(msg, approved_by="founder@aerora.test")

    assert msg.state == MessageState.APPROVED
    assert approval.status == ApprovalStatus.ACTIVE
    assert len(approval.content_sha256) == 64


async def test_editing_the_body_revokes_the_approval(session, controls):
    """The core guarantee: consent does not carry over to new wording."""
    msg = await _message(session)
    approval = await controls.approve(msg, approved_by="founder@aerora.test")

    await controls.update_content(msg, body_text="Completely different pitch.")

    assert approval.status == ApprovalStatus.REVOKED
    assert approval.revoked_at is not None
    assert msg.state == MessageState.DRAFT
    assert await controls.live_approval(msg) is None


async def test_editing_the_recipient_revokes_the_approval(session, controls):
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")

    await controls.update_content(msg, recipient_address="someone.else@fund.test")

    assert msg.state == MessageState.DRAFT
    assert await controls.live_approval(msg) is None


async def test_a_no_op_edit_keeps_the_approval(session, controls):
    """Rewriting identical text must not force a pointless re-review."""
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")

    await controls.update_content(msg, subject=msg.subject)

    assert msg.state == MessageState.APPROVED
    assert await controls.live_approval(msg) is not None


async def test_reapproval_supersedes_the_previous_approval(session, controls):
    msg = await _message(session)
    first = await controls.approve(msg, approved_by="founder@aerora.test")
    await controls.update_content(msg, body_text="Revised pitch.")

    second = await controls.approve(msg, approved_by="founder@aerora.test")

    assert first.status == ApprovalStatus.REVOKED
    assert second.status == ApprovalStatus.ACTIVE
    assert await controls.live_approval(msg) is second


async def test_expired_approval_is_not_live(session, controls):
    msg = await _message(session)
    await controls.approve(
        msg,
        approved_by="founder@aerora.test",
        expires_at=datetime.utcnow() - timedelta(hours=1),
    )

    assert await controls.live_approval(msg) is None


# --------------------------------------------------------------------------
# Invariant 3: send requires a live matching approval
# --------------------------------------------------------------------------


async def test_send_without_approval_is_refused(session, controls):
    msg = await _message(session)

    with pytest.raises(ApprovalRequiredError):
        await controls.reserve_send(msg, provider="gmail")


async def test_send_after_edit_is_refused(session, controls):
    """Edited-after-approval is the exact case this guard exists for."""
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")
    await controls.update_content(msg, body_text="Sneaky change.")

    with pytest.raises(ApprovalRequiredError):
        await controls.reserve_send(msg, provider="gmail")


async def test_send_with_expired_approval_is_refused(session, controls):
    msg = await _message(session)
    await controls.approve(
        msg,
        approved_by="founder@aerora.test",
        expires_at=datetime.utcnow() - timedelta(minutes=1),
    )

    with pytest.raises(ApprovalRequiredError):
        await controls.reserve_send(msg, provider="gmail")


# --------------------------------------------------------------------------
# Invariant 4: suppressed recipients are never sent to
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scope", "value"),
    [
        (SuppressionScope.EMAIL, "partner@fund.test"),
        (SuppressionScope.DOMAIN, "fund.test"),
        (SuppressionScope.GLOBAL, "all"),
    ],
)
async def test_suppression_blocks_the_send(session, controls, scope, value):
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")
    await controls.add_suppression(
        scope=scope,
        value=value,
        reason="Asked not to be contacted",
        source=SuppressionSource.FOUNDER,
    )

    with pytest.raises(SuppressedRecipientError):
        await controls.reserve_send(msg, provider="gmail")


async def test_firm_suppression_blocks_every_person_at_the_firm(session, controls):
    firm = InvestorFirm(name="Fund", normalized_name="fund", investor_type="vc")
    session.add(firm)
    await session.flush()
    person = InvestorPerson(firm_id=firm.id, full_name="A Partner", normalized_name="a partner")
    session.add(person)
    await session.flush()

    msg = await _message(session, recipient_person_id=person.id)
    await controls.approve(msg, approved_by="founder@aerora.test")
    await controls.add_suppression(
        scope=SuppressionScope.FIRM,
        value=str(firm.id),
        reason="Conflict",
        source=SuppressionSource.POLICY,
    )

    with pytest.raises(SuppressedRecipientError):
        await controls.reserve_send(msg, provider="gmail")


async def test_inactive_suppression_does_not_block(session, controls):
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")
    suppression = await controls.add_suppression(
        scope=SuppressionScope.EMAIL,
        value="partner@fund.test",
        reason="Bounced",
        source=SuppressionSource.BOUNCE,
    )
    suppression.active = False
    await session.flush()

    entry = await controls.reserve_send(msg, provider="gmail")
    assert entry.dispatch_status == DispatchStatus.RESERVED


# --------------------------------------------------------------------------
# Invariant 5: at most one send per recipient
# --------------------------------------------------------------------------


async def test_reservation_precedes_dispatch(session, controls):
    """The ledger row must exist before any provider call."""
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")

    entry = await controls.reserve_send(msg, provider="gmail")

    assert entry.dispatch_status == DispatchStatus.RESERVED
    assert entry.completed_at is None
    assert msg.state == MessageState.RESERVED


async def test_second_send_to_same_recipient_is_refused(session, controls):
    msg1 = await _message(session)
    await controls.approve(msg1, approved_by="founder@aerora.test")
    await controls.reserve_send(msg1, provider="gmail")

    msg2 = await _message(session, subject="Second attempt")
    await controls.approve(msg2, approved_by="founder@aerora.test")

    with pytest.raises(AlreadySentError):
        await controls.reserve_send(msg2, provider="gmail")


async def test_reserving_twice_for_one_message_is_refused(session, controls):
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")
    await controls.reserve_send(msg, provider="gmail")

    with pytest.raises(OutreachGuardError):
        await controls.reserve_send(msg, provider="gmail")


async def test_reservation_consumes_the_approval(session, controls):
    msg = await _message(session)
    approval = await controls.approve(msg, approved_by="founder@aerora.test")
    await controls.reserve_send(msg, provider="gmail")

    assert approval.status == ApprovalStatus.USED


async def test_reserved_message_cannot_be_edited(session, controls):
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")
    await controls.reserve_send(msg, provider="gmail")

    with pytest.raises(OutreachGuardError, match="no longer be edited"):
        await controls.update_content(msg, body_text="too late")


# --------------------------------------------------------------------------
# Dispatch outcomes
# --------------------------------------------------------------------------


async def test_dispatch_marks_sent(session, controls):
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")
    entry = await controls.reserve_send(msg, provider="gmail")

    await controls.mark_dispatched(entry, provider_message_id="prov-1")

    assert entry.dispatch_status == DispatchStatus.SENT
    assert msg.state == MessageState.SENT


async def test_pre_dispatch_failure_is_failed_safe(session, controls):
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")
    entry = await controls.reserve_send(msg, provider="gmail")

    await controls.mark_failed(entry, error_code="auth", error_detail="token expired")

    assert entry.dispatch_status == DispatchStatus.FAILED_PRE_DISPATCH
    assert msg.state == MessageState.FAILED_SAFE


async def test_ambiguous_dispatch_keeps_the_recipient_blocked(session, controls):
    """An unconfirmed send must never be retried into a duplicate."""
    msg = await _message(session)
    await controls.approve(msg, approved_by="founder@aerora.test")
    entry = await controls.reserve_send(msg, provider="gmail")

    await controls.mark_ambiguous(entry, error_detail="timeout after dispatch")

    assert entry.dispatch_status == DispatchStatus.AMBIGUOUS
    assert "partner@fund.test" in await controls.sent_recipients()

    msg2 = await _message(session, subject="Retry")
    await controls.approve(msg2, approved_by="founder@aerora.test")
    with pytest.raises(AlreadySentError):
        await controls.reserve_send(msg2, provider="gmail")
