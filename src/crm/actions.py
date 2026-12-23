"""My next actions: everything waiting for one person, in one order."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.automation.models import AutomationRun, RunState
from src.config.constants import DispatchStatus, MeetingStatus, MessageState
from src.core.enums import ApprovalState
from src.core.identity import Principal
from src.core.models import ApprovalRequest, WorkItem
from src.core.work import CLOSED, visible_tasks
from src.database.models import InvestorMeeting, OutreachMessage, SendLedger
from src.database.types import utcnow

#: Where the record behind an approval or a task is shown.
PAGES = {
    "campaign": "campaigns",
    "grant_application": "grants/applications",
    "investor_target": "fundraising/targets",
    "investor_firm": "fundraising/investors",
    "sales_account": "sales/accounts",
    "sales_lead": "sales/leads",
    "sales_opportunity": "sales/opportunities",
    "investor_meeting": "meetings",
    "content_output": "marketing/outputs",
}


def page_of(kind: str | None, record_id: Any) -> str:
    return f"#/{PAGES[kind]}/{record_id}" if kind in PAGES and record_id else "#/inbox"


async def next_actions(
    session: AsyncSession, by: Principal, *, now: datetime | None = None, days: int = 14
) -> list[dict[str, Any]]:
    """What this person should do next: late first, then by date, then undated."""
    now = now or utcnow()
    found: list[dict[str, Any]] = []

    def add(kind: str, title: str, why: str, link: str, due: datetime | None = None) -> None:
        late = bool(due and due < now)
        found.append(
            {"kind": kind, "title": title, "why": why, "link": link, "due_at": due, "late": late}
        )

    areas = [a for a in ("fundraising", "sales") if by.can(f"{a}.read")]
    if by.verified:
        for request in await session.scalars(
            select(ApprovalRequest)
            .where(
                ApprovalRequest.state == ApprovalState.PENDING,
                ApprovalRequest.permission.in_(by.permissions),
                or_(
                    ApprovalRequest.requested_by != by.name,
                    ApprovalRequest.allow_self_approval.is_(True),
                ),
            )
            .order_by(ApprovalRequest.id)
        ):
            add("approval", request.summary, f"{request.requested_by} asks for your approval",
                "#/inbox")  # fmt: skip

    until = now + timedelta(days=days)
    for task in await session.scalars(
        visible_tasks(by)
        .where(
            WorkItem.state.not_in(CLOSED),
            or_(WorkItem.assignee_id == by.user_id, WorkItem.assignee_id.is_(None)),
            or_(WorkItem.due_at.is_(None), WorkItem.due_at <= until),
        )
        .order_by(WorkItem.due_at.asc().nulls_last(), WorkItem.id)
        .limit(200)
    ):
        add("task", task.title, "Yours" if task.assignee_id else "Nobody has taken this",
            page_of(task.subject_type, task.subject_id), task.due_at)  # fmt: skip

    if areas:
        meetings = select(InvestorMeeting).where(
            InvestorMeeting.outcome_note.is_(None),
            InvestorMeeting.status != MeetingStatus.CANCELLED,
            InvestorMeeting.starts_at <= until,
        )
        if "sales" not in areas:
            meetings = meetings.where(InvestorMeeting.account_id.is_(None))
        if "fundraising" not in areas:
            meetings = meetings.where(InvestorMeeting.account_id.is_not(None))
        for meeting in await session.scalars(meetings.order_by(InvestorMeeting.starts_at)):
            past = meeting.ends_at < now
            add("meeting", meeting.title, "Record what came of it" if past else "Coming up",
                f"#/meetings/{meeting.id}", meeting.ends_at if past else meeting.starts_at)  # fmt: skip

    for area in areas:
        mine = (
            OutreachMessage.sales_contact_id.is_not(None)
            if area == "sales"
            else OutreachMessage.sales_contact_id.is_(None)
        )
        link = f"#/{area}/messages"
        if by.verified and by.can(f"{area}.approve"):
            drafts = await session.scalars(
                select(OutreachMessage)
                .where(
                    mine,
                    OutreachMessage.state == MessageState.DRAFT,
                    OutreachMessage.campaign_recipient_id.is_(None),
                )
                .order_by(OutreachMessage.id)
                .limit(50)
            )
            for draft in drafts:
                add("message", f"{draft.subject}", f"Draft to {draft.recipient_address} to check",
                    link)  # fmt: skip
        if by.can(f"{area}.write"):
            unclear = await session.scalars(
                select(OutreachMessage)
                .join(SendLedger, SendLedger.message_id == OutreachMessage.id)
                .where(mine, SendLedger.dispatch_status == DispatchStatus.AMBIGUOUS)
            )
            for message in unclear:
                add("message", message.subject, "It is unclear whether this was sent. Look in the "
                    "Sent folder and say so.", link, now)  # fmt: skip

    if by.can("marketing.write"):
        from src.marketing.service import due_to_publish

        for output, why in await due_to_publish(session, until.date()):
            due = datetime.combine(output.planned_on, datetime.max.time())
            add("content", output.title or output.run.topic, why,
                f"#/marketing/outputs/{output.id}", due)  # fmt: skip

    if by.can("settings.write"):
        for run in await session.scalars(
            select(AutomationRun).where(AutomationRun.state == RunState.DEAD)
        ):
            add("automation", f"Automation failed: {run.job}", (run.error or "")[:200],
                "#/automations/problems", run.finished_at)  # fmt: skip

    found.sort(key=lambda a: (not a["late"], a["due_at"] is None, a["due_at"] or now))
    return found
