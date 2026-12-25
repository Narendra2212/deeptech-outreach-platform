"""Background work for fundraising and grants: asking for it, following it, stopping it.

Each investor, programme or section is kept as soon as it is done, so stopping
or a restart loses nothing but the item in hand.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.ai_engine.agents.providers import ModelCallError, ModelNotConfiguredError
from src.ai_engine.agents.thinker import Thinker
from src.config.settings import Settings
from src.core.audit import json_safe, record
from src.core.identity import Principal
from src.core.work import notify
from src.database.types import utcnow
from src.funding.models import FundingWork, WorkKind, WorkState
from src.grants.programmes import PublicFetcher
from src.outreach.people import SYSTEM
from src.utils.logging import get_logger
from src.utils.site import read_site

logger = get_logger(__name__)

BUSY = (WorkState.QUEUED, WorkState.RUNNING, WorkState.STOPPING)
#: One item takes a minute or two. Silence for this long means the worker is gone.
LOST_AFTER = timedelta(minutes=15)
MOST_NOTES = 40


class FundingError(ValueError):
    """The records do not allow this work."""


class Stopped(Exception):  # noqa: N818 - not an error: a person pressed Stop
    """Somebody asked for the work to stop."""


def is_busy(work: FundingWork | None) -> bool:
    return bool(work and work.state in BUSY and utcnow() - work.seen_at < LOST_AFTER)


def work_out(work: FundingWork | None) -> dict[str, Any] | None:
    if work is None:
        return None
    names = ("id", "kind", "subject", "brief", "state", "step", "done", "total", "notes",
             "results", "started_by", "plan_id", "created_at", "seen_at")  # fmt: skip
    return json_safe({n: getattr(work, n) for n in names}) | {"is_working": is_busy(work)}


async def latest(session: AsyncSession, subject: str, limit: int = 1) -> list[FundingWork]:
    rows = await session.scalars(
        select(FundingWork)
        .where(FundingWork.subject == subject)
        .order_by(FundingWork.id.desc())
        .limit(limit)
    )
    return list(rows)


async def queue(
    session: AsyncSession,
    by: Principal,
    kind: WorkKind,
    subject: str,
    brief: dict[str, Any] | None = None,
    plan_id: int | None = None,
) -> FundingWork:
    """Ask for work. One piece at a time for each subject."""
    for held in await session.scalars(
        select(FundingWork)
        .where(FundingWork.subject == subject, FundingWork.state.in_(BUSY))
        .with_for_update()
    ):
        if is_busy(held):
            raise FundingError("AI is already working on this. Wait for it, or stop it first.")
        held.state, held.step = WorkState.FAILED, "The worker stopped before this was finished"
    await session.flush()
    work = FundingWork(
        kind=kind,
        subject=subject,
        brief=json_safe(brief or {}),
        started_by=by.name,
        user_id=by.user_id,
        plan_id=plan_id,
        notes=[],
        results={},
    )
    try:
        async with session.begin_nested():
            session.add(work)
    except IntegrityError as exc:
        raise FundingError("AI is already working on this") from exc
    record(session, by, "funding.work_started", "funding_work", work.id, {"kind": {"to": kind}})
    return work


async def stop(session: AsyncSession, by: Principal, work_id: int) -> FundingWork:
    work = await session.get(FundingWork, work_id, with_for_update=True)
    if work is None:
        raise LookupError(f"No work {work_id}")
    if work.state in BUSY:
        # Nobody has begun a queued one, and nobody is left to end a lost one.
        waiting = work.state == WorkState.QUEUED or not is_busy(work)
        work.state = WorkState.DONE if waiting else WorkState.STOPPING
        work.step = "Stopped" if waiting else "Stopping after this one"
        record(session, by, "funding.work_stopped", "funding_work", work.id)
    return work


class Helper(Thinker):
    """What a piece of work has to hand: the records, the web, the model, and its progress."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        model: Any,
        work: FundingWork,
        *,
        read: Any = read_site,
        fetcher: Any = None,
        search: Any = None,
        by: Principal = SYSTEM,
    ):
        super().__init__(session, settings, model, search)
        self.work = work
        self.read = read
        self.fetcher = fetcher or PublicFetcher()
        self.by = by

    @property
    def brief(self) -> dict[str, Any]:
        return self.work.brief

    @property
    def subject_id(self) -> int:
        return int(self.work.subject.partition(":")[2])

    async def progress(
        self, step: str, done: int | None = None, total: int | None = None, note: str | None = None
    ) -> None:
        """Keep what is done so far and say so, unless somebody pressed Stop."""
        await self.session.commit()
        await self.session.refresh(self.work, with_for_update=True)
        if self.work.state != WorkState.RUNNING:
            await self.session.rollback()
            raise Stopped
        self.work.step = step[:500]
        if done is not None:
            self.work.done = done
        if total is not None:
            self.work.total = total
        if note:
            self.work.notes = [*self.work.notes, note[:500]][-MOST_NOTES:]
        self.work.seen_at = utcnow()
        await self.session.commit()

    def result(self, **values: Any) -> None:
        """Add to what came of it. Lists grow, numbers add up, the rest is replaced."""
        held = dict(self.work.results)
        for name, value in values.items():
            before = held.get(name)
            if isinstance(value, list):
                held[name] = [*(before or []), *value]
            elif isinstance(value, int) and not isinstance(value, bool):
                held[name] = (before or 0) + value
            else:
                held[name] = value
        self.work.results = held


