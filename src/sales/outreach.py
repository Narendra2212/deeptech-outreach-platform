"""Writing to customers: drafts, follow-ups, replies and opting out.

Sending goes through the same approval, suppression list, ledger and dispatcher
as investor outreach. This module decides who may be written to and what the
draft says.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import timedelta
from enum import StrEnum

from sqlalchemy import func, select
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
from src.core.models import WorkItem
from src.core.work import create_task
from src.database.models import OutreachMessage, SendLedger
from src.database.types import utcnow
from src.outreach.sending import SendControls, normalize_address
from src.sales.enums import ActivityKind, LawfulBasis, LeadStage, ReplyClass
from src.sales.errors import SalesError
from src.sales.models import Product, SalesActivity, SalesContact, SalesLead
from src.sales.pipeline import Pipeline

SYSTEM = Principal(name="system")


class Purpose(StrEnum):
    INTRODUCTION = "introduction"
    MEETING_REQUEST = "meeting_request"
    TENDER_ENQUIRY = "tender_enquiry"
    DISTRIBUTOR = "distributor"
    POST_MEETING = "post_meeting"
    FOLLOW_UP = "follow_up"
    REACTIVATION = "reactivation"


_OPENING = {
    Purpose.INTRODUCTION: (
        "{company} and {account}",
        "I am writing about {topic}. {company} develops industrial drones, and I would like to "
        "learn whether this is work {account} is looking at.",
    ),
    Purpose.MEETING_REQUEST: (
        "Request for a short call: {topic}",
        "Would you have 20 minutes in the next two weeks to talk about {topic}? I would like to "
        "understand how {account} does this today before suggesting anything.",
    ),
    Purpose.TENDER_ENQUIRY: (
        "Tender and vendor registration enquiry: {company}",
        "Could you tell me how {account} announces tenders for {topic}, and how a company "
        "registers as a vendor?",
    ),
    Purpose.DISTRIBUTOR: (
        "Working with {account} on industrial drones",
        "{company} is looking for partners who know their local customers well. Would {account} "
        "be open to discussing distribution or integration?",
    ),
    Purpose.POST_MEETING: (
        "Following our conversation: {topic}",
        "Thank you for your time. [Summarise what was agreed and the next step before sending.]",
    ),
    Purpose.FOLLOW_UP: (
        "Re: {topic}",
        "I wrote recently about {topic} and wanted to check whether it is relevant to you. If "
        "someone else at {account} looks after this, I would be grateful for a pointer.",
    ),
    Purpose.REACTIVATION: (
        "Is {topic} still of interest?",
        "We were in touch earlier about {topic}. Has anything changed at {account} that would "
        "make it worth picking up again?",
    ),
}


# -- replies -----------------------------------------------------------------

_REPLY_RULES: list[tuple[ReplyClass, str]] = [
    (
        ReplyClass.BOUNCE,
        r"delivery status notification|undeliverable|address not found|"
        r"mailer-daemon|user unknown|recipient address rejected|550[ -]5\.1\.1",
    ),
    (
        ReplyClass.UNSUBSCRIBE,
        r"unsubscribe|opt[- ]?out|remove me|take me off|"
        r"stop (emailing|contacting|writing|messag)|do not (contact|email|write)|"
        r"don'?t (contact|email|write)|^\s*stop\W*$",
    ),
    (
        ReplyClass.OUT_OF_OFFICE,
        r"out of (the )?office|automatic reply|auto[- ]?reply|on (annual )?leave|"
        r"away from (my|the) (desk|office)",
    ),
    (
        ReplyClass.WRONG_PERSON,
        r"not the right person|wrong person|no longer (work|with)|"
        r"left the (company|organi[sz]ation)|please contact|reach out to my colleague",
    ),
    (
        ReplyClass.NEGATIVE,
        r"not interested|no interest|no thank|we('ll| will) pass|not relevant|not a fit",
    ),
    (
        ReplyClass.NOT_NOW,
        r"not (right )?now|next (quarter|year|financial year)|later this year|"
        r"get back to (you|us) (in|after)|no budget (this|at)",
    ),
    (
        ReplyClass.POSITIVE,
        r"\binterested\b|sounds good|let'?s (talk|meet|schedule|discuss)|happy to (talk|meet)|"
        r"send (me |us )?(a |the |your )?(quote|quotation|proposal|brochure|details)|"
        r"schedule a (call|meeting|demo)|share (a |the |your )?(quote|quotation|proposal|details)",
    ),
    (ReplyClass.QUESTION, r"\?"),
]
_QUOTED_RE = re.compile(r"^(>.*|On .{5,200} wrote:.*|-{2,} ?Original Message.*)$", re.M | re.I)


def classify_reply(text: str) -> ReplyClass:
    """Classify a reply by fixed rules, ignoring the quoted original.

    Order matters: a bounce quotes our message, and an opt-out always beats an
    otherwise friendly tone. Unclear is an answer, and a person reads it.
    """
    match = _QUOTED_RE.search(text)
    own = text[: match.start()] if match and match.start() > 0 else text
    for kind, pattern in _REPLY_RULES:
        if re.search(pattern, own, re.IGNORECASE | re.MULTILINE):
            return kind
    return ReplyClass.UNCLEAR


# -- opting out ----------------------------------------------------------------


def _signature(address: str, settings: Settings) -> str:
    message = f"unsubscribe:{address}".encode()
    return hmac.new(settings.secret_key.encode(), message, hashlib.sha256).hexdigest()


def unsubscribe_token(address: str, settings: Settings) -> str:
    """A link token carrying the address and proof that we issued it."""
    address = normalize_address(address)
    return f"{address.encode().hex()}.{_signature(address, settings)}"


def address_from_token(token: str, settings: Settings) -> str | None:
    encoded, _, signature = token.partition(".")
    try:
        address = bytes.fromhex(encoded).decode()
    except ValueError:
        return None
    expected = _signature(address, settings)
    return address if hmac.compare_digest(signature.encode(), expected.encode()) else None


def footer(address: str, settings: Settings) -> str:
    lines = ["If you would rather not hear from me, reply STOP and I will not write again."]
    # A default signing key would let anyone forge an opt-out for anyone.
    if settings.public_base_url and settings.secret_key != "change-me":
        base = settings.public_base_url.rstrip("/")
        token = unsubscribe_token(address, settings)
        lines.append(f"Or opt out here: {base}/api/public/unsubscribe?token={token}")
    return "\n".join(lines)


class SalesOutreach:
    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings
        self.controls = SendControls(session)
        self.pipeline = Pipeline(session, by)

    async def _check_contactable(self, contact: SalesContact) -> str:
        if not contact.email:
            raise SalesError(f"{contact.full_name} has no email address")
        if contact.email_invalid_at:
            raise SalesError(f"Mail to {contact.email} bounced")
        if contact.lawful_basis == LawfulBasis.NONE:
            raise SalesError(f"No lawful basis is recorded for writing to {contact.full_name}")
        if contact.last_verified_on is None:
            raise SalesError(f"Verify {contact.full_name}'s details and record the date first")
        blocked = await self.controls.suppression_for(
            recipient_normalized=normalize_address(contact.email)
        )
        if blocked:
            raise SalesError(f"Do not contact: {blocked.reason}")
        return normalize_address(contact.email)

    async def compose(
        self, contact: SalesContact, lead: SalesLead, purpose: Purpose, sender: str
    ) -> tuple[str, str]:
        """Subject and body from a fixed template and recorded facts only."""
        account = lead.account.name
        subject, opening = _OPENING[purpose]
        words = {
            "company": self.settings.company_name,
            "account": account,
            "topic": (lead.use_case or lead.title).strip().rstrip("."),
        }
        parts = [f"Dear {contact.full_name},", opening.format(**words)]
        if purpose in (Purpose.INTRODUCTION, Purpose.DISTRIBUTOR):
            products = await self.session.scalars(select(Product).where(Product.is_active))
            claims = [c.statement for p in products for c in p.claims if c.verified_at]
            if claims:
                parts.append("\n".join(f"- {c}" for c in claims[:3]))
        parts.append(f"Regards,\n{sender}\n{self.settings.company_name}")
        parts.append(footer(contact.email, self.settings))
        return subject.format(**words)[:500], "\n\n".join(parts)

    async def draft(
        self, contact: SalesContact, lead: SalesLead, purpose: Purpose, *, sender: str
    ) -> OutreachMessage:
        """Draft a message. Nothing is sent until it is approved and reserved."""
        if contact.account_id != lead.account_id:
            raise SalesError("That contact belongs to a different account")
        address = await self._check_contactable(contact)
        if await self._has_replied(contact):
            raise SalesError(
                f"{contact.full_name} has replied, so answer them personally rather than "
                "continuing the sequence"
            )
        unsent = await self.session.scalar(
            select(OutreachMessage.id).where(
                OutreachMessage.recipient_normalized == address,
                OutreachMessage.state.in_(
                    [MessageState.DRAFT, MessageState.APPROVED, MessageState.RESERVED]
                ),
            )
        )
        if unsent:
            raise SalesError(f"Message {unsent} to {address} has not gone out yet")
        last = await self.session.scalar(
            select(func.max(SendLedger.sequence_step)).where(
                SendLedger.recipient_normalized == address
            )
        )
        subject, body = await self.compose(contact, lead, purpose, sender)
        message = OutreachMessage(
            sales_contact_id=contact.id,
            sales_lead_id=lead.id,
            sequence_step=(last or 0) + 1,
            recipient_address=contact.email,
            recipient_normalized=address,
            subject=subject,
            body_text=body,
        )
        self.session.add(message)
        await self.session.flush()
        record(self.session, self.by, "message.drafted", "outreach_message", message.id)
        return message

    async def approve(self, message: OutreachMessage) -> OutreachMessage:
        if not self.by.verified:
            raise SalesError("Approving needs a personal account; sign in as yourself")
        if "[Summarise" in message.body_text:
            raise SalesError("Fill in the part in square brackets first")
        await self.controls.approve(message, approved_by=self.by.name)
        record(self.session, self.by, "message.approved", "outreach_message", message.id)
        return message

    async def reserve(self, message: OutreachMessage) -> SendLedger:
        """Queue an approved message for the dispatcher."""
        contact = await self.session.get(SalesContact, message.sales_contact_id)
        address = await self._check_contactable(contact)
        if address != message.recipient_normalized:
            raise SalesError("The contact's address changed after this was written")
        if await self._has_replied(contact):
            raise SalesError(f"{contact.full_name} has replied; answer them personally")
        entry = await self.controls.reserve_send(message, provider="gmail")
        record(self.session, self.by, "message.queued", "outreach_message", message.id)
        return entry

    async def queue_linkedin(self, contact: SalesContact, lead: SalesLead, sender: str) -> WorkItem:
        """A task for a person to do by hand. Nothing here automates LinkedIn."""
        if not contact.linkedin_url:
            raise SalesError(f"{contact.full_name} has no LinkedIn page recorded")
        if contact.account_id != lead.account_id:
            raise SalesError("That contact belongs to a different account")
        _, opening = _OPENING[Purpose.MEETING_REQUEST]
        text = opening.format(
            company=self.settings.company_name,
            account=lead.account.name,
            topic=lead.use_case or lead.title,
        )
        return await create_task(
            self.session,
            by=self.by,
            title=f"LinkedIn message to {contact.full_name}, {lead.account.name}",
            description=f"{contact.linkedin_url}\n\nSuggested text:\n{text}\n\n{sender}",
            kind="linkedin",
            assignee_id=lead.owner_id or self.by.user_id,
            subject_type="sales_lead",
            subject_id=str(lead.id),
            acceptance_criteria="Sent by hand; note the date and any reply.",
            dedupe_key=f"linkedin:{contact.id}:{lead.id}",
        )

    async def _has_replied(self, contact: SalesContact) -> bool:
        """Any real answer since we last wrote. An auto-reply does not count."""
        last_sent = await self.session.scalar(
            select(func.max(SendLedger.completed_at)).where(
                SendLedger.recipient_normalized == normalize_address(contact.email),
                SendLedger.dispatch_status == DispatchStatus.SENT,
            )
        )
        if last_sent is None:
            return False
        return bool(
            await self.session.scalar(
                select(SalesActivity.id)
                .where(
                    SalesActivity.contact_id == contact.id,
                    SalesActivity.kind == ActivityKind.EMAIL_REPLY,
                    SalesActivity.reply_class.not_in(
                        [ReplyClass.OUT_OF_OFFICE, ReplyClass.NOT_NOW]
                    ),
                    SalesActivity.occurred_at >= last_sent,
                )
                .limit(1)
            )
        )

    async def log_reply(
        self,
        contact: SalesContact,
        text: str,
        *,
        lead: SalesLead | None = None,
        external_id: str | None = None,
        reply_class: ReplyClass | None = None,
    ) -> SalesActivity:
        """Record a reply and do what it calls for. The same reply counts once."""
        if external_id:
            seen = await self.session.scalar(
                select(SalesActivity).where(SalesActivity.external_id == external_id)
            )
            if seen:
                return seen
        kind = reply_class or classify_reply(text)
        activity = self.pipeline.log(
            contact.account_id,
            ActivityKind.EMAIL_REPLY,
            text[:5000],
            contact_id=contact.id,
            lead_id=lead.id if lead else None,
            reply_class=kind,
            external_id=external_id,
        )
        await self.session.flush()
        if kind != ReplyClass.OUT_OF_OFFICE:
            await self._cancel_unsent(contact, f"Reply received: {kind.value}")

        if kind == ReplyClass.BOUNCE:
            contact.email_invalid_at = utcnow()
        elif kind == ReplyClass.UNSUBSCRIBE and contact.email:
            await self.controls.add_suppression(
                scope=SuppressionScope.EMAIL,
                value=contact.email,
                reason="Asked not to be contacted",
                source=SuppressionSource.UNSUBSCRIBE,
            )
        elif kind != ReplyClass.OUT_OF_OFFICE:
            days = 90 if kind == ReplyClass.NOT_NOW else 1
            await create_task(
                self.session,
                by=self.by,
                title=f"{contact.full_name} replied ({kind.value.replace('_', ' ')})",
                description=text[:2000],
                kind="reply",
                priority=WorkPriority.HIGH if days == 1 else WorkPriority.LOW,
                assignee_id=lead.owner_id if lead else None,
                due_at=utcnow() + timedelta(days=days),
                subject_type="sales_lead" if lead else "sales_account",
                subject_id=str(lead.id if lead else contact.account_id),
                dedupe_key=f"reply:{activity.id}",
            )
        if (
            lead
            and lead.stage == LeadStage.CONTACTED
            and kind
            in (
                ReplyClass.POSITIVE,
                ReplyClass.QUESTION,
            )
        ):
            await self.pipeline.move_lead(lead, LeadStage.ENGAGED)
        await self.session.flush()
        return activity

    async def _cancel_unsent(self, contact: SalesContact, reason: str) -> None:
        """Withdraw anything drafted, approved or queued but not yet sent."""
        messages = await self.session.scalars(
            select(OutreachMessage).where(
                OutreachMessage.sales_contact_id == contact.id,
                OutreachMessage.state.in_(
                    [MessageState.DRAFT, MessageState.APPROVED, MessageState.RESERVED]
                ),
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


async def opt_out(session: AsyncSession, address: str) -> None:
    """Suppress an address that used its unsubscribe link."""
    await SendControls(session).add_suppression(
        scope=SuppressionScope.EMAIL,
        value=address,
        reason="Used the unsubscribe link",
        source=SuppressionSource.UNSUBSCRIBE,
    )
    record(session, SYSTEM, "contact.opted_out", "suppression", "email")


async def sync_sent(session: AsyncSession) -> int:
    """Put confirmed sends on the timeline and move their leads to contacted."""
    pipeline = Pipeline(session, SYSTEM)
    rows = await session.execute(
        select(SendLedger, OutreachMessage)
        .join(OutreachMessage, OutreachMessage.id == SendLedger.message_id)
        .outerjoin(
            SalesActivity,
            SalesActivity.external_id == func.concat("sent:", SendLedger.id),
        )
        .where(
            SendLedger.dispatch_status == DispatchStatus.SENT,
            OutreachMessage.sales_contact_id.is_not(None),
            SalesActivity.id.is_(None),
        )
    )
    count = 0
    for entry, message in rows.all():
        contact = await session.get(SalesContact, message.sales_contact_id)
        pipeline.log(
            contact.account_id,
            ActivityKind.EMAIL_SENT,
            f"Sent step {entry.sequence_step}: {message.subject}",
            contact_id=contact.id,
            lead_id=message.sales_lead_id,
            external_id=f"sent:{entry.id}",
            occurred_at=entry.completed_at or utcnow(),
        )
        lead = await session.get(SalesLead, message.sales_lead_id or 0)
        if lead and lead.stage == LeadStage.QUALIFIED:
            await pipeline.move_lead(lead, LeadStage.CONTACTED)
        count += 1
    await session.flush()
    return count
