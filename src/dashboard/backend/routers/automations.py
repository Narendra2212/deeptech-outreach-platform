"""The automation centre: what runs by itself, when, and what happened."""

import asyncio
from datetime import timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import func, select

from src.automation.jobs import JOBS, Job
from src.automation.models import AutomationRun, AutomationSetting, RunState
from src.automation.schedule import in_words, next_time
from src.automation.service import Automations, may_run, may_see, settings_of
from src.config.settings import get_settings
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import In, Limit, Offset, find, out, page, refusals
from src.database.types import utcnow
from src.utils.logging import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/api/automations", tags=["automations"])


class ChangeIn(In):
    is_enabled: bool | None = None
    #: Five-field cron in the company's time zone. Null returns to the built-in one.
    schedule: Annotated[str, Field(max_length=100)] | None = None


class RunIn(In):
    #: Show what would happen, and keep nothing.
    dry_run: bool = False


class CloseIn(In):
    note: Annotated[str, Field(min_length=3, max_length=2000)]


def _job(caller, key: str) -> Job:
    job = JOBS.get(key)
    if job is None or not may_see(caller, job):
        raise HTTPException(status_code=404, detail=f"No automation {key}")
    return job


def run_out(run: AutomationRun) -> dict[str, Any]:
    took = run.finished_at - run.started_at if run.finished_at and run.started_at else None
    title = JOBS[run.job].title if run.job in JOBS else run.job
    return out(run, title=title, seconds=round(took.total_seconds(), 1) if took else None)


def hand_over(run_id: int) -> bool:
    """Tell a worker. If the broker is down, the next tick finds the run anyway."""
    from src.scheduler.tasks import run_automation

    try:
        run_automation.apply_async((run_id,), retry=False)
        return True
    except Exception as exc:  # noqa: BLE001 - any broker failure means the same here
        logger.warning("Could not reach the worker", run_id=run_id, error=type(exc).__name__)
        return False


def job_out(job: Job, row: AutomationSetting, last: AutomationRun | None, caller) -> dict[str, Any]:
    settings = get_settings()
    line = row.schedule or job.schedule
    due = next_time(line, utcnow(), ZoneInfo(settings.company_timezone))
    return {
        "key": job.key,
        "title": job.title,
        "what": job.what,
        "area": job.area,
        "approval": job.approval,
        "is_enabled": row.is_enabled,
        "schedule": line,
        "schedule_words": in_words(line),
        "is_changed": row.schedule is not None,
        "next_at": due.isoformat() if due and row.is_enabled else None,
        "can_rehearse": job.rehearse is not None,
        "can_run": may_run(caller, job),
        "retries": job.retries,
        "last_run": run_out(last) if last else None,
    }


@router.get("")
async def list_automations(session: Session, caller: Caller):
    rows = await settings_of(session)
    await session.commit()
    newest = (
        select(func.max(AutomationRun.id))
        .where(AutomationRun.is_dry.is_(False))
        .group_by(AutomationRun.job)
    )
    last = {
        r.job: r
        for r in await session.scalars(select(AutomationRun).where(AutomationRun.id.in_(newest)))
    }
    seen = [job for job in JOBS.values() if may_see(caller, job)]
    recent = await session.execute(
        select(AutomationRun.state, func.count())
        .where(
            AutomationRun.job.in_([j.key for j in seen]),
            AutomationRun.is_dry.is_(False),
            AutomationRun.queued_at > utcnow() - timedelta(days=1),
        )
        .group_by(AutomationRun.state)
    )
    problems = await session.scalar(
        select(func.count(AutomationRun.id)).where(
            AutomationRun.state == RunState.DEAD, AutomationRun.job.in_([j.key for j in seen])
        )
    )
    return {
        "items": [job_out(j, rows[j.key], last.get(j.key), caller) for j in seen],
        "last_day": {state.value: count for state, count in recent},
        "problems": problems,
        "time_zone": get_settings().company_timezone,
    }


@router.get("/runs")
async def list_runs(
    session: Session,
    caller: Caller,
    job: str | None = None,
    state: RunState | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    query = select(AutomationRun).where(
        AutomationRun.job.in_([j.key for j in JOBS.values() if may_see(caller, j)])
    )
    if job:
        query = query.where(AutomationRun.job == _job(caller, job).key)
    if state:
        query = query.where(AutomationRun.state == state)
    total, rows = await page(session, query, [AutomationRun.id.desc()], limit, offset)
    return {"total": total, "items": [run_out(r) for r in rows]}


@router.patch("/{key}")
async def change_automation(key: str, payload: ChangeIn, session: Session, caller: Caller):
    """Switch it on or off, or change when it runs."""
    job = _job(caller, key)
    values = payload.model_dump(exclude_unset=True)
    if "is_enabled" in values and values["is_enabled"] is None:
        del values["is_enabled"]
    async with refusals():
        row = await Automations(session, caller).change(key, values)
        await session.commit()
    return job_out(job, row, None, caller)


@router.post("/{key}/run", status_code=202)
async def run_automation(key: str, payload: RunIn, session: Session, caller: Caller):
    """Run it now, or rehearse it. The result appears in the history."""
    _job(caller, key)
    async with refusals():
        run = await Automations(session, caller).run_now(key, dry=payload.dry_run)
        await session.commit()
    reached = await asyncio.to_thread(hand_over, run.id)
    return run_out(run) | {"worker_reached": reached}


@router.post("/runs/{run_id}/again", status_code=202)
async def run_again(run_id: int, session: Session, caller: Caller):
    """Try once more what gave up, and close the old record."""
    old = await find(session, AutomationRun, run_id)
    _job(caller, old.job)
    async with refusals():
        service = Automations(session, caller)
        await service.close(old, "Tried again")
        run = await service.run_now(old.job, dry=False)
        run.retry_of = old.id
        await session.commit()
    reached = await asyncio.to_thread(hand_over, run.id)
    return run_out(run) | {"worker_reached": reached}


@router.post("/runs/{run_id}/close")
async def close_run(run_id: int, payload: CloseIn, session: Session, caller: Caller):
    """Set aside a run that gave up."""
    run = await find(session, AutomationRun, run_id)
    _job(caller, run.job)
    async with refusals():
        await Automations(session, caller).close(run, payload.note)
        await session.commit()
    return run_out(run)
