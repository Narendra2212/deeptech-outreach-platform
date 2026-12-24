"""Things a person should hear about: money, chances, and what waits too long.

Everything here is a notice inside the application. Nothing is sent outside,
and each matter is told once for each cause.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.constants import MeetingStatus, OpportunityType
from src.config.settings import Settings
from src.core.enums import ApprovalState
from src.core.models import ApprovalRequest, Notification, User, WorkItem
from src.core.work import CLOSED, create_task, notify, notify_permission, notify_user_named
from src.database.models import InvestorMeeting, InvestorTarget, Opportunity
from src.database.types import utcnow
from src.grants.eligibility import Outcome
from src.grants.models import GrantApplication
from src.grants.programmes import eligibility_of
from src.outreach.people import SYSTEM
from src.reports.models import WeeklyReport
from src.sales.models import SalesLead, SalesOpportunity
from src.spending.models import Bill, BillState, BudgetLine, BudgetState, RecurringCost
from src.spending.outlook import month_of
from src.spending.service import outlook, usage

NEARLY = Decimal("0.8")
SHORT_MONTHS = Decimal(6)
GOOD_MATCH = 60
FRESH = timedelta(days=14)
#: Days an approval has waited when its approvers hear of it again.
REMIND = (2, 5, 10)
TELL_ASKER = 5
#: Backups run each night. A little over a day means that one is missing.
BACKUP_AGE = timedelta(hours=26)


async def watch(
    session: AsyncSession, settings: Settings, *, now: datetime | None = None
) -> dict[str, Any]:
    now = now or utcnow()
    on = now.replace(tzinfo=UTC).astimezone(ZoneInfo(settings.company_timezone)).date()
    counts: Counter = Counter()
    await _budgets(session, counts)
    await _runway(session, on, counts)
    await _missing_bills(session, on, counts)
    await _grants(session, settings, now, on, counts)
    await _approvals(session, now, counts)
    await _meetings(session, now, counts)
    await _report(session, now, counts)
    if settings.is_production:
        await _backups(session, settings, now, on, counts)
    return dict(counts)


async def _budgets(session: AsyncSession, counts: Counter) -> None:
    used = await usage(session, "budget_line_id")
    for line in (await session.scalars(select(BudgetLine).where(BudgetLine.id.in_(used)))).unique():
        if line.budget.state != BudgetState.ACTIVE or line.amount <= 0:
            continue
        gone = used[line.id]["committed"] + used[line.id]["billed"]
        if gone < line.amount * NEARLY:
            continue
        over = gone > line.amount
        says = (
            "has passed its budget" if over else f"has used {gone / line.amount:.0%} of its budget"
        )
        counts["budgets"] += await notify_permission(
            session,
            # A private budget is for those who see the finances.
            "finance.read" if line.budget.confidential else "spending.write",
            kind="spending", message=f"{line.budget.name}: {line.category} {says}",
            link=f"#/spending/budgets/{line.budget_id}",
            # A new amount makes it a new matter.
            dedupe_key=f"budget:{line.id}:{line.amount}:{'over' if over else 'near'}",
        )  # fmt: skip


async def _runway(session: AsyncSession, on: date, counts: Counter) -> None:
    for held in (await outlook(session))["currencies"]:
        months = held["runway_months"]
        if months is None or Decimal(months) >= SHORT_MONTHS:
            continue
        counts["runway"] += await notify_permission(
            session, "finance.read", kind="spending",
            message=f"By the recorded plans, the money in {held['currency']} lasts about "
                    f"{months} months. Money not yet received is not counted.",
            link="#/spending/cash", dedupe_key=f"runway:{held['currency']}:{on:%Y-%m}",
        )  # fmt: skip


async def _missing_bills(session: AsyncSession, on: date, counts: Counter) -> None:
    """From the 6th, a monthly cost of last month without a bill is asked about."""
    if on.day < 6:
        return
    end = on.replace(day=1) - timedelta(days=1)
    start = end.replace(day=1)
    billed = exists().where(
        Bill.recurring_id == RecurringCost.id, Bill.state != BillState.VOID,
        Bill.billed_on.between(start, end),
    )  # fmt: skip
    for cost in await session.scalars(
        select(RecurringCost).where(
            RecurringCost.starts_on <= end,
            or_(RecurringCost.ends_on.is_(None), RecurringCost.ends_on >= start),
            ~billed,
        )
    ):
        counts["missing_bills"] += await notify_permission(
            session, "finance.write", kind="spending",
            message=f"No bill for {cost.name} is recorded for {end:%B}",
            link="#/spending/bills", dedupe_key=f"missing-bill:{cost.id}:{month_of(end)}",
        )  # fmt: skip


async def _grants(
    session: AsyncSession, settings: Settings, now: datetime, on: date, counts: Counter
) -> None:
    applied = exists().where(GrantApplication.opportunity_id == Opportunity.id)
    rows = list(
        await session.scalars(
            select(Opportunity).where(
                Opportunity.opportunity_type == OpportunityType.GRANT,
                Opportunity.is_active,
                Opportunity.created_at >= now - FRESH,
                Opportunity.opportunity_score >= GOOD_MATCH,
                or_(Opportunity.is_rolling, Opportunity.application_closes >= on),
                ~applied,
            )
        )
    )
    fits = await eligibility_of(session, rows, settings) if rows else {}
    for row in rows:
        if fits[row.id].outcome == Outcome.INELIGIBLE:
            continue
        closes = f", closes {row.application_closes:%d %b}" if row.application_closes else ""
        counts["grants"] += await notify_permission(
            session, "fundraising.write", kind="grant",
            message=f"May suit us: {row.name}{closes}. Check the rules at the source."[:1000],
            link="#/grants/found", dedupe_key=f"grant-match:{row.id}",
        )  # fmt: skip


async def _approvals(session: AsyncSession, now: datetime, counts: Counter) -> None:
    """Nobody is overruled: it is only said again."""
    for request in await session.scalars(
        select(ApprovalRequest).where(
            ApprovalRequest.state == ApprovalState.PENDING,
            ApprovalRequest.created_at <= now - timedelta(days=min(REMIND)),
        )
    ):
        waited = (now - request.created_at).days
        step = max(d for d in REMIND if d <= waited)
        counts["approvals"] += await notify_permission(
            session, request.permission, kind="approval",
            message=f"Still waiting for a decision after {waited} days: {request.summary}"[:1000],
            link="#/inbox", dedupe_key=f"approval:{request.id}:again:{step}",
            exclude=None if request.allow_self_approval else request.requested_by,
        )  # fmt: skip
        if waited >= TELL_ASKER:
            counts["askers"] += await notify_user_named(
                session, request.requested_by, kind="approval",
                message=f"No decision yet after {waited} days: {request.summary}"[:1000],
                link="#/inbox", dedupe_key=f"approval:{request.id}:asker",
            )  # fmt: skip


async def _meetings(session: AsyncSession, now: datetime, counts: Counter) -> None:
    """A meeting that is over and says nothing about what came of it."""
    owner = func.coalesce(InvestorTarget.owner_id, SalesOpportunity.owner_id, SalesLead.owner_id)
    started = utcnow()
    for meeting, who in await session.execute(
        select(InvestorMeeting, owner)
        .outerjoin(InvestorTarget, InvestorTarget.id == InvestorMeeting.target_id)
        .outerjoin(SalesOpportunity, SalesOpportunity.id == InvestorMeeting.opportunity_id)
        .outerjoin(SalesLead, SalesLead.id == InvestorMeeting.lead_id)
        .where(
            InvestorMeeting.ends_at.between(now - timedelta(days=14), now - timedelta(hours=2)),
            InvestorMeeting.status != MeetingStatus.CANCELLED,
            InvestorMeeting.outcome_note.is_(None),
        )
    ):
        task = await create_task(
            session, by=SYSTEM, title=f"Record what came of: {meeting.title}"[:500],
            kind="follow_up", subject_type="investor_meeting", subject_id=str(meeting.id),
            dedupe_key=f"follow-up:outcome:{meeting.id}", assignee_id=who,
            due_at=now + timedelta(days=1),
        )  # fmt: skip
        counts["meetings"] += task.created_at >= started


async def _report(session: AsyncSession, now: datetime, counts: Counter) -> None:
    report = await session.scalar(
        select(WeeklyReport).order_by(WeeklyReport.week_start.desc()).limit(1)
    )
    if report and not report.reviewed_at and (now.date() - report.week_end).days >= 3:
        counts["reports"] += await notify_permission(
            session, "reports.approve", kind="report",
            message=f"The weekly report up to {report.week_end:%d %b} is not reviewed yet",
            link=f"#/weekly/{report.id}", dedupe_key=f"weekly-report:{report.id}:again",
        )  # fmt: skip


def last_backup(settings: Settings) -> datetime | None:
    """When the server last made a backup that restored and was copied away."""
    try:
        said = json.loads(Path(settings.backup_status_file).read_text())["last_ok"]
        return datetime.fromisoformat(said).astimezone(UTC).replace(tzinfo=None)
    except (OSError, ValueError, KeyError, TypeError):
        return None


async def _backups(
    session: AsyncSession, settings: Settings, now: datetime, on: date, counts: Counter
) -> None:
    """A backup that stops is silent, so this says it again every day."""
    last = last_backup(settings)
    if last and now.replace(tzinfo=None) - last <= BACKUP_AGE:
        return
    says = f"The last good backup is from {last:%d %b %H:%M} UTC" if last else "There is no backup"
    counts["backups"] += await notify_permission(
        session, "settings.write", kind="system",
        message=f"{says}. If the server is lost, everything since then is lost. "
                "Ask whoever looks after the server.",
        link="#/automations", dedupe_key=f"backup:{on}",
    )  # fmt: skip


async def morning_brief(
    session: AsyncSession, settings: Settings, *, now: datetime | None = None
) -> dict[str, int]:
    """One line for each person who has something today."""
    now = now or utcnow()
    zone = ZoneInfo(settings.company_timezone)
    on = now.replace(tzinfo=UTC).astimezone(zone).date()
    start, end = (
        datetime.combine(on + timedelta(days=n), time(), zone).astimezone(UTC).replace(tzinfo=None)
        for n in (0, 1)
    )
    pending = list(
        await session.scalars(
            select(ApprovalRequest).where(ApprovalRequest.state == ApprovalState.PENDING)
        )
    )
    meetings = list(
        await session.scalars(
            select(InvestorMeeting).where(
                InvestorMeeting.starts_at >= start, InvestorMeeting.starts_at < end,
                InvestorMeeting.status != MeetingStatus.CANCELLED,
            )
        )
    )  # fmt: skip
    told = 0
    for user in list(await session.scalars(select(User).where(User.is_active))):
        may = user.permissions
        open_ = WorkItem.assignee_id == user.id, WorkItem.state.not_in(CLOSED)
        due, late = (
            await session.execute(
                select(
                    func.count().filter(WorkItem.due_at >= start, WorkItem.due_at < end),
                    func.count().filter(WorkItem.due_at < start),
                ).where(*open_)
            )
        ).one()
        decide = sum(
            r.permission in may
            and (r.allow_self_approval or r.requested_by != user.email)
            and all(d.decided_by != user.email for d in r.decisions)
            for r in pending
        )
        seen = sum(("sales.read" if m.account_id else "fundraising.read") in may for m in meetings)
        parts = [
            f"{n} {one if n == 1 else many}"
            for n, one, many in (
                (late, "late task", "late tasks"), (due, "task due", "tasks due"),
                (decide, "decision waiting", "decisions waiting"),
                (seen, "meeting", "meetings"),
            )
            if n
        ]  # fmt: skip
        if parts:
            told += await notify(
                session, user.id, kind="brief", message=f"Today: {', '.join(parts)}",
                link="#/overview", dedupe_key=f"brief:{on}",
            )  # fmt: skip
    return {"told": told}


async def mail_briefs(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    """The same line by mail, for colleagues who asked for it. Each is tried once."""
    from src.core.account_mail import address_of, can_mail, deliver, write

    if not can_mail(settings):
        return {"skipped": True, "reason": "Mail or PUBLIC_BASE_URL is not set up"}
    on = utcnow().replace(tzinfo=UTC).astimezone(ZoneInfo(settings.company_timezone)).date()
    rows = await session.execute(
        select(User, Notification)
        .join(Notification, Notification.user_id == User.id)
        .where(User.is_active, User.wants_mail, User.email_verified_at.is_not(None),
               Notification.dedupe_key == f"brief:{on}")
    )  # fmt: skip
    letters = []
    for user, brief in rows.all():
        # Noted and saved first, so that a crash cannot send it twice.
        if user.may_sign_in and await notify(
            session, user.id, kind="mail", message="The brief was sent by email",
            dedupe_key=f"brief-mail:{on}",
        ):  # fmt: skip
            letters.append(write(settings, user.email, "Your day", brief.message,
                                 address_of(settings, "overview"),
                                 "You can switch this off under My account."))  # fmt: skip
    await session.execute(
        update(Notification)
        .where(Notification.dedupe_key == f"brief-mail:{on}")
        .values(read_at=utcnow())
    )
    await session.commit()
    sent = [await deliver(letter) for letter in letters]
    return {"sent": sum(sent), "failed": len(sent) - sum(sent)}
