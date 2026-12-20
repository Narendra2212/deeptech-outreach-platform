"""Tests for the Gmail client and the outreach dispatcher.

No test contacts Gmail. The provider is stubbed, and the behaviour under test is
what the platform does around it — in particular, that an unconfirmed send is
never retried.
"""

import base64
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.constants import DispatchStatus, MessageState
from src.database.connection import Base
from src.database.models import OutreachMessage, SendLedger
from src.integrations.gmail import (
    DispatchReport,
    GmailAuthError,
    GmailCredentials,
    GmailSendError,
    GmailTransientError,
    OutreachDispatcher,
    SendReceipt,
    build_mime_message,
)
from src.integrations.gmail.client import REQUIRED_SCOPE
from src.outreach.sending import SendControls, normalize_address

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


class StubSender:
    """Records calls and returns or raises as configured."""

    def __init__(self, *, raises: Exception | None = None, message_id: str = "gmail-1"):
        self.raises = raises
        self.message_id = message_id
        self.calls: list[dict] = []

    async def send(self, *, recipient, subject, body_text, reply_to=None):
        self.calls.append(
            {"recipient": recipient, "subject": subject, "body_text": body_text}
        )
        if self.raises:
            raise self.raises
        return SendReceipt(provider_message_id=self.message_id)


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=TABLES)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


async def _reserved(session, address="partner@fund.test", subject="Seed round"):
    """Create an approved, reserved message ready for dispatch."""
    controls = SendControls(session)
    message = OutreachMessage(
        recipient_address=address,
        recipient_normalized=normalize_address(address),
        subject=subject,
        body_text="Hello, we are raising.",
        state=MessageState.DRAFT,
    )
    session.add(message)
    await session.flush()
    await controls.approve(message, approved_by="founder@aerora.test")
    entry = await controls.reserve_send(message, provider="gmail")
    return message, entry


# --------------------------------------------------------------------------
# MIME construction
# --------------------------------------------------------------------------


def test_mime_message_is_base64url_and_round_trips():
    raw = build_mime_message(
        sender="founder@aerora.test",
        recipient="partner@fund.test",
        subject="Seed round",
        body_text="Hello.",
    )

    decoded = base64.urlsafe_b64decode(raw).decode()
    assert "From: founder@aerora.test" in decoded
    assert "To: partner@fund.test" in decoded
    assert "Subject: Seed round" in decoded
    assert "Hello." in decoded


def test_mime_message_supports_reply_to():
    raw = build_mime_message(
        sender="a@b.test", recipient="c@d.test", subject="s",
        body_text="b", reply_to="reply@aerora.test",
    )
    assert "Reply-To: reply@aerora.test" in base64.urlsafe_b64decode(raw).decode()


def test_scope_is_send_only():
    """A leaked token must not be able to read the mailbox."""
    assert REQUIRED_SCOPE.endswith("gmail.send")


def test_credentials_report_what_is_missing(monkeypatch):
    """Failing here beats discovering it mid-dispatch with a reserved row."""
    monkeypatch.setattr(
        "src.config.settings.get_settings",
        lambda: type(
            "S",
            (),
            {
                "gmail_client_id": "id",
                "gmail_client_secret": None,
                "gmail_refresh_token": None,
                "gmail_sender_address": "a@b.test",
            },
        )(),
    )

    with pytest.raises(GmailAuthError, match="gmail_client_secret"):
        GmailCredentials.from_settings()


# --------------------------------------------------------------------------
# Dispatch: the happy path
# --------------------------------------------------------------------------


async def test_dispatch_marks_sent_and_records_the_provider_id(session):
    message, entry = await _reserved(session)
    sender = StubSender(message_id="gmail-abc")

    outcome = await OutreachDispatcher(session, sender).dispatch_one(entry)

    assert outcome.status == DispatchStatus.SENT
    assert outcome.provider_message_id == "gmail-abc"
    assert entry.provider_message_id == "gmail-abc"
    assert message.state == MessageState.SENT
    assert len(sender.calls) == 1
    assert sender.calls[0]["recipient"] == "partner@fund.test"


async def test_only_reserved_rows_are_picked_up(session):
    _, entry = await _reserved(session)
    dispatcher = OutreachDispatcher(session, StubSender())

    assert [e.id for e in await dispatcher.pending()] == [entry.id]

    await dispatcher.dispatch_one(entry)

    # Once sent, it must not be picked up again.
    assert await dispatcher.pending() == []


async def test_dispatching_a_non_reserved_row_is_rejected(session):
    _, entry = await _reserved(session)
    dispatcher = OutreachDispatcher(session, StubSender())
    await dispatcher.dispatch_one(entry)

    with pytest.raises(ValueError, match="not reserved"):
        await dispatcher.dispatch_one(entry)


