"""Meetings with investors and customers. Each caller sees only their own side's."""

from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field
from sqlalchemy import select

from src.compliance.service import today
from src.config.settings import get_settings
from src.core.audit import json_safe
from src.core.models import User
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    In,
    Short,
    Text,
    find,
    mailbox,
    out,
    refusals,
    sent,
)
from src.database.models import InvestorMeeting, InvestorTarget
from src.database.types import utcnow
from src.integrations.calendar import GoogleCalendar
from src.integrations.gmail import GmailAuthError
from src.meetings.service import Meetings, area_of
from src.sales.models import SalesLead, SalesOpportunity
from src.utils.reading import promises

router = APIRouter(prefix="/api/meetings", tags=["meetings"])

Reason = Annotated[str, Field(min_length=1, max_length=5000)]


class MeetingIn(In):
    #: Exactly one of these says whom it is with.
    target_id: int | None = None
    lead_id: int | None = None
    opportunity_id: int | None = None
    contact_ids: Annotated[list[int], Field(max_length=50)] = []
    title: Short
    starts_at: datetime
    ends_at: datetime
    location: Annotated[str, Field(max_length=300)] | None = None
    agenda: Text | None = None


class MeetingPatch(In):
    title: Short | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    location: Annotated[str, Field(max_length=300)] | None = None
    agenda: Text | None = None
    notes: Text | None = None
    deck_file_id: int | None = None


class CalendarIn(In):
    #: Who gets an invitation by email. Nobody, unless named here.
    invite: Annotated[list[int], Field(max_length=50)] = []


class ActionIn(In):
    what: Short
    owner_id: int | None = None
    due_on: date | None = None


class OutcomeIn(In):
    held: bool
    outcome: Reason
    actions: Annotated[list[ActionIn], Field(max_length=20)] = []


def _naive(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def calendar() -> GoogleCalendar:
    return GoogleCalendar(mailbox())


def _service(session, caller) -> Meetings:
    return Meetings(session, caller, get_settings())


def meeting_out(item: InvestorMeeting, **extra: Any) -> dict[str, Any]:
    return out(item, area=area_of(item), **extra)


async def _meeting(session, caller, meeting_id: int) -> InvestorMeeting:
    item = await session.get(InvestorMeeting, meeting_id)
    if item is None or not caller.can(f"{area_of(item)}.read"):
        raise HTTPException(status_code=404, detail=f"No meeting {meeting_id}")
    return item


@router.get("")
async def list_meetings(session: Session, caller: Caller, everything: bool = False):
    """Coming meetings and those without a recorded outcome, or all of them."""
    since = None if everything else utcnow()
    rows = await _service(session, caller).listed(since=since)
    return {"total": len(rows), "items": [meeting_out(m) for m in rows]}


@router.post("", status_code=201)
async def add_meeting(payload: MeetingIn, session: Session, caller: Caller):
    """Record a meeting that was agreed. This puts nothing in a calendar."""
    given = [k for k in ("target_id", "lead_id", "opportunity_id") if getattr(payload, k)]
    if len(given) != 1:
        raise HTTPException(status_code=422, detail="Say whom the meeting is with, once")
    values = payload.model_dump(exclude={"target_id", "lead_id", "opportunity_id", "contact_ids"})
    values |= {k: _naive(values[k]) for k in ("starts_at", "ends_at")}
    service = _service(session, caller)
    async with refusals():
        if payload.target_id:
            target = await find(session, InvestorTarget, payload.target_id)
            item = await service.with_investor(target, **values)
        else:
            about = (
                {"lead": await find(session, SalesLead, payload.lead_id)}
                if payload.lead_id
                else {"opportunity": await find(session, SalesOpportunity, payload.opportunity_id)}
            )
            item = await service.with_customer(**about, contact_ids=payload.contact_ids, **values)
        await session.commit()
        await session.refresh(item)
    return meeting_out(item)


@router.get("/free-times")
async def free_times(
    session: Session,
    caller: Caller,
    day: date,
    days: Annotated[int, Query(ge=1, le=14)] = 5,
    minutes: Annotated[int, Query(ge=15, le=240)] = 30,
):
    """Open times in working hours, from Google Calendar and our own meetings."""
    if not (caller.can("sales.write") or caller.can("fundraising.write")):
        raise HTTPException(status_code=403, detail="Needs sales.write or fundraising.write")
    async with refusals():
        found = await _service(session, caller).free_times(
            calendar(), day, days=days, minutes=minutes
        )
    return {"items": [{"starts_at": a.isoformat(), "ends_at": b.isoformat()} for a, b in found]}


@router.get("/{meeting_id}")
async def get_meeting(meeting_id: int, session: Session, caller: Caller):
    """The meeting, and a preparation sheet made of recorded facts."""
    item = await _meeting(session, caller, meeting_id)
    return meeting_out(item, sheet=await _service(session, caller).prepare(item))


@router.patch("/{meeting_id}")
async def change_meeting(meeting_id: int, payload: MeetingPatch, session: Session, caller: Caller):
    item = await _meeting(session, caller, meeting_id)
    values = sent(payload, "title", "starts_at", "ends_at")
    values |= {k: _naive(values[k]) for k in ("starts_at", "ends_at") if k in values}
    async with refusals():
        await _service(session, caller).update(item, values)
        await session.commit()
        await session.refresh(item)
    return meeting_out(item)


@router.post("/{meeting_id}/calendar")
async def put_in_calendar(meeting_id: int, payload: CalendarIn, session: Session, caller: Caller):
    """Put it in Google Calendar. Inviting anyone needs approval rights."""
    item = await _meeting(session, caller, meeting_id)
    async with refusals():
        await _service(session, caller).to_calendar(item, calendar(), payload.invite)
        await session.commit()
        await session.refresh(item)
    return meeting_out(item)


@router.get("/{meeting_id}/promises")
async def read_promises(meeting_id: int, session: Session, caller: Caller):
    """What people said they would do, as far as the notes say it plainly."""
    item = await _meeting(session, caller, meeting_id)
    rows = await session.execute(select(User.id, User.full_name).where(User.is_active))
    return {"items": json_safe(promises(item.notes or "", today(), [tuple(r) for r in rows]))}


@router.post("/{meeting_id}/outcome")
async def record_outcome(meeting_id: int, payload: OutcomeIn, session: Session, caller: Caller):
    """What was said, and a task for each thing agreed."""
    item = await _meeting(session, caller, meeting_id)
    async with refusals():
        try:
            google = calendar() if item.external_calendar_id else None
        except GmailAuthError:
            google = None
        await _service(session, caller).close(item, **payload.model_dump(), calendar=google)
        await session.commit()
        await session.refresh(item)
    return meeting_out(item)
