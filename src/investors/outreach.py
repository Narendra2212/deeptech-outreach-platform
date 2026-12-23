"""Writing to investors, under the same rules as writing to customers."""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import (
    TARGET_STAGE_ORDER,
    TERMINAL_TARGET_STAGES,
    DispatchStatus,
    MeetingStatus,
    TargetStage,
)
from src.core.audit import record
from src.core.models import WorkItem
from src.database.models import (
    FundraisingRound,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
    OutreachMessage,
    SendLedger,
)
from src.database.types import utcnow
from src.investors.models import DataRoomFile, FileAccess, InvestorActivity
from src.investors.pipeline import PipelineService
from src.outreach.models import CampaignRecipient
from src.outreach.people import NOT_NOW_DAYS, SYSTEM, Correspondence, pick
from src.outreach.replies import footer
from src.outreach.sending import OutreachGuardError, normalize_address
from src.sales.enums import INTERESTED, ActivityKind, ReplyClass

_RANK = {stage: i for i, stage in enumerate(TARGET_STAGE_ORDER)}


class Purpose(StrEnum):
    #: The first contact.
    INTRODUCTION = "introduction"
    #: After somebody introduced us.
    INTRODUCED = "introduced"
    #: Asking someone we know to introduce us to this investor.
    WARM_INTRO_REQUEST = "warm_intro_request"
    DECK = "deck"
    FUNDING_ENQUIRY = "funding_enquiry"
    MEETING_REQUEST = "meeting_request"
    FOLLOW_UP = "follow_up"
    POST_MEETING = "post_meeting"
    UPDATE = "update"
    DILIGENCE_RESPONSE = "diligence_response"
    CLARIFICATION = "clarification"
    NEGOTIATION = "negotiation"


#: Only makes sense once they have written to us or met us.
CONVERSATION = {Purpose.POST_MEETING, Purpose.DILIGENCE_RESPONSE, Purpose.CLARIFICATION,
                Purpose.NEGOTIATION}  # fmt: skip
#: May answer someone who has written to us; the rest start or continue unasked.
ANSWERS = CONVERSATION | {Purpose.DECK, Purpose.MEETING_REQUEST}

