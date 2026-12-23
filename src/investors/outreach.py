"""Writing to investors, under the same rules as writing to customers."""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import (
    TARGET_STAGE_ORDER,
    TERMINAL_TARGET_STAGES,
    DispatchStatus,
    TargetStage,
)
from src.core.audit import record
from src.database.models import (
    FundraisingRound,
    InvestorFirm,
    InvestorPerson,
    InvestorTarget,
    OutreachMessage,
    SendLedger,
)
from src.database.types import utcnow
from src.investors.models import InvestorActivity
from src.investors.pipeline import PipelineService
from src.outreach.models import CampaignRecipient
from src.outreach.people import SYSTEM, Correspondence
from src.outreach.replies import footer
from src.outreach.sending import OutreachGuardError
from src.sales.enums import ActivityKind

_RANK = {stage: i for i, stage in enumerate(TARGET_STAGE_ORDER)}


class Purpose(StrEnum):
    INTRODUCTION = "introduction"
    MEETING_REQUEST = "meeting_request"
    FOLLOW_UP = "follow_up"
    POST_MEETING = "post_meeting"
    UPDATE = "update"


_TEXT = {
    Purpose.INTRODUCTION: (
        "{company}: {round}",
        "I am writing from {company}. We develop industrial drones, and we are preparing our "
        "{round}. {why}\n\nWould you like to see a short summary?",
    ),
    Purpose.MEETING_REQUEST: (
        "Request for a short call: {company}",
        "Would you have 20 minutes in the next two weeks for a call about {company} and our "
        "{round}? {why}",
    ),
    Purpose.FOLLOW_UP: (
        "Re: {company}: {round}",
        "I wrote recently about our {round} and wanted to check whether it is relevant to you. "
        "If a colleague at {firm} would be a better person to ask, I would be grateful for a "
        "pointer.",
    ),
    Purpose.POST_MEETING: (
        "Following our conversation: {company}",
        "Thank you for your time. [Summarise what was discussed and the next step before "
        "sending.]",
    ),
    Purpose.UPDATE: (
        "An update from {company}",
        "[Summarise what has changed since you last spoke. State only what can be shown.]",
    ),
}


class InvestorOutreach(Correspondence):
    activity = InvestorActivity
    # Properties, because a mapped column read through an instance is not itself.
    message_column = property(lambda _: OutreachMessage.recipient_person_id)
    recipient_column = property(lambda _: CampaignRecipient.person_id)
    activity_column = property(lambda _: InvestorActivity.person_id)

    def email_of(self, person: InvestorPerson) -> str | None:
        return person.work_email

    def log(
        self, person: InvestorPerson, kind: ActivityKind, summary: str, **links
    ) -> InvestorActivity:
        entry = InvestorActivity(
            firm_id=person.firm_id,
            person_id=person.id,
            kind=kind,
            summary=summary,
            actor=self.by.name,
            **links,
        )
        self.session.add(entry)
        return entry

    def reply_subject(self, person: InvestorPerson, about: InvestorTarget | None) -> dict:
        return {
            "subject_type": "investor_target" if about else "investor_person",
            "subject_id": str(about.id if about else person.id),
        }

    async def draft(
        self, person: InvestorPerson, target: InvestorTarget, purpose: Purpose, *, sender: str
    ) -> OutreachMessage:
        from src.investors.desk import known_facts

        if target.is_terminal:
            raise OutreachGuardError(f"This investor is already {target.stage.value}")
        if target.firm_id != person.firm_id and target.person_id != person.id:
            raise OutreachGuardError("That person belongs to a different investor")
        address = await self.check_can_write(person)
        firm = await self.session.get(InvestorFirm, person.firm_id or 0)
        round_ = await self.session.get(FundraisingRound, target.round_id)
        focus = (await known_facts(self.session, firm.id)).get("sectors") if firm else None
        words = {
            "company": self.settings.company_name,
            "round": f"{round_.name} round",
            "firm": firm.name if firm else "your firm",
            "why": (
                f"I understand {firm.name} invests in {', '.join(focus.value)}."
                if focus and focus.is_verified
                else ""
            ),
        }
        subject, body = _TEXT[purpose]
        text = "\n\n".join(
            [
                f"Dear {person.full_name},",
                body.format(**words).strip(),
                f"Regards,\n{sender}\n{self.settings.company_name}",
                footer(person.work_email, self.settings),
            ]
        )
        message = OutreachMessage(
            round_id=target.round_id,
            target_id=target.id,
            recipient_person_id=person.id,
            sequence_step=await self.last_step(address) + 1,
            recipient_address=person.work_email,
            recipient_normalized=address,
            subject=subject.format(**words)[:500],
            body_text=text,
        )
        self.session.add(message)
        await self.session.flush()
        record(self.session, self.by, "message.drafted", "outreach_message", message.id)
        return message


async def sync_sent(session: AsyncSession) -> int:
    """Put confirmed sends on the timeline and move their targets to contacted."""
    rows = await session.execute(
        select(SendLedger, OutreachMessage)
        .join(OutreachMessage, OutreachMessage.id == SendLedger.message_id)
        .outerjoin(
            InvestorActivity,
            InvestorActivity.external_id == func.concat("sent:", SendLedger.id),
        )
        .where(
            SendLedger.dispatch_status == DispatchStatus.SENT,
            OutreachMessage.recipient_person_id.is_not(None),
            InvestorActivity.id.is_(None),
        )
    )
    count = 0
    for entry, message in rows.all():
        person = await session.get(InvestorPerson, message.recipient_person_id)
        session.add(
            InvestorActivity(
                firm_id=person.firm_id,
                person_id=person.id,
                target_id=message.target_id,
                kind=ActivityKind.EMAIL_SENT,
                summary=f"Sent message {entry.sequence_step}: {message.subject}",
                actor=SYSTEM.name,
                external_id=f"sent:{entry.id}",
                occurred_at=entry.completed_at or utcnow(),
            )
        )
        target = await session.get(InvestorTarget, message.target_id or 0)
        if (
            target
            and target.stage not in TERMINAL_TARGET_STAGES
            and _RANK.get(target.stage, 0) < _RANK[TargetStage.CONTACTED]
        ):
            await PipelineService(session).transition(
                target, TargetStage.CONTACTED, actor=SYSTEM.name, reason=message.subject
            )
        count += 1
    await session.flush()
    return count