Steps = Callable[[Helper], Awaitable[None]]


def _steps(kind: WorkKind) -> Steps:
    from src.funding import grants, investors, writing

    return {
        WorkKind.FIND_INVESTORS: investors.find,
        WorkKind.READ_INVESTORS: investors.read_known,
        WorkKind.WRITE_PITCH: writing.write_pitch,
        WorkKind.FIND_GRANTS: grants.find,
        WorkKind.READ_GRANTS: grants.read_known,
        WorkKind.WRITE_APPLICATION: writing.write_application,
    }[kind]


#: What the finished work is called, and where to look at it.
_TOLD = {
    WorkKind.FIND_INVESTORS: ("Investor research", "#/fundraising/rounds/{id}"),
    WorkKind.READ_INVESTORS: ("Investor research", "#/fundraising/rounds/{id}"),
    WorkKind.WRITE_PITCH: ("The round's summary", "#/fundraising/rounds/{id}"),
    WorkKind.FIND_GRANTS: ("The grant search", "#/grants/found"),
    WorkKind.READ_GRANTS: ("Reading the programmes", "#/grants/found"),
    WorkKind.WRITE_APPLICATION: ("The application text", "#/grants/applications/{id}"),
}


async def run(
    maker: async_sessionmaker, settings: Settings, work_id: int, model: Any, **tools: Any
) -> dict[str, Any]:
    """Do one piece of queued work."""
    async with maker() as session:
        work = await session.get(FundingWork, work_id, with_for_update=True)
        # The same message delivered twice finds the work already taken.
        if work is None or work.state != WorkState.QUEUED:
            await session.rollback()
            return {"skipped": True}
        work.state, work.seen_at = WorkState.RUNNING, utcnow()
        await session.commit()
        helper = Helper(session, settings, model, work, **tools)
        await helper.count_spent()
        error, ending = None, "Finished"
        try:
            await _steps(work.kind)(helper)
            # Before the refresh below, which would forget what is not yet written.
            await session.commit()
        except Stopped:
            await session.rollback()
            ending = "Stopped. What was finished is kept."
        except (ModelCallError, ModelNotConfiguredError, FundingError) as exc:
            await session.rollback()
            error = str(exc)
        except Exception as exc:  # noqa: BLE001 - shown to the person, details in the log
            await session.rollback()
            logger.error("Funding work failed", work=work_id, error=type(exc).__name__)
            error = "Something went wrong. What was finished is kept; you can start it again."
        await session.refresh(work, with_for_update=True)
        work.state = WorkState.FAILED if error else WorkState.DONE
        work.step, work.seen_at = (error or ending)[:2000], utcnow()
        helper.log(
            "funding",
            work.kind.value,
            area="fundraising",
            about=work.subject,
            kept="Kept with the investors, programmes or text it was asked for.",
            actor=work.started_by,
            error=error,
        )
        if work.user_id:
            what, link = _TOLD[work.kind]
            await notify(
                session,
                work.user_id,
                kind="funding.work",
                message=f"{what}: {summary_of(work)}"[:500],
                dedupe_key=f"funding-work:{work.id}",
                link=link.format(id=work.subject.rpartition(":")[2]),
            )
        await session.commit()
        return {"state": work.state.value, **work.results}


def summary_of(work: FundingWork) -> str:
    """One line for a notice."""
    if work.state == WorkState.FAILED:
        return work.step
    r = work.results
    parts = [
        f"{len(r[name])} {words}"
        for name, words in (
            ("targets", "investors read"), ("programmes", "programmes read"),
            ("sections", "sections written"),
        )
        if r.get(name)
    ]  # fmt: skip
    if r.get("new"):
        parts.append(f"{r['new']} new")
    return ", ".join(parts) or work.step


async def run_all(
    maker: async_sessionmaker, settings: Settings, work_id: int, model: Any, **tools: Any
) -> dict[str, Any]:
    """The work, and what it asked to be done after it."""
    done = await run(maker, settings, work_id, model, **tools)
    for following in done.get("follow_up") or []:
        await run(maker, settings, following, model, **tools)
    return done