#: Subjects and openings to choose from. The first of each is the default.
#: Square brackets are for a person to fill in; approval is refused until then.
_TEXT: dict[Purpose, tuple[tuple[str, ...], tuple[str, ...]]] = {
    Purpose.INTRODUCTION: (
        ("{company}: {round}", "Industrial painting drones: {company}", "{company} and {firm}"),
        (
            "I am writing from {company}. We develop industrial drones, and we are preparing our "
            "{round}. {why}\n\nWould you like to see a short summary?",
            "{why} {company} develops AI-enabled drones for industrial painting, and we are "
            "preparing our {round}.\n\nIs this an area you are looking at, and may I send you a "
            "short summary?",
        ),
    ),
    Purpose.INTRODUCED: (
        ("Introduction to {company}", "{company}, following our introduction"),
        (
            "[Name who introduced you, and how you know them.] {company} develops industrial "
            "drones, and we are preparing our {round}. {why}\n\nWould you have 20 minutes for a "
            "first conversation?",
            "Thank you for being open to hearing from us. [Name who introduced you.] May I send a "
            "short summary of {company} and our {round} before we find a time to talk?",
        ),
    ),
    Purpose.WARM_INTRO_REQUEST: (
        ("Could you introduce me to {target}?", "A small request: {target}"),
        (
            "Would you be comfortable introducing me to {target}? {company} develops industrial "
            "drones, and we are preparing our {round}. I can send a short note you could forward. "
            "If it is not a good moment, that is no problem.",
            "I believe you know {target}. Do you think our {round} would interest them? If so, "
            "would you be willing to make an introduction? Please say no if you would rather "
            "not.",
        ),
    ),
    Purpose.DECK: (
        ("{company}: summary of our {round}", "The {company} presentation"),
        (
            "Here is the summary of {company} and our {round}. [Attach the cleared document, or "
            "paste the approved data-room link.]\n\nIt separates what we have shown from what we "
            "plan. I would be glad to go through it with you.",
            "As promised, here is our presentation. [Attach the cleared document, or paste the "
            "approved data-room link.]\n\nWhich part would you like to discuss first?",
        ),
    ),
    Purpose.FUNDING_ENQUIRY: (
        ("Funding enquiry: {company}", "Eligibility question from {company}"),
        (
            "{company} develops industrial drones in India. Could you tell me whether a company "
            "like ours can apply to {firm}, what the conditions are, and when applications are "
            "considered?",
            "Before preparing an application, I would like to check that {company} qualifies. "
            "[Name the programme and the condition you are unsure about.] Is there a guideline "
            "document you could point me to?",
        ),
    ),
    Purpose.MEETING_REQUEST: (
        ("Request for a short call: {company}", "20 minutes to talk about {company}?"),
        (
            "Would you have 20 minutes in the next two weeks for a call about {company} and our "
            "{round}? {why}",
            "Could we find a time to talk about {company}? [Offer two or three times, with the "
            "time zone.]",
        ),
    ),
    Purpose.FOLLOW_UP: (
        ("Re: {company}: {round}", "Is our {round} relevant to {firm}?"),
        (
            "I wrote recently about our {round} and wanted to check whether it is relevant to "
            "you. If a colleague at {firm} would be a better person to ask, I would be grateful "
            "for a pointer.",
            "Should I keep {firm} in mind for our {round}, or is it not a match? A one-line no is "
            "fine too.",
        ),
    ),
    Purpose.POST_MEETING: (
        ("Following our conversation: {company}", "Thank you, and next steps"),
        (
            "Thank you for your time. [Summarise what was discussed and the next step before "
            "sending.]",
            "Thank you for the conversation. These are the points I noted; please correct "
            "anything I misunderstood.\n\n[List what each side will do, and by when.]",
        ),
    ),
    Purpose.UPDATE: (
        ("An update from {company}", "{company}: what has changed"),
        (
            "[Summarise what has changed since you last spoke. State only what can be shown.]",
            "A short update on {company}.\n\nDone: [List what is finished and can be shown.]\n"
            "Next: [List what is planned, as plans.]\nWhere you could help: [Make one specific "
            "request.]",
        ),
    ),
    Purpose.DILIGENCE_RESPONSE: (
        ("Your due diligence request: {company}", "Documents you asked for"),
        (
            "Here is what you asked for. [List each item and where it is: attached, or in the "
            "approved data room.]\n\nStill to come: [List what is missing and when you will send "
            "it.]",
            "Thank you for your list. [Answer each point in order.] Where something does not "
            "exist yet I have said so.",
        ),
    ),
    Purpose.CLARIFICATION: (
        ("Your question about {company}", "To clarify"),
        (
            "Thank you for your question. [Answer it. State only what can be shown, and say so "
            "where something is still planned.]",
            "I want to make sure I understand before answering. [Repeat the question as you "
            "understand it, and ask what is unclear.]",
        ),
    ),
    Purpose.NEGOTIATION: (
        ("Terms for our {round}", "Your proposal for our {round}"),
        (
            "Thank you for your proposal. [Set out the points you agree with and those you would "
            "like to discuss.]\n\nNothing in this email is a commitment; any agreement will be in "
            "signed documents after advice.",
            "Before we answer on terms, could you clarify these points? [List your questions.]\n\n"
            "Nothing in this email is a commitment; any agreement will be in signed documents "
            "after advice.",
        ),
    ),
}


