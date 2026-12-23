"""Who may be written to, and what happens when they answer.

The rules are the same for customers and investors. Each side says how its
people, replies and timeline are stored.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import (
    DispatchStatus,
    MessageState,
    SuppressionScope,
    SuppressionSource,
)
from src.config.settings import Settings
from src.core.audit import record
from src.core.enums import WorkPriority
from src.core.identity import Principal
from src.core.work import create_task
from src.database.models import OutreachMessage, SendLedger
from src.database.types import utcnow
from src.outreach.models import CampaignRecipient, RecipientState
from src.outreach.replies import classify_reply
from src.outreach.sending import (
    DRAFT_PROVIDER,
    SEQUENCE_WINDOW_DAYS,
    OutreachGuardError,
    SendControls,
    normalize_address,
)
from src.sales.enums import ActivityKind, LawfulBasis, ReplyClass

SYSTEM = Principal(name="system")
UNSENT = (MessageState.DRAFT, MessageState.APPROVED, MessageState.RESERVED)


class Correspondence:
    """Writing to one kind of person."""

    #: Set by each side. The columns hold the person's id.
    activity: Any
    message_column: Any
    recipient_column: Any
    activity_column: Any

    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings
        self.controls = SendControls(session)

    # -- supplied by each side -------------------------------------------------

    def email_of(self, person: Any) -> str | None:
        raise NotImplementedError

    def log(self, person: Any, kind: ActivityKind, summary: str, **links: Any) -> Any:
        raise NotImplementedError

    def reply_subject(self, person: Any, about: Any) -> dict[str, Any]:
        """Who handles a reply and what it is about, for its task."""
        raise NotImplementedError

    async def engaged(self, about: Any) -> None:
        """An interested reply came in."""

    # -- shared rules ----------------------------------------------------------

    async def check_contactable(self, person: Any) -> str:
        """The address to use, or a refusal saying what is missing."""
        name, email = person.full_name, self.email_of(person)
        if not email:
            raise OutreachGuardError(f"{name} has no email address")
        if person.email_invalid_at:
            raise OutreachGuardError(f"Mail to {email} bounced")
        if person.lawful_basis == LawfulBasis.NONE:
            raise OutreachGuardError(f"No lawful basis is recorded for writing to {name}")
        if person.last_verified_on is None:
            raise OutreachGuardError(f"Verify {name}'s details and record the date first")
        address = normalize_address(email)
        blocked = await self.controls.suppression_for(
            recipient_normalized=address,
            person=person if hasattr(person, "firm_id") else None,
        )
        if blocked:
            raise OutreachGuardError(f"Do not contact: {blocked.reason}")
        return address

    async def has_replied(self, person: Any) -> bool:
        """A real answer since we last wrote, in the period the limits cover.

        An automatic reply does not count, nor does "not now", which invites
        us to come back.
        """
        last_sent = await self.session.scalar(
            select(func.max(SendLedger.completed_at)).where(
                SendLedger.recipient_normalized == normalize_address(self.email_of(person)),
                SendLedger.dispatch_status == DispatchStatus.SENT,
            )
        )
        if last_sent is None:
            return False
        return bool(
            await self.session.scalar(
                select(self.activity.id)
                .where(
                    self.activity_column == person.id,
                    self.activity.kind == ActivityKind.EMAIL_REPLY,
                    self.activity.reply_class.not_in(
                        [ReplyClass.OUT_OF_OFFICE, ReplyClass.NOT_NOW]
                    ),
                    self.activity.occurred_at >= last_sent,
                    self.activity.occurred_at >= utcnow() - timedelta(days=SEQUENCE_WINDOW_DAYS),
                )
                .limit(1)
            )
        )

    async def check_can_write(self, person: Any) -> str:
        """Contactable, not waiting for an answer from us, and nothing unsent."""
        address = await self.check_contactable(person)
        if await self.has_replied(person):
            raise OutreachGuardError(
                f"{person.full_name} has replied, so answer them personally rather than "
                "continuing the sequence"
            )
        unsent = await self.session.scalar(
            select(OutreachMessage.id).where(
                OutreachMessage.recipient_normalized == address,
                OutreachMessage.state.in_(UNSENT),
            )
        )
        if unsent:
            raise OutreachGuardError(f"Message {unsent} to {address} has not gone out yet")
        return address

    async def last_step(self, address: str) -> int:
        last = select(func.max(SendLedger.sequence_step)).where(
            SendLedger.recipient_normalized == address
        )
        return await self.session.scalar(last) or 0

    async def edit(self, message: OutreachMessage, values: dict[str, Any]) -> OutreachMessage:
        """Change a draft. Any approval it had is withdrawn."""
        if message.campaign_recipient_id:
            raise OutreachGuardError("Change the campaign's text instead; this was made from it")
        await self.controls.update_content(message, **values)
        record(self.session, self.by, "message.edited", "outreach_message", message.id)
        return message

    async def approve(self, message: OutreachMessage) -> OutreachMessage:
        if not self.by.verified:
            raise OutreachGuardError("Approving needs a personal account; sign in as yourself")
        if message.campaign_recipient_id:
            raise OutreachGuardError("This belongs to a campaign, which is approved as a whole")
        if "[Summarise" in message.body_text:
            raise OutreachGuardError("Fill in the part in square brackets first")
        await self.controls.approve(message, approved_by=self.by.name)
        record(self.session, self.by, "message.approved", "outreach_message", message.id)
        return message

    async def reserve_for(self, person: Any, message: OutreachMessage) -> SendLedger:
        """Queue an approved message, after checking the person again."""
        address = await self.check_contactable(person)
        if address != message.recipient_normalized:
            raise OutreachGuardError("The contact's address changed after this was written")
        if await self.has_replied(person):
            raise OutreachGuardError(f"{person.full_name} has replied; answer them personally")
        entry = await self.controls.reserve_send(message, provider="gmail")
        record(self.session, self.by, "message.queued", "outreach_message", message.id)
        return entry

    async def leave_draft(self, person: Any, message: OutreachMessage, mailbox: Any) -> SendLedger:
        """Put an approved message in Gmail's Drafts, for a person to send.

        It takes the recipient's place in the ledger, so the same message
        cannot also be queued here.
        """
        address = await self.check_contactable(person)
        if address != message.recipient_normalized:
            raise OutreachGuardError("The contact's address changed after this was written")
        if await self.has_replied(person):
            raise OutreachGuardError(f"{person.full_name} has replied; answer them personally")
        entry = await self.controls.reserve_send(message, provider=DRAFT_PROVIDER)
        entry.provider_message_id = await mailbox.create_draft(
            recipient=message.recipient_address,
            subject=message.subject,
            body_text=message.body_text,
        )
        record(self.session, self.by, "message.left_as_draft", "outreach_message", message.id)
        return entry

    async def settle(self, message: OutreachMessage, sent: bool, note: str) -> SendLedger:
        """A person says whether a message went out: a draft, or an unclear send."""
        entry = await self.session.scalar(
            select(SendLedger).where(SendLedger.message_id == message.id).with_for_update()
        )
        by_hand = entry and (
            entry.provider == DRAFT_PROVIDER and entry.dispatch_status == DispatchStatus.RESERVED
        )
        if not entry or not (by_hand or entry.dispatch_status == DispatchStatus.AMBIGUOUS):
            raise OutreachGuardError("There is nothing to settle for this message")
        if sent:
            await self.controls.mark_dispatched(
                entry, provider_message_id=entry.provider_message_id
            )
        else:
            await self.controls.mark_failed(entry, error_code="not_sent", error_detail=note)
        record(
            self.session,
            self.by,
            "message.settled",
            "outreach_message",
            message.id,
            {"sent": {"to": sent}},
            note,
        )
        return entry

    async def log_reply(
        self,
        person: Any,
        text: str,
        *,
        about: Any = None,
        external_id: str | None = None,
        reply_class: ReplyClass | None = None,
        occurred_at: Any = None,
        **links: Any,
    ) -> Any:
        """Record a reply and do what it calls for. The same reply counts once."""
        if external_id:
            seen = await self.session.scalar(
                select(self.activity).where(self.activity.external_id == external_id)
            )
            if seen:
                return seen
        kind = reply_class or classify_reply(text)
        entry = self.log(
            person,
            ActivityKind.EMAIL_REPLY,
            text[:5000],
            reply_class=kind,
            external_id=external_id,
            occurred_at=occurred_at or utcnow(),
            **links,
        )
        await self.session.flush()
        if kind == ReplyClass.OUT_OF_OFFICE:
            return entry
        await self.cancel_unsent(person, f"Reply received: {kind.value.replace('_', ' ')}", kind)

        email = self.email_of(person)
        if kind == ReplyClass.BOUNCE:
            person.email_invalid_at = utcnow()
        elif kind == ReplyClass.UNSUBSCRIBE and email:
            await self.controls.add_suppression(
                scope=SuppressionScope.EMAIL,
                value=email,
                reason="Asked not to be contacted",
                source=SuppressionSource.UNSUBSCRIBE,
            )
        else:
            days = 90 if kind == ReplyClass.NOT_NOW else 1
            await create_task(
                self.session,
                by=self.by,
                title=f"{person.full_name} replied ({kind.value.replace('_', ' ')})"[:500],
                description=text[:2000],
                kind="reply",
                priority=WorkPriority.HIGH if days == 1 else WorkPriority.LOW,
                due_at=utcnow() + timedelta(days=days),
                dedupe_key=f"reply:{self.activity.__tablename__}:{entry.id}",
                **self.reply_subject(person, about),
            )
        if about is not None and kind in (ReplyClass.POSITIVE, ReplyClass.QUESTION):
            await self.engaged(about)
        await self.session.flush()
        return entry

    async def cancel_unsent(self, person: Any, reason: str, kind: ReplyClass | None = None) -> None:
        """Withdraw anything drafted, approved or queued but not yet sent."""
        messages = await self.session.scalars(
            select(OutreachMessage).where(
                self.message_column == person.id, OutreachMessage.state.in_(UNSENT)
            )
        )
        for message in messages:
            if message.state == MessageState.RESERVED:
                # Locked against the dispatcher; one already claimed is left alone.
                entry = await self.session.scalar(
                    select(SendLedger)
                    .where(
                        SendLedger.message_id == message.id,
                        SendLedger.dispatch_status == DispatchStatus.RESERVED,
                    )
                    .with_for_update()
                )
                if entry is None:
                    continue
                await self.controls.mark_failed(entry, error_code="cancelled", error_detail=reason)
            message.state = MessageState.CANCELLED
        stopped = kind in (None, ReplyClass.BOUNCE, ReplyClass.UNSUBSCRIBE)
        running = [RecipientState.READY, RecipientState.ACTIVE]
        if kind:
            running.append(RecipientState.FINISHED)  # A late answer still counts.
        await self.session.execute(
            update(CampaignRecipient)
            .where(
                self.recipient_column == person.id,
                CampaignRecipient.state.in_(running),
            )
            .values(
                state=RecipientState.STOPPED if stopped else RecipientState.REPLIED,
                stopped_reason=reason,
            )
        )


async def opt_out(session: AsyncSession, address: str, settings: Settings) -> None:
    """Suppress an address that used its unsubscribe link, everywhere at once."""
    from src.database.models import InvestorPerson
    from src.investors.outreach import InvestorOutreach
    from src.sales.models import SalesContact
    from src.sales.outreach import SalesOutreach

    address = normalize_address(address)
    await SendControls(session).add_suppression(
        scope=SuppressionScope.EMAIL,
        value=address,
        reason="Used the unsubscribe link",
        source=SuppressionSource.UNSUBSCRIBE,
    )
    for model, column, side in (
        (SalesContact, SalesContact.email, SalesOutreach),
        (InvestorPerson, InvestorPerson.work_email, InvestorOutreach),
    ):
        for person in await session.scalars(select(model).where(func.lower(column) == address)):
            await side(session, SYSTEM, settings).cancel_unsent(
                person, "Used the unsubscribe link", ReplyClass.UNSUBSCRIBE
            )
    record(session, SYSTEM, "contact.opted_out", "suppression", "email")
