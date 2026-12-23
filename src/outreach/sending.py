"""Outreach approval and send controls.

Ported from outreachr @ 203b66ad (Apache-2.0),
``packages/core/src/migrations.ts``. Upstream enforces these rules with SQLite
triggers; PostgreSQL is the target here and SQLAlchemy sessions span statements,
so the same invariants are reimplemented as explicit service operations. The
rules are unchanged:

1. **Approval binds to content.** An approval records a SHA-256 of the exact
   recipient, subject, body and attachments it authorised.
2. **Editing revokes.** Changing any of those fields revokes the active
   approval and returns the message to draft. Consent does not carry over to
   different wording.
3. **Send requires a live, matching approval.** The stored hash must equal the
   current content hash, the approval must be active, and it must not have
   expired.
4. **Suppressed recipients are never sent to.** Global, email, domain, person
   and firm scopes are all checked.
5. **At most one send per recipient.** A ledger row is written *before* any
   provider call, and the unique constraint on the normalised recipient makes a
   second send impossible even if a dispatch crashes midway.

Nothing in this module calls an email provider. Reservation and dispatch are
separate so a crash between them cannot duplicate a send.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import (
    ApprovalStatus,
    DispatchStatus,
    MessageState,
    SuppressionScope,
)
from src.database.models import (
    InvestorPerson,
    OutreachApproval,
    OutreachMessage,
    SendLedger,
    Suppression,
)
from src.utils.logging import get_logger

logger = get_logger(__name__)

#: Follow-ups. A recipient hears from us at most this many times, this far apart.
MAX_SEQUENCE_STEPS = 4
MIN_DAYS_BETWEEN_STEPS = 4
#: The limit counts what they were sent in this many days, so someone can be
#: approached again much later.
SEQUENCE_WINDOW_DAYS = 180

#: Placed in the owner's Gmail drafts, to be sent by hand.
DRAFT_PROVIDER = "gmail_draft"

WORKDAY_HOURS = range(9, 18)

__all__ = [
    "AlreadySentError",
    "ApprovalRequiredError",
    "OutreachGuardError",
    "SendControls",
    "SuppressedRecipientError",
    "TooSoonError",
    "content_hash",
    "normalize_address",
]


class OutreachGuardError(RuntimeError):
    """Base class for refusals to send."""


class ApprovalRequiredError(OutreachGuardError):
    """No live approval matches the message's current content."""


class SuppressedRecipientError(OutreachGuardError):
    """The recipient is on the suppression list."""


class TooSoonError(OutreachGuardError):
    """A follow-up that breaks the frequency rules."""


class AlreadySentError(OutreachGuardError):
    """A send has already been reserved for this message or recipient."""


def normalize_address(address: str) -> str:
    """Normalise an email address for comparison and suppression matching.

    Lowercased and trimmed. Deliberately does not strip subaddress tags or dots:
    treating ``a.b+x@gmail.com`` as ``ab@gmail.com`` would be provider-specific
    guesswork, and over-matching here silently blocks legitimate recipients.
    """
    return address.strip().lower()


