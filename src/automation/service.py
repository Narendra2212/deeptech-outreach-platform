"""Deciding what is due, running it once, and keeping the record."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.automation.errors import AutomationError
from src.automation.jobs import JOBS, Context, Job
from src.automation.models import AutomationRun, AutomationSetting, RunState, Trigger
from src.automation.schedule import next_time, parse
from src.config.settings import Settings
from src.core.audit import apply_changes, json_safe, record
from src.core.identity import Principal
from src.core.work import notify_permission
from src.database.types import utcnow
from src.utils.logging import get_logger

logger = get_logger(__name__)

#: Queued this long without starting: the message to the worker was lost.
LOST_AFTER = timedelta(minutes=10)
FIRST_WAIT = timedelta(minutes=5)
_SECRET = re.compile(
    r"((?:key|token|secret|password|authorization|cx)[\"']?\s*[=:]\s*[\"']?(?:bearer\s+)?)[^\s&\"',}]+",
    re.IGNORECASE,
)


def job_of(key: str) -> Job:
    if key not in JOBS:
        raise LookupError(f"No automation {key}")
    return JOBS[key]


def said(exc: BaseException) -> str:
    """The error, without credentials that a web address or header may carry."""
    text = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return _SECRET.sub(r"\1[hidden]", text)[:2000]


async def settings_of(session: AsyncSession) -> dict[str, AutomationSetting]:
    """One row for each job, made on first use. A new job starts with its next time."""
    await session.execute(
        insert(AutomationSetting)
        .values([{"job": key, "is_enabled": True, "checked_until": utcnow()} for key in JOBS])
        .on_conflict_do_nothing()
    )
    rows = await session.scalars(select(AutomationSetting))
    return {row.job: row for row in rows if row.job in JOBS}


# -- the clock -----------------------------------------------------------------


async def tick(
    maker: async_sessionmaker, settings: Settings, *, now: datetime | None = None
) -> list[int]:
    """Queue what is due. Returns the runs to hand to a worker.

    Safe to call from two places at once: each job's row is locked while it is
    decided, and a time that has been acted on is not acted on again.
    """
    now = now or utcnow()
    zone = ZoneInfo(settings.company_timezone)
    async with maker() as session:
        await settings_of(session)
        ready = await _recover(session, now)
        for row in await session.scalars(
            select(AutomationSetting)
            .where(AutomationSetting.job.in_(JOBS))
            .with_for_update(skip_locked=True)
        ):
            due = next_time(row.schedule or JOBS[row.job].schedule, row.checked_until, zone)
            if due is None or due > now:
                continue
            # Times missed while everything was off are made up for once, not one by one.
            row.checked_until = now
            if row.is_enabled:
                ready.append(await _queue(session, row.job, Trigger.SCHEDULE, "schedule"))
        await session.commit()
        return [run.id for run in ready]


async def _recover(session: AsyncSession, now: datetime) -> list[AutomationRun]:
    """Try again what failed, and pick up what a stopped worker left behind."""
    ready = []
    for run in await session.scalars(
        select(AutomationRun)
        .where(AutomationRun.state == RunState.RUNNING)
        .with_for_update(skip_locked=True)
    ):
        limit = JOBS[run.job].minutes + 5 if run.job in JOBS else 0
        if run.started_at < now - timedelta(minutes=limit):
            await _failed(session, run, "The worker stopped before this finished", now)
    for run in await session.scalars(
        select(AutomationRun)
        .where(AutomationRun.state == RunState.FAILED, AutomationRun.retry_at <= now)
        .with_for_update(skip_locked=True)
    ):
        run.retry_at = None
        ready.append(
            await _queue(session, run.job, Trigger.RETRY, run.requested_by, run.attempt + 1, run.id)
        )
    lost = await session.scalars(
        select(AutomationRun)
        .where(AutomationRun.state == RunState.QUEUED, AutomationRun.queued_at < now - LOST_AFTER)
        .with_for_update(skip_locked=True)
    )
    for run in lost:
        run.queued_at = now
        ready.append(run)
    return ready


async def _queue(
    session: AsyncSession, job: str, trigger: Trigger, by: str, attempt: int = 1,
    retry_of: int | None = None, *, dry: bool = False,
) -> AutomationRun:  # fmt: skip
    run = AutomationRun(
        job=job, trigger=trigger, requested_by=by, attempt=attempt, retry_of=retry_of, is_dry=dry
    )
    session.add(run)
    await session.flush()
    return run


# -- doing it ------------------------------------------------------------------


async def execute(
    maker: async_sessionmaker, settings: Settings, run_id: int
) -> dict[str, Any] | None:
    """Carry out one queued run. Being told twice about the same run does it once."""
    async with maker() as session:
        try:
            claimed = await session.execute(
                update(AutomationRun)
                .where(AutomationRun.id == run_id, AutomationRun.state == RunState.QUEUED)
                .values(state=RunState.RUNNING, started_at=utcnow())
                .returning(AutomationRun.job, AutomationRun.trigger, AutomationRun.is_dry)
            )
            row = claimed.one_or_none()
            await session.commit()
        except IntegrityError:
            await session.rollback()
            await _finish(maker, run_id, RunState.SKIPPED, {"reason": "It was already running"})
            return None
    if row is None:
        return None
    key, trigger, dry = row
    job = JOBS.get(key)
    if job is None:
        await _finish(maker, run_id, RunState.SKIPPED, {"reason": "This job no longer exists"})
        return None
    if trigger != Trigger.PERSON:
        async with maker() as session:
            setting = await session.get(AutomationSetting, key)
            if setting and not setting.is_enabled:
                await _finish(maker, run_id, RunState.SKIPPED, {"reason": "Switched off"})
                return None
    try:
        async with asyncio.timeout(job.minutes * 60):
            result = await (_rehearse if dry else _run)(job, maker, settings)
    except Exception as exc:  # noqa: BLE001 - every failure must reach the record
        logger.error("Automation failed", job=key, run_id=run_id, error=said(exc))
        async with maker() as session:
            run = await session.get(AutomationRun, run_id, with_for_update=True)
            if run.state == RunState.RUNNING:
                await _failed(session, run, said(exc), utcnow())
            await session.commit()
        return None
    result = json_safe(result or {})
    state = RunState.SKIPPED if result.pop("skipped", False) else RunState.SUCCEEDED
    await _finish(maker, run_id, state, result)
    return result


async def _run(job: Job, maker: async_sessionmaker, settings: Settings) -> dict[str, Any]:
    async with maker() as session:
        result = await job.run(Context(session, settings, maker))
        await session.commit()
        return result


async def _rehearse(job: Job, maker: async_sessionmaker, settings: Settings) -> dict[str, Any]:
    """Run it inside a transaction that is always undone, commits included."""
    engine = maker.kw["bind"]
    async with engine.connect() as connection:
        outer = await connection.begin()
        try:
            async with AsyncSession(
                bind=connection,
                join_transaction_mode="create_savepoint",
                expire_on_commit=False,
                autoflush=maker.kw.get("autoflush", True),
            ) as session:
                work = job.run if job.rehearse == "rollback" else job.rehearse
                return await work(Context(session, settings))
        finally:
            await outer.rollback()


async def _finish(
    maker: async_sessionmaker, run_id: int, state: RunState, result: dict[str, Any]
) -> None:
    async with maker() as session:
        await session.execute(
            update(AutomationRun)
            .where(
                AutomationRun.id == run_id,
                AutomationRun.state.in_([RunState.QUEUED, RunState.RUNNING]),
            )
            .values(state=state, result=result, finished_at=utcnow())
        )
        await session.commit()


async def _failed(session: AsyncSession, run: AutomationRun, error: str, now: datetime) -> None:
    job = JOBS.get(run.job)
    run.error, run.finished_at = error, now
    if job and run.attempt <= job.retries and not run.is_dry:
        run.state = RunState.FAILED
        run.retry_at = now + FIRST_WAIT * 2 ** (run.attempt - 1)
        return
    run.state = RunState.CLOSED if run.is_dry else RunState.DEAD
    if run.is_dry:
        return
    title = job.title if job else run.job
    await notify_permission(
        session,
        "settings.write",
        kind="automation",
        message=f"{title} failed and will not be tried again: {error[:300]}",
        link="#/automations/problems",
        # One notice a day for each job, however often it fails.
        dedupe_key=f"automation:{run.job}:{now:%Y-%m-%d}",
    )


# -- what a person can do ------------------------------------------------------


def may_run(by: Principal, job: Job) -> bool:
    return by.can("settings.write") or by.can(f"{job.area}.write")


def may_see(by: Principal, job: Job) -> bool:
    return by.can("settings.read") or by.can(f"{job.area}.read")


class Automations:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    async def change(self, key: str, values: dict[str, Any]) -> AutomationSetting:
        job = job_of(key)
        self.by.require("settings.write")
        if not self.by.verified:
            raise AutomationError("Sign in with your own account to change an automation")
        if line := values.get("schedule"):
            values["schedule"] = line = " ".join(line.split())
            parse(line)
            if line == job.schedule:
                values["schedule"] = None
        await settings_of(self.session)
        row = await self.session.get(AutomationSetting, key, with_for_update=True)
        changes = apply_changes(row, values)
        if changes:
            row.updated_by = self.by.name
            # A job switched on again waits for its next time.
            row.checked_until = utcnow()
            record(self.session, self.by, "automation.changed", "automation", key, changes)
        await self.session.flush()
        return row

    async def run_now(self, key: str, *, dry: bool) -> AutomationRun:
        job = job_of(key)
        self.by.require(f"{job.area}.write" if not self.by.can("settings.write")
                        else "settings.write")  # fmt: skip
        if dry and job.rehearse is None:
            raise AutomationError("This job cannot be rehearsed: it reads and saves as it goes")
        waiting = await self.session.scalar(
            select(AutomationRun.id).where(
                AutomationRun.job == key,
                AutomationRun.is_dry.is_(dry),
                AutomationRun.state.in_([RunState.QUEUED, RunState.RUNNING]),
            )
        )
        if waiting:
            raise AutomationError("It is already running or waiting to run")
        run = await _queue(self.session, key, Trigger.PERSON, self.by.name, dry=dry)
        action = "automation.rehearsed" if dry else "automation.run"
        record(self.session, self.by, action, "automation", key, {"run": {"to": run.id}})
        return run

    async def close(self, run: AutomationRun, note: str) -> AutomationRun:
        """Set aside a run that gave up, saying what was done about it."""
        job = JOBS.get(run.job)
        self.by.require("settings.write" if job is None or self.by.can("settings.write")
                        else f"{job.area}.write")  # fmt: skip
        if run.state != RunState.DEAD:
            raise AutomationError("Only a run that gave up can be closed")
        run.state, run.closed_by, run.closed_note = RunState.CLOSED, self.by.name, note
        record(self.session, self.by, "automation.closed", "automation", run.job,
               {"run": {"to": run.id}}, note)  # fmt: skip
        await self.session.flush()
        return run
