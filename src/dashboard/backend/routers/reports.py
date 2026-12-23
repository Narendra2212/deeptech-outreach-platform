"""Weekly company report API. Each caller gets only the sections their roles cover."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import func, select

from src.config.settings import get_settings
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import In, Limit, Offset, find, refusals
from src.reports import service
from src.reports.models import WeeklyReport

router = APIRouter(prefix="/api/reports/weekly", tags=["reports"])

Remark = Annotated[str, Field(min_length=1, max_length=5000, pattern=r"\S")]


class CommentIn(In):
    text: Remark
    #: Empty for the report as a whole.
    section: Annotated[str, Field(max_length=40)] | None = None


class ReviewIn(In):
    #: The ``as_of`` of the figures that were read.
    as_of: datetime
    note: Remark | None = None


def _summary(report: WeeklyReport) -> dict[str, Any]:
    return {
        "id": report.id,
        "week_start": report.week_start,
        "week_end": report.week_end,
        "as_of": report.as_of,
        "prepared_by": report.prepared_by,
        "reviewed_by": report.reviewed_by,
        "reviewed_at": report.reviewed_at,
        "review_note": report.review_note,
    }


def _full(report: WeeklyReport, caller) -> dict[str, Any]:
    latest = service.last_week(get_settings()).start == report.week_start
    return (
        _summary(report)
        | service.for_caller(report, caller)
        | {"can_refresh": latest and not report.reviewed_at and caller.can("reports.write")}
    )


@router.get("")
async def list_reports(session: Session, caller: Caller, limit: Limit = 60, offset: Offset = 0):
    """Reports, newest first, without their contents."""
    week = service.last_week(get_settings())
    reports = list(
        await session.scalars(
            select(WeeklyReport)
            .order_by(WeeklyReport.week_start.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    return {
        "total": await session.scalar(select(func.count(WeeklyReport.id))),
        "items": [_summary(r) for r in reports],
        "current_week": {"week_start": week.start, "week_end": week.end},
    }


@router.post("/prepare")
async def prepare(session: Session, caller: Caller):
    """Prepare the last full week's report, or read its figures again."""
    async with refusals():
        report = await service.prepare(session, caller, get_settings())
        await session.commit()
    return _full(report, caller)


@router.get("/{report_id}")
async def get_report(report_id: int, session: Session, caller: Caller):
    return _full(await find(session, WeeklyReport, report_id), caller)


@router.post("/{report_id}/comments", status_code=201)
async def add_comment(report_id: int, payload: CommentIn, session: Session, caller: Caller):
    """Comment on a section, or on the whole report. Those who may read it are told."""
    async with refusals():
        report = await service.comment(session, caller, report_id, payload.section, payload.text)
        await session.commit()
    return _full(report, caller)


@router.post("/{report_id}/review")
async def review(report_id: int, payload: ReviewIn, session: Session, caller: Caller):
    """Record that management has read it. The figures are final from then on."""
    async with refusals():
        report = await service.review(session, caller, report_id, payload.as_of, payload.note)
        await session.commit()
    return _full(report, caller)
