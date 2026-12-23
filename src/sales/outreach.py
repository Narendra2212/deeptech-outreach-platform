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
from src.core.work import create_task
from src.database.models import OutreachMessage, SendLedger
from src.database.types import utcnow
from src.outreach.models import CampaignRecipient
from src.outreach.people import SYSTEM, Correspondence
from src.outreach.replies import footer
from src.sales.enums import ActivityKind, LeadStage
from src.sales.errors import SalesError
from src.sales.models import Product, SalesActivity, SalesContact, SalesLead
from src.sales.pipeline import Pipeline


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

    async def engaged(self, about: SalesLead) -> None:
        if about.stage == LeadStage.CONTACTED:
            await self.pipeline.move_lead(about, LeadStage.ENGAGED)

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
            claims = await verified_claims(self.session)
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
        address = await self.check_can_write(contact)
        subject, body = await self.compose(contact, lead, purpose, sender)
        message = OutreachMessage(
            sales_contact_id=contact.id,
            sales_lead_id=lead.id,
            sequence_step=await self.last_step(address) + 1,
            recipient_address=contact.email,
            recipient_normalized=address,
            subject=subject,
            body_text=body,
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