# --------------------------------------------------------------------------
# Dispatch: the ambiguous case
# --------------------------------------------------------------------------


async def test_transient_error_is_ambiguous_not_failed(session):
    """The single most important behaviour in this module."""
    _, entry = await _reserved(session)
    sender = StubSender(raises=GmailTransientError("timed out"))

    outcome = await OutreachDispatcher(session, sender).dispatch_one(entry)

    assert outcome.status == DispatchStatus.AMBIGUOUS
    assert outcome.needs_human_review is True
    assert entry.dispatch_status == DispatchStatus.AMBIGUOUS


async def test_ambiguous_send_blocks_any_retry_to_that_recipient(session):
    """An unconfirmed send must never become a duplicate."""
    from src.outreach.sending import AlreadySentError

    _, entry = await _reserved(session)
    await OutreachDispatcher(
        session, StubSender(raises=GmailTransientError("timeout"))
    ).dispatch_one(entry)

    controls = SendControls(session)
    retry = OutreachMessage(
        recipient_address="partner@fund.test",
        recipient_normalized="partner@fund.test",
        subject="Retry",
        body_text="Trying again.",
        state=MessageState.DRAFT,
    )
    session.add(retry)
    await session.flush()
    await controls.approve(retry, approved_by="founder@aerora.test")

    with pytest.raises(AlreadySentError):
        await controls.reserve_send(retry, provider="gmail")


async def test_unexpected_error_is_treated_as_ambiguous(session):
    """After DISPATCHING, an unknown error cannot be assumed harmless."""
    _, entry = await _reserved(session)
    sender = StubSender(raises=RuntimeError("socket exploded"))

    outcome = await OutreachDispatcher(session, sender).dispatch_one(entry)

    assert outcome.status == DispatchStatus.AMBIGUOUS


# --------------------------------------------------------------------------
# Dispatch: clean failures
# --------------------------------------------------------------------------


async def test_rejected_message_fails_safe(session):
    message, entry = await _reserved(session)
    sender = StubSender(raises=GmailSendError("invalid recipient"))

    outcome = await OutreachDispatcher(session, sender).dispatch_one(entry)

    assert outcome.status == DispatchStatus.FAILED_PRE_DISPATCH
    assert message.state == MessageState.FAILED_SAFE


async def test_content_changed_after_reservation_is_refused(session):
    """Last check before the message becomes irreversible."""
    message, entry = await _reserved(session)
    # Bypass SendControls to simulate a direct write by some other path.
    message.body_text = "Something the reviewer never saw."
    await session.flush()

    sender = StubSender()
    outcome = await OutreachDispatcher(session, sender).dispatch_one(entry)

    assert outcome.status == DispatchStatus.FAILED_PRE_DISPATCH
    assert outcome.error == "content_changed"
    assert sender.calls == []


async def test_missing_message_row_fails_without_sending(session):
    message, entry = await _reserved(session)
    await session.delete(message)
    await session.flush()

    sender = StubSender()
    outcome = await OutreachDispatcher(session, sender).dispatch_one(entry)

    assert outcome.status == DispatchStatus.FAILED_PRE_DISPATCH
    assert sender.calls == []


# --------------------------------------------------------------------------
# Runs
# --------------------------------------------------------------------------


async def test_run_reports_counts(session):
    await _reserved(session, address="a@fund.test")
    await _reserved(session, address="b@fund.test")

    report = await OutreachDispatcher(session, StubSender()).run()

    assert report.sent == 2
    assert report.failed == 0
    assert report.ambiguous == ()


async def test_run_halts_on_auth_failure(session):
    """Every remaining send would fail identically; keep their reservations."""
    await _reserved(session, address="a@fund.test")
    await _reserved(session, address="b@fund.test")

    sender = StubSender(raises=GmailAuthError("refresh token revoked"))
    report = await OutreachDispatcher(session, sender).run()

    assert len(report.outcomes) == 1
    assert len(sender.calls) == 1


async def test_empty_run_is_clean(session):
    report = await OutreachDispatcher(session, StubSender()).run()

    assert report.outcomes == ()
    assert report.sent == 0


async def test_report_surfaces_ambiguous_sends_for_review(session):
    await _reserved(session, address="a@fund.test")
    sender = StubSender(raises=GmailTransientError("gateway timeout"))

    report = await OutreachDispatcher(session, sender).run()

    assert len(report.ambiguous) == 1
    assert report.ambiguous[0].needs_human_review is True
