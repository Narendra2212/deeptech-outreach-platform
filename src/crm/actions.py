"""My next actions: everything waiting for one person, in one order."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.automation.jobs import JOBS
from src.automation.models import AutomationRun, RunState
from src.config.constants import DispatchStatus, MeetingStatus, MessageState
from src.core.enums import ApprovalState, WorkState
from src.core.identity import Principal
from src.core.models import ApprovalRequest, WorkItem
from src.core.work import CLOSED, visible_tasks
from src.database.models import InvestorMeeting, OutreachMessage, SendLedger
from src.database.types import utcnow

#: Where the record behind an approval or a task is shown.
PAGES = {
    "campaign": "campaigns",
    "grant_application": "grants/applications",
    "fundraising_round": "fundraising/rounds",
    "investor_target": "fundraising/targets",
    "investor_firm": "fundraising/investors",
    "sales_account": "sales/accounts",
    "sales_lead": "sales/leads",
    "sales_opportunity": "sales/opportunities",
    "investor_meeting": "meetings",
    "content_output": "marketing/outputs",
    "milestone": "projects/milestones",
    "project": "projects",
    "task": "tasks",
    "budget": "spending/budgets",
    "purchase": "spending/purchases",
    "bill": "spending/bills",
    "company_document": "documents",
    "tax_paper": "tax/papers",
}


async def _company_actions(session: AsyncSession, by: Principal, until: datetime, add: Any) -> None:
    """Approved steps nobody carried out yet, and bills to pay."""
    from src.compliance.service import end_of
    from src.documents.service import SIGN
    from src.projects.service import COMPLETE
    from src.spending import service as spending
    from src.tax.service import PAPER

    steps = {
        COMPLETE: ("projects.write", "The proof was accepted. Record it as finished"),
        spending.BUDGET: ("spending.write", "Approved. Put it into force"),
        spending.PURCHASE: ("spending.write", "Approved. Place the order and record it"),
        SIGN: ("documents.write", "Approved. Have it signed and file the signed copy"),
        PAPER: ("tax.write", "Approved. Close the month"),
        spending.BILL: ("finance.write", "Approved. Pay it at the bank and record it"),
    }
    for action, (needed, what) in steps.items():
        if by.can(needed):
            for kind, item_id, summary, asker in await spending.approved_waiting(session, [action]):
                # Each carries out what they asked for. Payments are for finance.
                if asker == by.name or needed == "finance.write":
                    add("approved", summary, what, page_of(kind, item_id))
    if by.can("finance.write"):
        from src.banking.service import waiting

        count, _ = await waiting(session)
        if count:
            add("bank", f"{count} bank lines to explain", "Nothing recorded fits them",
                "#/banking")  # fmt: skip
        for bill in await spending.bills_due(session, until.date(), by):
            add("bill", f"{bill.vendor}, {bill.number}", "Bill to pay",
                page_of("bill", bill.id), end_of(bill.due_on or bill.billed_on))  # fmt: skip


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
            or_(
                WorkItem.assignee_id == by.user_id,
                WorkItem.assignee_id.is_(None),
                and_(WorkItem.reviewer_id == by.user_id, WorkItem.state == WorkState.REVIEW),
            ),
            or_(WorkItem.due_at.is_(None), WorkItem.due_at <= until),
        )
        .order_by(WorkItem.due_at.asc().nulls_last(), WorkItem.id)
        .limit(200)
    ):
        why = "Yours" if task.assignee_id else "Nobody has taken this"
        if task.reviewer_id == by.user_id and task.state == WorkState.REVIEW:
            why = "Please check this"
        link = page_of(task.subject_type, task.subject_id)
        add("task", task.title, why,
            f"#/tasks/{task.id}" if link == "#/inbox" else link, task.due_at)  # fmt: skip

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

    await _company_actions(session, by, until, add)

    if by.can("settings.write"):
        # A job that was removed has nothing left to put right.
        for run in await session.scalars(
            select(AutomationRun).where(
                AutomationRun.state == RunState.DEAD, AutomationRun.job.in_(JOBS)
            )
        ):
            add("automation", f"Automation failed: {run.job}", (run.error or "")[:200],
                "#/automations/problems", run.finished_at)  # fmt: skip

    found.sort(key=lambda a: (not a["late"], a["due_at"] is None, a["due_at"] or now))
    return found
