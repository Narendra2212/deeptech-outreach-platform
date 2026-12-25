"""Writing to customers: drafts, follow-ups, replies and opting out.

Sending goes through the same approval, suppression list, ledger and dispatcher
as investor outreach. This module decides who may be written to and what the
draft says.
"""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import DispatchStatus
from src.config.settings import Settings
from src.core.audit import record
from src.core.identity import Principal
from src.core.models import WorkItem
from src.database.models import OutreachMessage, SendLedger
from src.database.types import utcnow
from src.outreach.models import CampaignRecipient
from src.outreach.people import SYSTEM, Correspondence, pick
from src.outreach.replies import footer
from src.sales.enums import INTERESTED, ActivityKind, LeadStage, ReplyClass
from src.sales.errors import SalesError
from src.sales.models import Product, SalesActivity, SalesContact, SalesLead
from src.sales.pipeline import Pipeline


class Purpose(StrEnum):
    INTRODUCTION = "introduction"
    MEETING_REQUEST = "meeting_request"
    SITE_VISIT = "site_visit"
    TENDER_ENQUIRY = "tender_enquiry"
    DISTRIBUTOR = "distributor"
    POST_MEETING = "post_meeting"
    PROPOSAL_FOLLOW_UP = "proposal_follow_up"
    FOLLOW_UP = "follow_up"
    REACTIVATION = "reactivation"


#: May answer someone who has written to us; the rest start or continue unasked.
ANSWERS = {Purpose.MEETING_REQUEST, Purpose.SITE_VISIT, Purpose.POST_MEETING,
           Purpose.PROPOSAL_FOLLOW_UP}  # fmt: skip

#: Subjects and openings to choose from. The first of each is the default.
_TEXT: dict[Purpose, tuple[tuple[str, ...], tuple[str, ...]]] = {
    Purpose.INTRODUCTION: (
        ("{company} and {account}", "{topic} at {account}", "A question about {topic}"),
        (
            "I am writing about {topic}. {company} develops industrial drones, and I would like "
            "to learn whether this is work {account} is looking at.",
            "How does {account} handle {topic} today? {company} develops industrial drones for "
            "work at height, and I would like to understand whether it could help before "
            "suggesting anything.",
        ),
    ),
    Purpose.MEETING_REQUEST: (
        ("Request for a short call: {topic}", "20 minutes about {topic}?"),
        (
            "Would you have 20 minutes in the next two weeks to talk about {topic}? I would like "
            "to understand how {account} does this today before suggesting anything.",
            "Could we arrange a short call about {topic}? If a colleague at {account} is closer "
            "to this work, please feel free to include them.",
        ),
    ),
    Purpose.SITE_VISIT: (
        ("Site assessment: {topic}", "Could we see the site for {topic}?"),
        (
            "To say honestly whether we can help with {topic}, we would need to see the site. "
            "Could you suggest a date, and tell me about any access or safety rules?",
            "Would {account} be open to a site assessment for {topic}? We would look at access, "
            "surfaces and flight restrictions, and tell you plainly if it is not suitable.",
        ),
    ),
    Purpose.TENDER_ENQUIRY: (
        ("Tender and vendor registration enquiry: {company}", "Registering as a vendor"),
        (
            "Could you tell me how {account} announces tenders for {topic}, and how a company "
            "registers as a vendor?",
            "I would like to register {company} as a vendor for {topic}. Which documents does "
            "{account} need, and where are its tenders published?",
        ),
    ),
    Purpose.DISTRIBUTOR: (
        ("Working with {account} on industrial drones", "{company} and {account}: partnership"),
        (
            "{company} is looking for partners who know their local customers well. Would "
            "{account} be open to discussing distribution or integration?",
            "Do your customers ask {account} about drones for work at height? {company} develops "
            "them, and I would like to explore whether we could work together.",
        ),
    ),
    Purpose.POST_MEETING: (
        ("Following our conversation: {topic}", "Thank you, and next steps on {topic}"),
        (
            "Thank you for your time. [Summarise what was agreed and the next step before "
            "sending.]",
            "Thank you for the conversation. I have noted these points; please correct anything I "
            "misunderstood.\n\n[List what each side will do, and by when.]",
        ),
    ),
    Purpose.PROPOSAL_FOLLOW_UP: (
        ("Our proposal for {topic}", "Any questions on our proposal?"),
        (
            "I wanted to check that you received our proposal for {topic}, and whether anything "
            "in it needs explaining or changing.",
            "Is there anything {account} would need to see before deciding on our proposal for "
            "{topic}?",
        ),
    ),
    Purpose.FOLLOW_UP: (
        ("Re: {topic}", "Checking in about {topic}"),
        (
            "I wrote recently about {topic} and wanted to check whether it is relevant to you. "
            "If someone else at {account} looks after this, I would be grateful for a pointer.",
            "Is {topic} something {account} plans to look at this year? A one-line no is fine "
            "too.",
        ),
    ),
    Purpose.REACTIVATION: (
        ("Is {topic} still of interest?", "Picking up on {topic}"),
        (
            "We were in touch earlier about {topic}. Has anything changed at {account} that "
            "would make it worth picking up again?",
            "Some time has passed since we discussed {topic}. Should I keep in touch, or close "
            "this on our side?",
        ),
    ),
}