def content_hash(
    *,
    recipient_normalized: str,
    subject: str,
    body_text: str,
    attachments: Any = None,
) -> str:
    """Return the SHA-256 that an approval is bound to.

    Every field that changes what the recipient receives is included. Attachments
    are serialised with sorted keys so an equivalent structure always hashes
    identically.
    """
    payload = json.dumps(
        {
            "recipient": recipient_normalized,
            "subject": subject,
            "body": body_text,
            "attachments": attachments or {},
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def message_content_hash(message: OutreachMessage) -> str:
    """Content hash of a message as it currently stands."""
    return content_hash(
        recipient_normalized=message.recipient_normalized,
        subject=message.subject,
        body_text=message.body_text,
        attachments=message.attachments,
    )


def _utcnow() -> datetime:
    """Naive UTC, matching the DateTime columns used across the schema."""
    return datetime.now(UTC).replace(tzinfo=None)


def in_working_hours(timezone: str, now: datetime | None = None) -> bool:
    """Whether mail may go out now. Mail at 03:00 reads as automated."""
    local = (now or datetime.now(UTC)).astimezone(ZoneInfo(timezone))
    return local.weekday() < 5 and local.hour in WORKDAY_HOURS


class SendControls:
    """Approval, suppression and send-once enforcement for outreach."""

    def __init__(self, session: AsyncSession):
        self.session = session

    # -- drafting --------------------------------------------------------

    async def update_content(
        self,
        message: OutreachMessage,
        *,
        subject: str | None = None,
        body_text: str | None = None,
        recipient_address: str | None = None,
        attachments: Any = None,
    ) -> OutreachMessage:
        """Edit a message, revoking any approval it already had.

        This is the only supported way to change message content. Writing to the
        attributes directly would leave a stale approval pointing at text the
        reviewer never saw.
        """
        if message.state in (MessageState.RESERVED, MessageState.SENT):
            raise OutreachGuardError(
                f"Message {message.id} is {message.state} and can no longer be edited"
            )

        before = message_content_hash(message)

        if subject is not None:
            message.subject = subject
        if body_text is not None:
            message.body_text = body_text
        if recipient_address is not None:
            message.recipient_address = recipient_address
            message.recipient_normalized = normalize_address(recipient_address)
        if attachments is not None:
            message.attachments = attachments

        if message_content_hash(message) == before:
            return message

        revoked = await self._revoke_active_approvals(message, reason="content changed")
        if message.state == MessageState.APPROVED:
            message.state = MessageState.DRAFT

        await self.session.flush()
        logger.info(
            "Message content changed",
            message_id=message.id,
            approvals_revoked=revoked,
        )
        return message

    async def _revoke_active_approvals(self, message: OutreachMessage, *, reason: str) -> int:
        result = await self.session.execute(
            select(OutreachApproval).where(
                OutreachApproval.message_id == message.id,
                OutreachApproval.status == ApprovalStatus.ACTIVE,
            )
        )
        approvals = result.scalars().all()
        for approval in approvals:
            approval.status = ApprovalStatus.REVOKED
            approval.revoked_at = _utcnow()
        if approvals:
            logger.info(
                "Approvals revoked", message_id=message.id, count=len(approvals), reason=reason
            )
        return len(approvals)

    # -- approval --------------------------------------------------------

    async def approve(
        self,
        message: OutreachMessage,
        *,
        approved_by: str,
        expires_at: datetime | None = None,
    ) -> OutreachApproval:
        """Approve a message for sending, binding consent to its exact content.

        Any previously active approval is revoked first, so there is never more
        than one live approval per message.
        """
        if message.state in (MessageState.RESERVED, MessageState.SENT):
            raise OutreachGuardError(f"Message {message.id} is already {message.state}")
        if message.state == MessageState.CANCELLED:
            raise OutreachGuardError(f"Message {message.id} is cancelled")

        await self._revoke_active_approvals(message, reason="superseded by new approval")

        approval = OutreachApproval(
            message_id=message.id,
            content_sha256=message_content_hash(message),
            approved_by=approved_by,
            approved_at=_utcnow(),
            expires_at=expires_at,
            status=ApprovalStatus.ACTIVE,
        )
        self.session.add(approval)
        message.state = MessageState.APPROVED
        await self.session.flush()

        logger.info(
            "Message approved",
            message_id=message.id,
            approved_by=approved_by,
            hash=approval.content_sha256[:12],
        )
        return approval

    async def live_approval(self, message: OutreachMessage) -> OutreachApproval | None:
        """Return the approval authorising this message's current content.

        Returns ``None`` when there is no active approval, when it has expired,
        or when the content has changed since approval.
        """
        result = await self.session.execute(
            select(OutreachApproval).where(
                OutreachApproval.message_id == message.id,
                OutreachApproval.status == ApprovalStatus.ACTIVE,
            )
        )
        now = _utcnow()
        current = message_content_hash(message)
        for approval in result.scalars().all():
            if approval.is_live(now=now) and approval.content_sha256 == current:
                return approval
        return None

    # -- suppression -----------------------------------------------------

    async def suppression_for(
        self, *, recipient_normalized: str, person: InvestorPerson | None = None
    ) -> Suppression | None:
        """Return the suppression blocking this recipient, if any.

        Checks every scope upstream checks: global, exact email, email domain,
        person and firm.
        """
        domain = recipient_normalized.partition("@")[2]

        result = await self.session.execute(select(Suppression).where(Suppression.active.is_(True)))
        for suppression in result.scalars().all():
            scope = suppression.scope
            value = suppression.normalized_value

            if scope == SuppressionScope.GLOBAL:
                return suppression
            if scope == SuppressionScope.EMAIL and value == recipient_normalized:
                return suppression
            if scope == SuppressionScope.DOMAIN and domain and value == domain:
                return suppression
            if scope == SuppressionScope.PERSON and person is not None and value == str(person.id):
                return suppression
            if (
                scope == SuppressionScope.FIRM
                and person is not None
                and person.firm_id is not None
                and value == str(person.firm_id)
            ):
                return suppression
        return None

    async def add_suppression(
        self,
        *,
        scope: SuppressionScope,
        value: str,
        reason: str,
        source,
    ) -> Suppression:
        """Add a do-not-contact entry, or reactivate an existing one."""
        normalized = (
            normalize_address(value)
            if scope
            in (
                SuppressionScope.EMAIL,
                SuppressionScope.DOMAIN,
            )
            else value.strip()
        )

        existing = await self.session.execute(
            select(Suppression).where(
                Suppression.scope == scope,
                Suppression.normalized_value == normalized,
            )
        )
        suppression = existing.scalar_one_or_none()
        if suppression is not None:
            suppression.active = True
            suppression.reason = reason
            await self.session.flush()
            return suppression

        suppression = Suppression(
            scope=scope,
            value=value,
            normalized_value=normalized,
            reason=reason,
            source=source,
            active=True,
        )
        self.session.add(suppression)
        await self.session.flush()
        return suppression

    # -- sending ---------------------------------------------------------

    async def reserve_send(self, message: OutreachMessage, *, provider: str) -> SendLedger:
        """Reserve a send, after checking every guard.

        Writes the ledger row **before** any provider call. If dispatch then
        crashes, the reservation already exists and the unique constraint on the
        recipient prevents a second attempt from becoming a second send.

        Raises:
            ApprovalRequiredError: No live approval matches the current content.
            SuppressedRecipientError: The recipient is suppressed.
            AlreadySentError: This message or recipient already has a ledger row.
        """
        approval = await self.live_approval(message)
        if approval is None:
            raise ApprovalRequiredError(
                f"Message {message.id} has no live approval matching its current "
                f"content. It must be reviewed and approved as it now reads."
            )

        person = None
        if message.recipient_person_id is not None:
            person = await self.session.get(InvestorPerson, message.recipient_person_id)

        suppression = await self.suppression_for(
            recipient_normalized=message.recipient_normalized, person=person
        )
        if suppression is not None:
            raise SuppressedRecipientError(
                f"Recipient is suppressed ({suppression.scope}): {suppression.reason}"
            )

        existing = await self.session.execute(
            select(SendLedger).where(
                (SendLedger.message_id == message.id)
                | (SendLedger.recipient_normalized == message.recipient_normalized)
            )
        )
        step = message.sequence_step or 1
        earlier = list(existing.scalars().all())
        if any(e.message_id == message.id or e.sequence_step >= step for e in earlier):
            raise AlreadySentError(
                f"A send has already been reserved for {message.recipient_normalized}"
            )
        self._check_follow_up(step, earlier, message.is_reply)

        entry = SendLedger(
            message_id=message.id,
            approval_id=approval.id,
            approval_sha256=approval.content_sha256,
            recipient_person_id=message.recipient_person_id,
            recipient_address=message.recipient_address,
            recipient_normalized=message.recipient_normalized,
            sequence_step=step,
            provider=provider,
            dispatch_status=DispatchStatus.RESERVED,
            reserved_at=_utcnow(),
        )
        self.session.add(entry)

        approval.status = ApprovalStatus.USED
        message.state = MessageState.RESERVED
        await self.session.flush()

        logger.info(
            "Send reserved",
            message_id=message.id,
            ledger_id=entry.id,
            provider=provider,
        )
        return entry

    @staticmethod
    def _check_follow_up(step: int, earlier: Sequence[SendLedger], is_reply: bool = False) -> None:
        """Allow a follow-up only when every earlier step is settled, and with a gap.

        An ambiguous step blocks the sequence: until a person settles whether
        it arrived, a follow-up might be referring to nothing. A step that
        certainly never left is passed over.
        """
        if step == 1:
            return
        settled = (DispatchStatus.SENT, DispatchStatus.FAILED_PRE_DISPATCH)
        if not earlier or any(e.dispatch_status not in settled for e in earlier):
            raise TooSoonError("An earlier message has not been confirmed as sent")
        sent = [e for e in earlier if e.dispatch_status == DispatchStatus.SENT]
        if not sent or is_reply:
            return
        since = _utcnow() - timedelta(days=SEQUENCE_WINDOW_DAYS)
        if sum((e.completed_at or e.reserved_at) >= since for e in sent) >= MAX_SEQUENCE_STEPS:
            raise TooSoonError(
                f"No more than {MAX_SEQUENCE_STEPS} messages to one recipient "
                f"in {SEQUENCE_WINDOW_DAYS} days"
            )
        latest = max(e.completed_at or e.reserved_at for e in sent)
        earliest = latest + timedelta(days=MIN_DAYS_BETWEEN_STEPS)
        if _utcnow() < earliest:
            raise TooSoonError(f"The next message can go no sooner than {earliest:%Y-%m-%d}")

    async def mark_dispatched(
        self,
        entry: SendLedger,
        *,
        provider_message_id: str | None,
        thread_id: str | None = None,
        rfc_message_id: str | None = None,
    ) -> SendLedger:
        """Record a confirmed send."""
        entry.thread_id = thread_id
        entry.rfc_message_id = rfc_message_id
        entry.dispatch_status = DispatchStatus.SENT
        entry.provider_message_id = provider_message_id
        entry.completed_at = _utcnow()

        message = await self.session.get(OutreachMessage, entry.message_id)
        if message is not None:
            message.state = MessageState.SENT
        await self.session.flush()
        return entry

    async def mark_failed(
        self, entry: SendLedger, *, error_code: str, error_detail: str | None = None
    ) -> SendLedger:
        """Record a failure that occurred before anything was dispatched.

        Use only when it is certain nothing reached the provider. If the outcome
        is unknown, use :meth:`mark_ambiguous` instead; marking an unconfirmed
        send as failed invites a duplicate.
        """
        entry.dispatch_status = DispatchStatus.FAILED_PRE_DISPATCH
        entry.error_code = error_code
        entry.error_detail = error_detail
        entry.completed_at = _utcnow()

        message = await self.session.get(OutreachMessage, entry.message_id)
        if message is not None:
            message.state = MessageState.FAILED_SAFE
        await self.session.flush()
        return entry

    async def mark_ambiguous(
        self, entry: SendLedger, *, error_detail: str | None = None
    ) -> SendLedger:
        """Record a dispatch whose outcome could not be confirmed.

        The ledger row stays in place, so the recipient can never be retried.
        Resolving an ambiguous send is a human task.
        """
        entry.dispatch_status = DispatchStatus.AMBIGUOUS
        entry.error_detail = error_detail
        entry.completed_at = _utcnow()
        await self.session.flush()

        logger.warning(
            "Send outcome ambiguous; recipient will not be retried",
            ledger_id=entry.id,
            recipient=entry.recipient_normalized,
        )
        return entry

    async def sent_recipients(self) -> Sequence[str]:
        """Every recipient that already has a ledger row."""
        result = await self.session.execute(select(SendLedger.recipient_normalized))
        return [row[0] for row in result.all()]
