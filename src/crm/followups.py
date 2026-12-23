"""Dates and silences that call for a person, turned into tasks.

Each task is raised once for each cause: the same date, document or stage never
raises a second one. Nothing here writes to anyone outside.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import TERMINAL_TARGET_STAGES, MeetingStatus
from src.config.settings import Settings
from src.core.work import create_task
from src.database.models import (
    DiligenceRequest,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
)
from src.database.types import utcnow
from src.grants.models import GrantApplication, GrantState
from src.outreach.people import SYSTEM
from src.sales.enums import DocumentState, LeadStage, OpportunityStage
from src.sales.models import SalesActivity, SalesDocument, SalesLead, SalesOpportunity

NO_ANSWER_DAYS = 7
STALLED_DAYS = 21
GRANT_DAYS = 21
MEETING_DAYS = 2


async def raise_follow_ups(
    session: AsyncSession, settings: Settings, *, now: datetime | None = None
) -> dict[str, Any]:
    now = now or utcnow()
    today = datetime.now(ZoneInfo(settings.company_timezone)).date()
    counts = Counter()

    async def task(what: str, title: str, key: str, about: tuple[str, int], **values: Any) -> None:
        due = values.pop("due", now)
        item = await create_task(
            session,
            by=SYSTEM,
            title=title[:500],
            kind="follow_up",
            subject_type=about[0],
            subject_id=str(about[1]),
            dedupe_key=f"follow-up:{key}"[:200],
            due_at=due,
            **values,
        )
        counts[what] += item.created_at >= started

    started = utcnow()

    name = func.coalesce(InvestorFirm.name, InvestorPerson.full_name)
    for target, who in await session.execute(
        select(InvestorTarget, name)
        .outerjoin(InvestorFirm, InvestorFirm.id == InvestorTarget.firm_id)
        .outerjoin(InvestorPerson, InvestorPerson.id == InvestorTarget.person_id)
        .where(
            InvestorTarget.next_action_at <= now,
            InvestorTarget.stage.not_in(TERMINAL_TARGET_STAGES),
        )
    ):
        day = target.next_action_at.date()
        await task("investors", f"Follow up with {who}", f"target:{target.id}:{day}",
                   ("investor_target", target.id), assignee_id=target.owner_id)  # fmt: skip

    for lead in await session.scalars(
        select(SalesLead).where(
            SalesLead.next_follow_up_on <= today,
            SalesLead.stage.not_in([LeadStage.CONVERTED, LeadStage.LOST, LeadStage.NURTURE]),
        )
    ):
        await task("leads", f"Follow up: {lead.title}", f"lead:{lead.id}:{lead.next_follow_up_on}",
                   ("sales_lead", lead.id), assignee_id=lead.owner_id)  # fmt: skip

    for document, owner in await session.execute(
        select(SalesDocument, SalesOpportunity.owner_id)
        .join(SalesOpportunity, SalesOpportunity.id == SalesDocument.opportunity_id)
        .where(
            SalesDocument.state == DocumentState.ISSUED,
            SalesDocument.issued_at <= now - timedelta(days=NO_ANSWER_DAYS),
        )
    ):
        await task("proposals", f"No answer yet to {document.number}: ask the customer",
                   f"document:{document.id}", ("sales_opportunity", document.opportunity_id),
                   assignee_id=owner)  # fmt: skip

    for request, owner in await session.execute(
        select(DiligenceRequest, InvestorTarget.owner_id)
        .join(InvestorTarget, InvestorTarget.id == DiligenceRequest.target_id)
        .where(DiligenceRequest.provided_at.is_(None))
    ):
        await task("diligence", f"An investor asked for: {request.item}",
                   f"diligence:{request.id}", ("investor_target", request.target_id),
                   assignee_id=owner, due=request.due_at or now + timedelta(days=5))  # fmt: skip

    for grant in await session.scalars(
        select(GrantApplication).where(
            GrantApplication.state.in_([GrantState.PREPARING, GrantState.PENDING_APPROVAL]),
            GrantApplication.closes_on.between(today, today + timedelta(days=GRANT_DAYS)),
        )
    ):
        due = datetime.combine(grant.closes_on, time(0)) - timedelta(days=3)
        await task("grants", f"{grant.programme} closes on {grant.closes_on:%d %b}: finish it",
                   f"grant:{grant.id}:{grant.closes_on}", ("grant_application", grant.id),
                   assignee_id=grant.owner_id, due=due)  # fmt: skip

    for lead in await session.scalars(
        select(SalesLead).where(
            SalesLead.stage == LeadStage.QUALIFIED, SalesLead.next_follow_up_on.is_(None)
        )
    ):
        await task("qualified", f"Qualified, and no next step yet: {lead.title}",
                   f"qualified:{lead.id}", ("sales_lead", lead.id),
                   assignee_id=lead.owner_id, due=now + timedelta(days=2))  # fmt: skip

    owner = func.coalesce(InvestorTarget.owner_id, SalesOpportunity.owner_id, SalesLead.owner_id)
    for meeting, who in await session.execute(
        select(InvestorMeeting, owner)
        .outerjoin(InvestorTarget, InvestorTarget.id == InvestorMeeting.target_id)
        .outerjoin(SalesOpportunity, SalesOpportunity.id == InvestorMeeting.opportunity_id)
        .outerjoin(SalesLead, SalesLead.id == InvestorMeeting.lead_id)
        .where(
            InvestorMeeting.starts_at.between(now, now + timedelta(days=MEETING_DAYS)),
            InvestorMeeting.status != MeetingStatus.CANCELLED,
        )
    ):
        await task("meetings", f"Prepare for {meeting.title}: read its preparation sheet",
                   f"meeting:{meeting.id}:{meeting.starts_at:%Y-%m-%d}",
                   ("investor_meeting", meeting.id), assignee_id=who,
                   due=meeting.starts_at - timedelta(hours=2))  # fmt: skip

    last = (
        select(SalesActivity.opportunity_id, func.max(SalesActivity.occurred_at).label("at"))
        .group_by(SalesActivity.opportunity_id)
        .subquery()
    )
    quiet_since = func.greatest(func.coalesce(last.c.at, SalesOpportunity.updated_at),
                                SalesOpportunity.updated_at)  # fmt: skip
    for deal, since in await session.execute(
        select(SalesOpportunity, quiet_since)
        .outerjoin(last, last.c.opportunity_id == SalesOpportunity.id)
        .where(
            SalesOpportunity.stage.not_in(
                [OpportunityStage.WON, OpportunityStage.LOST, OpportunityStage.NURTURE]
            ),
            quiet_since <= now - timedelta(days=STALLED_DAYS),
        )
    ):
        await task("stalled", f"Nothing has happened for three weeks: {deal.name}",
                   f"stalled:{deal.id}:{since:%Y-%m-%d}", ("sales_opportunity", deal.id),
                   assignee_id=deal.owner_id)  # fmt: skip
    return dict(counts)