def is_theirs(person: InvestorPerson, target: InvestorTarget) -> bool:
    """False for someone we only asked to introduce us."""
    same_firm = target.firm_id is not None and target.firm_id == person.firm_id
    return same_firm or target.person_id == person.id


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

    def message_links(self, person: InvestorPerson, about: InvestorTarget | None) -> dict:
        return {
            "recipient_person_id": person.id,
            "target_id": about.id if about else None,
            "round_id": about.round_id if about else None,
        }

    async def after_reply(
        self, person: InvestorPerson, about: InvestorTarget, kind: ReplyClass, text: str
    ) -> None:
        from src.investors.desk import InvestorDesk

        desk = InvestorDesk(self.session, self.by, self.settings)
        said = f"They wrote: {text[:300]}"
        early = _RANK.get(about.stage, 0) <= _RANK[TargetStage.ENGAGED]
        if about.is_terminal or not is_theirs(person, about):
            return
        if kind in (*INTERESTED, ReplyClass.QUESTION, ReplyClass.REFERRED):
            await desk.advance(about, TargetStage.ENGAGED, said)
            about.next_action_at = utcnow() + timedelta(days=1)
        elif kind == ReplyClass.NOT_NOW and early:
            if about.stage != TargetStage.NURTURE:
                await desk.move(about, TargetStage.NURTURE, said)
            about.next_action_at = utcnow() + timedelta(days=NOT_NOW_DAYS)
        elif kind == ReplyClass.NEGATIVE and early:
            # Later than this, a person decides whether the talks are over.
            await desk.move(about, TargetStage.PASSED, said)
            about.next_action_at = None

    async def has_met(self, person: InvestorPerson, about: InvestorTarget) -> bool:
        last = await self.session.scalar(
            select(func.max(SendLedger.completed_at)).where(
                SendLedger.recipient_normalized == normalize_address(person.work_email or ""),
                SendLedger.dispatch_status == DispatchStatus.SENT,
            )
        )
        query = select(InvestorMeeting.id).where(
            InvestorMeeting.target_id == about.id,
            InvestorMeeting.outcome_note.is_not(None),
            InvestorMeeting.status != MeetingStatus.CANCELLED,
        )
        if last:
            query = query.where(InvestorMeeting.starts_at >= last)
        return bool(await self.session.scalar(query.limit(1)))

    async def options(
        self, person: InvestorPerson, target: InvestorTarget, purpose: Purpose
    ) -> dict[str, list[str]]:
        """Subjects and openings to choose from, made of recorded facts only."""
        from src.investors.desk import known_facts

        firm = await self.session.get(InvestorFirm, person.firm_id or 0)
        wanted = await self.session.get(InvestorFirm, target.firm_id or 0)
        round_ = await self.session.get(FundraisingRound, target.round_id)
        focus = (await known_facts(self.session, firm.id)).get("sectors") if firm else None
        words = {
            "company": self.settings.company_name,
            "round": f"{round_.name} round",
            "firm": firm.name if firm else "your firm",
            "target": wanted.name if wanted else "them",
            "why": (
                f"I understand {firm.name} invests in {', '.join(focus.value)}."
                if focus and focus.is_verified
                else ""
            ),
        }
        subjects, openings = _TEXT[purpose]
        return {
            "subjects": [t.format(**words)[:500] for t in subjects],
            "openings": [t.format(**words).strip() for t in openings],
        }

    async def draft(
        self,
        person: InvestorPerson,
        target: InvestorTarget,
        purpose: Purpose,
        *,
        sender: str,
        subject_choice: int = 0,
        opening_choice: int = 0,
    ) -> OutreachMessage:
        if target.is_terminal and purpose != Purpose.UPDATE:
            raise OutreachGuardError(f"This investor is already {target.stage.value}")
        theirs = is_theirs(person, target)
        if purpose == Purpose.WARM_INTRO_REQUEST:
            if theirs:
                raise OutreachGuardError("Ask someone outside the firm to introduce you")
        elif not theirs:
            raise OutreachGuardError("That person belongs to a different investor")
        answering = purpose in ANSWERS and (
            await self.has_replied(person) or await self.has_met(person, target)
        )
        if purpose in CONVERSATION and not answering:
            raise OutreachGuardError(
                f"{person.full_name} has not written to us or met us since we last wrote"
            )
        address = await self.check_can_write(person, answering=answering)
        options = await self.options(person, target, purpose)
        text = "\n\n".join(
            [
                f"Dear {person.full_name},",
                pick(options["openings"], opening_choice),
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
            subject=pick(options["subjects"], subject_choice),
            is_reply=answering,
            body_text=text,
        )
        self.session.add(message)
        await self.session.flush()
        record(self.session, self.by, "message.drafted", "outreach_message", message.id)
        return message

    async def attach(self, message: OutreachMessage, file_ids: list[int]) -> OutreachMessage:
        """Attach documents cleared for investors. What is approved includes them."""
        files = list(
            await self.session.scalars(select(DataRoomFile).where(DataRoomFile.id.in_(file_ids)))
        )
        if len(files) != len(set(file_ids)):
            raise OutreachGuardError("Choose files that exist")
        for item in files:
            check_attachable(item)
        if sum(f.size for f in files) > MAX_ATTACHED:
            raise OutreachGuardError("Attachments can be up to 15 MB together")
        listed = [{"id": f.id, "name": f.filename, "sha256": f.sha256} for f in files]
        await self.controls.update_content(message, attachments={"files": listed} if files else {})
        record(
            self.session,
            self.by,
            "message.attached",
            "outreach_message",
            message.id,
            {"files": {"to": [f.id for f in files]}},
        )
        return message

    async def queue_linkedin(
        self, person: InvestorPerson, target: InvestorTarget, sender: str
    ) -> WorkItem:
        opening = (await self.options(person, target, Purpose.MEETING_REQUEST))["openings"][0]
        return await self.linkedin_task(
            person,
            f"LinkedIn message to {person.full_name}",
            f"{opening}\n\n{sender}",
            assignee_id=target.owner_id or self.by.user_id,
            subject_type="investor_target",
            subject_id=str(target.id),
            dedupe_key=f"linkedin:investor:{person.id}:{target.id}",
        )


MAX_ATTACHED = 15 * 1024 * 1024


def check_attachable(item: DataRoomFile) -> None:
    if item.withdrawn_at or item.access != FileAccess.INVESTORS:
        raise OutreachGuardError(f"{item.title} is not cleared for investors")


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
            and is_theirs(person, target)
            and target.stage not in TERMINAL_TARGET_STAGES
            and _RANK.get(target.stage, 0) < _RANK[TargetStage.CONTACTED]
        ):
            await PipelineService(session).transition(
                target, TargetStage.CONTACTED, actor=SYSTEM.name, reason=message.subject
            )
        count += 1
    await session.flush()
    return count