async def verified_claims(session: AsyncSession) -> list[str]:
    """The only statements about our products that may go in a message."""
    products = await session.scalars(select(Product).where(Product.is_active).order_by(Product.id))
    return [c.statement for p in products for c in p.claims if c.verified_at]


class SalesOutreach(Correspondence):
    activity = SalesActivity
    # Properties, because a mapped column read through an instance is not itself.
    message_column = property(lambda _: OutreachMessage.sales_contact_id)
    recipient_column = property(lambda _: CampaignRecipient.contact_id)
    activity_column = property(lambda _: SalesActivity.contact_id)

    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        super().__init__(session, by, settings)
        self.pipeline = Pipeline(session, by)

    def email_of(self, person: SalesContact) -> str | None:
        return person.email

    def log(self, person: SalesContact, kind: ActivityKind, summary: str, **links) -> SalesActivity:
        return self.pipeline.log(person.account_id, kind, summary, contact_id=person.id, **links)

    def reply_subject(self, person: SalesContact, about: SalesLead | None) -> dict:
        return {
            "assignee_id": about.owner_id if about else None,
            "subject_type": "sales_lead" if about else "sales_account",
            "subject_id": str(about.id if about else person.account_id),
        }

    async def after_reply(
        self, person: SalesContact, about: SalesLead, kind: ReplyClass, text: str
    ) -> None:
        reached = about.stage in (LeadStage.CONTACTED, LeadStage.ENGAGED, LeadStage.NURTURE)
        if kind in (*INTERESTED, ReplyClass.QUESTION):
            if about.stage in (LeadStage.CONTACTED, LeadStage.NURTURE):
                await self.pipeline.move_lead(about, LeadStage.ENGAGED)
        elif kind == ReplyClass.NOT_NOW and reached and about.stage != LeadStage.NURTURE:
            await self.pipeline.move_lead(about, LeadStage.NURTURE, f"They wrote: {text[:300]}")
        elif kind == ReplyClass.NEGATIVE and reached:
            await self.pipeline.move_lead(about, LeadStage.LOST, f"They wrote: {text[:300]}")

    def message_links(self, person: SalesContact, about: SalesLead | None) -> dict:
        return {"sales_contact_id": person.id, "sales_lead_id": about.id if about else None}

    async def options(
        self, contact: SalesContact, lead: SalesLead, purpose: Purpose
    ) -> dict[str, list[str]]:
        """Subjects and openings to choose from, made of recorded facts only."""
        words = {
            "company": self.settings.company_name,
            "account": lead.account.name,
            "topic": (lead.use_case or lead.title).strip().rstrip("."),
        }
        subjects, openings = _TEXT[purpose]
        return {
            "subjects": [t.format(**words)[:500] for t in subjects],
            "openings": [t.format(**words) for t in openings],
        }

    async def draft(
        self,
        contact: SalesContact,
        lead: SalesLead,
        purpose: Purpose,
        *,
        sender: str,
        subject_choice: int = 0,
        opening_choice: int = 0,
    ) -> OutreachMessage:
        """Draft a message. Nothing is sent until it is approved and reserved."""
        if contact.account_id != lead.account_id:
            raise SalesError("That contact belongs to a different account")
        answering = purpose in ANSWERS and await self.has_replied(contact)
        address = await self.check_can_write(contact, answering=answering)
        options = await self.options(contact, lead, purpose)
        parts = [f"Dear {contact.full_name},", pick(options["openings"], opening_choice)]
        if purpose in (Purpose.INTRODUCTION, Purpose.DISTRIBUTOR):
            claims = await verified_claims(self.session)
            if claims:
                parts.append("\n".join(f"- {c}" for c in claims[:3]))
        parts.append(f"Regards,\n{sender}\n{self.settings.company_name}")
        parts.append(footer(contact.email, self.settings))
        message = OutreachMessage(
            sales_contact_id=contact.id,
            sales_lead_id=lead.id,
            sequence_step=await self.last_step(address) + 1,
            recipient_address=contact.email,
            recipient_normalized=address,
            subject=pick(options["subjects"], subject_choice),
            body_text="\n\n".join(parts),
            is_reply=answering,
        )
        self.session.add(message)
        await self.session.flush()
        record(self.session, self.by, "message.drafted", "outreach_message", message.id)
        return message

    async def reserve(self, message: OutreachMessage) -> SendLedger:
        """Queue an approved message for the dispatcher."""
        contact = await self.session.get(SalesContact, message.sales_contact_id)
        return await self.reserve_for(contact, message)

    async def queue_linkedin(self, contact: SalesContact, lead: SalesLead, sender: str) -> WorkItem:
        if contact.account_id != lead.account_id:
            raise SalesError("That contact belongs to a different account")
        words = {
            "company": self.settings.company_name,
            "account": lead.account.name,
            "topic": lead.use_case or lead.title,
        }
        return await self.linkedin_task(
            contact,
            f"LinkedIn message to {contact.full_name}, {lead.account.name}",
            f"{_TEXT[Purpose.MEETING_REQUEST][1][0].format(**words)}\n\n{sender}",
            assignee_id=lead.owner_id or self.by.user_id,
            subject_type="sales_lead",
            subject_id=str(lead.id),
            dedupe_key=f"linkedin:{contact.id}:{lead.id}",
        )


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
        if lead and lead.stage in (LeadStage.DISCOVERED, LeadStage.ENRICHED, LeadStage.QUALIFIED):
            await pipeline.wrote_to(lead)
        count += 1
    await session.flush()
    return count
