"""Arranging a meeting, preparing for it and recording what came of it.

Investors and customers share one table, one calendar and one way of working;
each meeting is seen only by the side it belongs to. Nothing is put in a
calendar, and nobody is invited, unless a person asks for exactly that.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.company.profile import CATALOGUE, load_profile
from src.config.constants import MeetingStatus
from src.config.settings import Settings
from src.core.audit import apply_changes, record
from src.core.identity import Principal
from src.core.work import create_task
from src.database.models import InvestorMeeting, InvestorPerson, InvestorTarget
from src.database.types import utcnow
from src.integrations.calendar import event_id
from src.integrations.gmail import GmailAuthError, GmailTransientError
from src.investors.desk import InvestorDesk
from src.investors.models import DataRoomFile, FileAccess
from src.investors.outreach import InvestorOutreach
from src.outreach.sending import WORKDAY_HOURS, OutreachGuardError
from src.sales.enums import ActivityKind
from src.sales.models import (
    CustomerRequirement,
    SalesAccount,
    SalesActivity,
    SalesContact,
    SalesDocument,
    SalesLead,
    SalesOpportunity,
    SiteAssessment,
)
from src.sales.outreach import SalesOutreach, verified_claims
from src.sales.pipeline import Pipeline

Meeting = InvestorMeeting


class MeetingError(OutreachGuardError):
    """The meeting cannot be arranged or changed as asked."""


def area_of(meeting: Meeting) -> str:
    return "sales" if meeting.account_id else "fundraising"


class Meetings:
    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings

    async def listed(self, *, since: datetime | None = None) -> list[Meeting]:
        query = select(Meeting).order_by(Meeting.starts_at.desc()).limit(500)
        if since:
            query = query.where(or_(Meeting.starts_at >= since, Meeting.outcome_note.is_(None)))
        if not self.by.can("sales.read"):
            query = query.where(Meeting.account_id.is_(None))
        if not self.by.can("fundraising.read"):
            query = query.where(Meeting.account_id.is_not(None))
        return list(await self.session.scalars(query))

    # -- arranging it ------------------------------------------------------

    async def with_investor(self, target: InvestorTarget, **values: Any) -> Meeting:
        self.by.require("fundraising.write")
        return await InvestorDesk(self.session, self.by, self.settings).schedule(target, **values)

    async def with_customer(
        self,
        *,
        lead: SalesLead | None = None,
        opportunity: SalesOpportunity | None = None,
        contact_ids: list[int] | None = None,
        **values: Any,
    ) -> Meeting:
        self.by.require("sales.write")
        about = opportunity or lead
        if values["ends_at"] <= values["starts_at"]:
            raise MeetingError("The meeting must end after it starts")
        for contact_id in contact_ids or []:
            contact = await self.session.get(SalesContact, contact_id)
            if contact is None or contact.account_id != about.account_id:
                raise MeetingError("That person does not belong to this account")
        meeting = Meeting(
            account_id=about.account_id,
            lead_id=lead.id if lead else opportunity.lead_id,
            opportunity_id=opportunity.id if opportunity else None,
            attendees={"contact_ids": contact_ids or []},
            status=MeetingStatus.CONFIRMED,
            **values,
        )
        self.session.add(meeting)
        await self.session.flush()
        kind, record_id = (
            ("sales_opportunity", opportunity.id) if opportunity else ("sales_lead", lead.id)
        )
        await create_task(
            self.session,
            by=self.by,
            title=f"Prepare for {meeting.title}"[:500],
            description="Read the preparation sheet on the meeting's page.",
            kind="meeting",
            assignee_id=self.by.user_id,
            due_at=meeting.starts_at - timedelta(days=1),
            subject_type=kind,
            subject_id=str(record_id),
            dedupe_key=f"investor-meeting:{meeting.id}",
        )
        record(self.session, self.by, "meeting.scheduled", "investor_meeting", meeting.id)
        return meeting

    async def update(self, meeting: Meeting, values: dict[str, Any]) -> Meeting:
        self.by.require(f"{area_of(meeting)}.write")
        starts = values.get("starts_at", meeting.starts_at)
        if values.get("ends_at", meeting.ends_at) <= starts:
            raise MeetingError("The meeting must end after it starts")
        if meeting.outcome_note and {"starts_at", "ends_at"} & values.keys():
            raise MeetingError("The outcome of this meeting is already recorded")
        if file_id := values.get("deck_file_id"):
            item = await self.session.get(DataRoomFile, file_id)
            if item is None or item.withdrawn_at or item.access != FileAccess.INVESTORS:
                raise MeetingError("Choose a file that is cleared to be shown outside")
        changes = apply_changes(meeting, values)
        await self.session.flush()
        record(self.session, self.by, "meeting.saved", "investor_meeting", meeting.id, changes)
        return meeting

    # -- the calendar ------------------------------------------------------

    async def free_times(
        self, calendar: Any, day: date, *, days: int = 5, minutes: int = 30
    ) -> list[tuple[datetime, datetime]]:
        """Open times in working hours, from the owner's calendar and our own records."""
        zone = ZoneInfo(self.settings.company_timezone)
        start = datetime.combine(day, time(0), zone).astimezone(UTC).replace(tzinfo=None)
        end = start + timedelta(days=days)
        taken = list(await calendar.busy(start, end))
        for meeting in await self.session.scalars(
            select(Meeting).where(
                Meeting.starts_at < end,
                Meeting.ends_at > start,
                Meeting.status != MeetingStatus.CANCELLED,
            )
        ):
            taken.append((meeting.starts_at, meeting.ends_at))
        length, found = timedelta(minutes=minutes), []
        for offset in range(days):
            date_ = day + timedelta(days=offset)
            if date_.weekday() > 4:
                continue
            at = datetime.combine(date_, time(WORKDAY_HOURS.start), zone)
            last = datetime.combine(date_, time(WORKDAY_HOURS.stop), zone)
            while at + length <= last:
                begins = at.astimezone(UTC).replace(tzinfo=None)
                if begins > utcnow() and not any(
                    begins < b and begins + length > a for a, b in taken
                ):
                    found.append((begins, begins + length))
                at += length
        return found

    async def _guests(self, meeting: Meeting, person_ids: list[int]) -> list[str]:
        """Addresses we may write to. An invitation is a message like any other."""
        area = area_of(meeting)
        self.by.require(f"{area}.approve")
        if not self.by.verified:
            raise MeetingError("Inviting people needs a personal account; sign in as yourself")
        side = (SalesOutreach if area == "sales" else InvestorOutreach)(
            self.session, self.by, self.settings
        )
        addresses = []
        for person_id in person_ids:
            if area == "sales":
                person = await self.session.get(SalesContact, person_id)
                belongs = person and person.account_id == meeting.account_id
            else:
                person = await self.session.get(InvestorPerson, person_id)
                target = await self.session.get(InvestorTarget, meeting.target_id or 0)
                belongs = (
                    person
                    and target
                    and (
                        target.person_id == person.id
                        or (target.firm_id and target.firm_id == person.firm_id)
                    )
                )
            if not belongs:
                raise MeetingError("That person does not belong to this meeting")
            addresses.append(await side.check_contactable(person))
        return addresses

    async def to_calendar(self, meeting: Meeting, calendar: Any, person_ids: list[int]) -> Meeting:
        """Put it in the owner's calendar, and invite only the people named."""
        self.by.require(f"{area_of(meeting)}.write")
        if meeting.status == MeetingStatus.CANCELLED or meeting.outcome_note:
            raise MeetingError("This meeting is over")
        guests = await self._guests(meeting, person_ids) if person_ids else []
        if meeting.invited and not person_ids:
            # An update must not silently drop the people already invited.
            guests = meeting.invited
            self.by.require(f"{area_of(meeting)}.approve")
        id_ = meeting.external_calendar_id or event_id("meeting", meeting.id, meeting.created_at)
        event = await calendar.put(
            id=id_,
            title=meeting.title,
            starts_at=meeting.starts_at,
            ends_at=meeting.ends_at,
            location=meeting.location,
            description=meeting.agenda,
            guests=guests,
        )
        meeting.external_calendar_id = id_
        meeting.calendar_link = event.get("htmlLink")
        meeting.invited = guests
        await self.session.flush()
        record(
            self.session,
            self.by,
            "meeting.in_calendar",
            "investor_meeting",
            meeting.id,
            {"guests": {"to": len(guests)}},
        )
        return meeting

    # -- afterwards --------------------------------------------------------

    async def close(
        self,
        meeting: Meeting,
        *,
        held: bool,
        outcome: str,
        actions: list[dict[str, Any]] | None = None,
        next_step: str | None = None,
        next_step_on: date | None = None,
        calendar: Any = None,
    ) -> Meeting:
        """Record the outcome, and each agreed action as a task."""
        self.by.require(f"{area_of(meeting)}.write")
        if meeting.account_id:
            await self._close_customer(meeting, held, outcome)
        else:
            await InvestorDesk(self.session, self.by, self.settings).close_meeting(
                meeting, held=held, outcome=outcome
            )
        subject = self._subject(meeting)
        listed = list(actions or [])
        if next_step:
            listed.insert(0, {"what": next_step, "due_on": next_step_on})
        for number, action in enumerate(listed, start=1):
            due = action.get("due_on") or date.today() + timedelta(days=2)
            at = datetime.combine(due, time(0))
            await create_task(
                self.session,
                by=self.by,
                title=action["what"][:500],
                description=f"After {meeting.title}: {outcome}",
                kind="follow_up",
                assignee_id=action.get("owner_id") or self.by.user_id,
                due_at=at,
                dedupe_key=f"investor-meeting-next:{meeting.id}:{number}",
                **subject,
            )
        meeting.action_items = [a["what"] for a in listed]
        first = min((a["due_on"] for a in listed if a.get("due_on")), default=None)
        if first:
            await self._follow_up_on(meeting, first)
        if not held and meeting.external_calendar_id:
            await self._out_of_calendar(meeting, calendar)
        await self.session.flush()
        return meeting

    async def _out_of_calendar(self, meeting: Meeting, calendar: Any) -> None:
        """Cancel the event. What was recorded stands even if Google cannot be reached."""
        tell = bool(meeting.invited) and self.by.can(f"{area_of(meeting)}.approve")
        try:
            if calendar is None:
                raise GmailAuthError("Google is not connected")
            await calendar.cancel(meeting.external_calendar_id, tell_guests=tell)
        except (GmailAuthError, GmailTransientError) as exc:
            await create_task(
                self.session,
                by=self.by,
                title=f"Remove from Google Calendar: {meeting.title}"[:500],
                description=str(exc),
                kind="meeting",
                assignee_id=self.by.user_id,
                due_at=utcnow(),
                dedupe_key=f"meeting-uncalendar:{meeting.id}",
                **self._subject(meeting),
            )

    async def _follow_up_on(self, meeting: Meeting, day: date) -> None:
        target = await self.session.get(InvestorTarget, meeting.target_id or 0)
        if target:
            target.next_action_at = datetime.combine(day, time(0))
        lead = await self.session.get(SalesLead, meeting.lead_id or 0)
        if lead:
            lead.next_follow_up_on = day

    @staticmethod
    def _subject(meeting: Meeting) -> dict[str, str]:
        for kind, value in (
            ("sales_opportunity", meeting.opportunity_id),
            ("sales_lead", meeting.lead_id),
            ("sales_account", meeting.account_id),
            ("investor_target", meeting.target_id),
        ):
            if value:
                return {"subject_type": kind, "subject_id": str(value)}
        return {}

    async def _close_customer(self, meeting: Meeting, held: bool, outcome: str) -> None:
        if meeting.outcome_note:
            raise MeetingError("The outcome of this meeting is already recorded")
        if held and meeting.starts_at > utcnow():
            raise MeetingError("This meeting has not happened yet")
        meeting.outcome_note = outcome
        if held:
            Pipeline(self.session, self.by).log(
                meeting.account_id,
                ActivityKind.MEETING,
                f"{meeting.title}: {outcome}",
                lead_id=meeting.lead_id,
                opportunity_id=meeting.opportunity_id,
            )
        else:
            meeting.status = MeetingStatus.CANCELLED
        record(
            self.session,
            self.by,
            "meeting.closed",
            "investor_meeting",
            meeting.id,
            {"held": {"to": held}},
            outcome,
        )

    # -- preparing for it --------------------------------------------------

    async def prepare(self, meeting: Meeting) -> dict[str, Any]:
        """A sheet made only of recorded facts, saying which of them are checked."""
        self.by.require(f"{area_of(meeting)}.read")
        sheet = await (self._customer if meeting.account_id else self._investor)(meeting)
        profile = await load_profile(self.session, self.settings)
        sheet["we_can_say"] = [
            f"{CATALOGUE[k][0]}: {_plain(f.value)}"
            for k, f in profile.facts.items()
            if f.verified and k != "prior_support"
        ] + list(await verified_claims(self.session))
        sheet["do_not_claim"] = [
            f"{CATALOGUE[k][0]}: recorded as {f.status.value}, not verified"
            for k, f in profile.facts.items()
            if not f.verified
        ]
        file = await self.session.get(DataRoomFile, meeting.deck_file_id or 0)
        sheet["deck"] = (
            {"title": file.title, "filename": file.filename, "version": file.sha256[:12]}
            if file
            else None
        )
        return sheet

    async def _investor(self, meeting: Meeting) -> dict[str, Any]:
        target = await self.session.get(InvestorTarget, meeting.target_id or 0)
        if target is None:
            return {"who": [], "known": [], "said": [], "ask": [], "open": []}
        brief = await InvestorDesk(self.session, self.by, self.settings).brief(target)
        facts = brief["facts"]
        ask = [
            question
            for keys, question in (
                (("cheque_min", "cheque_max"), "What size of investment do you usually make?"),
                (("stages",), "At which stage do you invest?"),
                (("sectors", "thesis"), "What do you look for in industrial technology?"),
                (("application_process",), "How do you decide, who is involved and how long "
                                           "does it take?"),
                (("related_portfolio",), "Have you invested in anything close to what we do?"),
            )
            if not any(k in facts and facts[k].is_verified for k in keys)
        ]  # fmt: skip
        return {
            "about": brief["firm"].name if brief["firm"] else None,
            "stage": target.stage.value,
            "who": [f"{p.full_name}, {p.title or 'role not recorded'}" for p in brief["people"]],
            "known": [
                f"{k.replace('_', ' ').capitalize()}: {_plain(f.value)}"
                f" ({'verified' if f.is_verified else 'NOT CHECKED'})"
                for k, f in facts.items()
            ],
            "said": [_said(a) for a in brief["timeline"][:8]],
            "ask": ask,
            "open": [f"They asked for: {d.item}" for d in brief["diligence"] if not d.provided_at]
            + brief["gaps"],
        }

    async def _customer(self, meeting: Meeting) -> dict[str, Any]:
        account = await self.session.get(SalesAccount, meeting.account_id)
        lead = await self.session.get(SalesLead, meeting.lead_id or 0)
        opportunity = await self.session.get(SalesOpportunity, meeting.opportunity_id or 0)

        async def rows(model, *where, order, limit=50):
            found = await self.session.scalars(
                select(model).where(*where).order_by(order).limit(limit)
            )
            return list(found.unique())

        contacts = await rows(
            SalesContact, SalesContact.account_id == account.id, order=SalesContact.id
        )
        said = await rows(
            SalesActivity,
            SalesActivity.account_id == account.id,
            order=SalesActivity.occurred_at.desc(),
            limit=8,
        )
        wanted = or_(
            CustomerRequirement.lead_id == (lead.id if lead else 0),
            CustomerRequirement.opportunity_id == (opportunity.id if opportunity else 0),
        )
        requirements = await rows(CustomerRequirement, wanted, order=CustomerRequirement.id)
        sites = await rows(
            SiteAssessment, SiteAssessment.account_id == account.id, order=SiteAssessment.id
        )
        documents = (
            await rows(
                SalesDocument,
                SalesDocument.opportunity_id == opportunity.id,
                order=SalesDocument.id.desc(),
            )
            if opportunity
            else []
        )
        about = opportunity or lead
        budget = getattr(about, "confirmed_budget", None)
        known = [
            ("Industry", account.industry),
            ("Place", ", ".join(filter(None, [account.city, account.country]))),
            ("Use", lead.use_case if lead else None),
            ("Budget they confirmed", f"{about.currency} {budget:,.2f}" if budget else None),
            ("Technical feasibility", opportunity.feasibility.value.replace("_", " ")
             if opportunity else None),
        ]  # fmt: skip
        ask = [
            question
            for missing, question in (
                (not budget, "Is there a budget for this, and in which year?"),
                (not requirements, "What exactly must the work achieve, and how is it judged?"),
                (
                    not any(c.buying_role.value == "decision_maker" for c in contacts),
                    "Who decides, and who else needs to agree?",
                ),
                (not sites, "When could we see the site, and what are its safety rules?"),
                (
                    not (opportunity and opportunity.competitors),
                    "How is this done today, and who else are you speaking to?",
                ),
            )
            if missing
        ]
        return {
            "about": account.name,
            "stage": about.stage.value if about else None,
            "who": [
                f"{c.full_name}, {c.title or 'role not recorded'} "
                f"({c.buying_role.value.replace('_', ' ')})"
                for c in contacts
            ],
            "known": [f"{k}: {v}" for k, v in known if v]
            + [f"They need: {r.description}" for r in requirements],
            "said": [_said(a) for a in said],
            "ask": ask,
            "open": [
                f"Requirement not confirmed as possible: {r.description}"
                for r in requirements
                if r.can_meet.value == "to_check"
            ]
            + [f"Site assessment to do: {s.site_name}" for s in sites if not s.outcome]
            + [f"{d.number} is {d.state.value.replace('_', ' ')}" for d in documents[:3]],
        }


def _plain(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def _said(entry: Any) -> str:
    kind = entry.kind.value.replace("_", " ")
    return f"{entry.occurred_at:%d %b %Y}, {kind}: {entry.summary[:300]}"
