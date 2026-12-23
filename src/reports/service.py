"""Preparing, reading, commenting on and reviewing the weekly report."""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.settings import Settings
from src.core.audit import json_safe, record
from src.core.identity import Principal
from src.core.models import User
from src.core.permissions import permissions_for
from src.core.work import notify, notify_permission
from src.database.types import utcnow
from src.reports.models import ReportComment, WeeklyReport
from src.reports.sections import Builder, Week, open_erp

#: Items shown for one section. The rest are counted, never silently dropped.
SHOWN = 25
#: Local time on Monday from which the last week's report is prepared.
READY_AT = time(7)


class ReportError(ValueError):
    """Something the report does not allow."""


def last_week(settings: Settings, now: datetime | None = None) -> Week:
    return Week.before(now or utcnow(), ZoneInfo(settings.company_timezone))


def _compare(sections: list[dict], before: list[dict]) -> None:
    """Put last week's figure beside this week's."""
    old = {(s["key"], f["key"]): f["value"] for s in before for f in s["figures"]}
    for section in sections:
        for figure in section["figures"]:
            figure["was"] = old.get((section["key"], figure["key"]))


async def _locked(session: AsyncSession, *where: Any) -> WeeklyReport | None:
    return await session.scalar(
        select(WeeklyReport)
        .where(*where)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def prepare(
    session: AsyncSession, by: Principal, settings: Settings, *, now: datetime | None = None
) -> WeeklyReport:
    """Write the last full week's report, or read its figures again.

    A reviewed report is final: what management agreed on must not change.
    """
    week = last_week(settings, now)
    this = WeeklyReport.week_start == week.start
    _check_open(await session.scalar(select(WeeklyReport).where(this)))
    async with open_erp(settings) as erp:
        sections = json_safe(await Builder(session, erp, week, settings).build())
    before = await session.scalar(
        select(WeeklyReport)
        .where(WeeklyReport.week_start < week.start)
        .order_by(WeeklyReport.week_start.desc())
        .limit(1)
    )
    # A gap of several weeks is not "last week".
    recent = before and (week.start - before.week_start).days == 7
    _compare(sections, before.sections if recent else [])

    # Reading ERPNext takes a while, and someone may have reviewed it meanwhile.
    report = await _locked(session, this)
    _check_open(report)
    values = {"as_of": week.now, "prepared_by": by.name, "sections": sections}
    if report:
        for name, value in values.items():
            setattr(report, name, value)
        await session.flush()
        record(session, by, "weekly_report.refreshed", "weekly_report", report.id)
        return report
    report = WeeklyReport(week_start=week.start, week_end=week.end, comments=[], **values)
    session.add(report)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise ReportError("Someone else just prepared this report. Reload the page.") from exc
    record(session, by, "weekly_report.prepared", "weekly_report", report.id)
    await notify_permission(
        session,
        "reports.approve",
        kind="report",
        message=f"The report for {week.start:%d %b} to {week.end:%d %b %Y} is ready to review",
        link=f"#/weekly/{report.id}",
        dedupe_key=f"weekly-report:{report.id}:ready",
    )
    return report


def _check_open(report: WeeklyReport | None) -> None:
    if report and report.reviewed_at:
        raise ReportError("This report has been reviewed, so its figures are final")


async def prepare_if_due(
    session: AsyncSession, by: Principal, settings: Settings, *, now: datetime | None = None
) -> WeeklyReport | None:
    """Prepare the report once a week. Catches up if the worker was off on Monday."""
    now = now or utcnow()
    week = last_week(settings, now)
    local = now.replace(tzinfo=UTC).astimezone(ZoneInfo(settings.company_timezone))
    if local.weekday() == 0 and local.time() < READY_AT:
        return None
    if await session.scalar(select(WeeklyReport.id).where(WeeklyReport.week_start == week.start)):
        return None
    return await prepare(session, by, settings, now=now)


def readable(section: dict[str, Any], caller: Principal) -> bool:
    return caller.can(section["needs"])


def for_caller(report: WeeklyReport, caller: Principal) -> dict[str, Any]:
    """The report with only the sections, items and comments the caller may see."""
    sections = []
    for section in report.sections:
        if not readable(section, caller):
            continue
        items = [i for i in section["items"] if not i["needs"] or caller.can(i["needs"])]
        # What needs attention comes first, otherwise in the order written.
        items.sort(key=lambda i: not i["alert"])
        sections.append(
            {k: section[k] for k in ("key", "title", "figures", "notes", "gaps")}
            | {"items": items[:SHOWN], "more": max(0, len(items) - SHOWN)}
        )
    seen = {s["key"] for s in sections}
    return {
        "sections": sections,
        "comments": [
            {
                "id": c.id,
                "section": c.section,
                "text": c.text,
                "author": c.author,
                "created_at": c.created_at,
                "on_earlier_figures": c.created_at < report.as_of,
            }
            for c in report.comments
            if c.section is None or c.section in seen
        ],
    }


async def comment(
    session: AsyncSession, by: Principal, report_id: int, section: str | None, text: str
) -> WeeklyReport:
    report = await _locked(session, WeeklyReport.id == report_id)
    if report is None:
        raise LookupError(f"No weekly report {report_id}")
    needs = "reports.read"
    title = "the weekly report"
    if section is not None:
        found = next((s for s in report.sections if s["key"] == section), None)
        if found is None or not readable(found, by):
            raise LookupError(f"No section {section}")
        needs, title = found["needs"], f"{found['title']} in the weekly report"
    remark = ReportComment(report_id=report.id, section=section, text=text.strip(), author=by.name)
    session.add(remark)
    await session.flush()
    await session.refresh(report, ["comments"])
    record(session, by, "weekly_report.commented", "weekly_report", report.id,
           {"section": {"to": section}, "text": {"to": remark.text}})  # fmt: skip
    for user in await session.scalars(select(User).where(User.is_active.is_(True))):
        if user.email != by.name and {"reports.read", needs} <= permissions_for(user.role_names):
            await notify(
                session,
                user.id,
                kind="report",
                message=f"{by.name} commented on {title}",
                link=f"#/weekly/{report.id}",
                dedupe_key=f"weekly-report:comment:{remark.id}",
            )
    return report


async def review(
    session: AsyncSession, by: Principal, report_id: int, seen: datetime, note: str | None
) -> WeeklyReport:
    """Management has read it. ``seen`` is the ``as_of`` of the figures they read."""
    if not by.verified:
        raise ReportError("Sign in with your own account to review the report")
    report = await _locked(session, WeeklyReport.id == report_id)
    if report is None:
        raise LookupError(f"No weekly report {report_id}")
    if report.reviewed_at:
        raise ReportError(f"{report.reviewed_by} already reviewed this report")
    if report.as_of != seen:
        raise ReportError("The figures were read again after you opened this. Reload the page.")
    report.reviewed_by, report.reviewed_at, report.review_note = by.name, utcnow(), note
    await session.flush()
    record(session, by, "weekly_report.reviewed", "weekly_report", report.id, reason=note)
    return report
