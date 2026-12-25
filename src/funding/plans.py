"""Autopilot: searches that repeat because a person switched them on.

Switching one on is the agreement to what it costs. It finds, reads, weighs and
prepares drafts. It never writes to anybody and never submits anything.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.config.constants import RoundStatus
from src.config.settings import Settings
from src.core.audit import json_safe, record
from src.core.identity import Principal
from src.core.work import notify_permission
from src.database.models import FundraisingRound
from src.database.types import utcnow
from src.funding.models import FundingPlan, FundingWork, PlanKind, WorkKind
from src.funding.work import FundingError, queue, run_all, summary_of
from src.outreach.people import SYSTEM

GRANTS = "grants"


async def plan_of(session: AsyncSession, subject: str) -> FundingPlan | None:
    return await session.scalar(select(FundingPlan).where(FundingPlan.subject == subject))


def plan_out(plan: FundingPlan | None) -> dict[str, Any] | None:
    if plan is None:
        return None
    names = ("id", "kind", "brief", "every_days", "is_on", "switched_on_by", "last_run_at")
    ahead = (plan.last_run_at or plan.updated_at) + timedelta(days=plan.every_days)
    return json_safe({n: getattr(plan, n) for n in names}) | {
        "next_on": ahead.date().isoformat() if plan.is_on and plan.last_run_at else None
    }


async def set_plan(
    session: AsyncSession,
    by: Principal,
    subject: str,
    brief: dict[str, Any],
    *,
    every_days: int,
    is_on: bool,
) -> FundingPlan:
    plan = await plan_of(session, subject)
    if plan is None:
        plan = FundingPlan(
            kind=PlanKind.GRANTS if subject == GRANTS else PlanKind.INVESTORS,
            subject=subject,
            round_id=None if subject == GRANTS else int(subject.partition(":")[2]),
        )
        session.add(plan)
    plan.brief, plan.every_days, plan.is_on = json_safe(brief), every_days, is_on
    plan.switched_on_by = by.name
    await session.flush()
    record(
        session, by, "funding.plan_on" if is_on else "funding.plan_off", "funding_plan", plan.id,
        {"every_days": {"to": every_days}, "prepare": {"to": bool(brief.get("prepare"))}},
    )  # fmt: skip
    return plan


async def due(session: AsyncSession) -> list[FundingPlan]:
    """Plans whose time has come. A round that is not being raised rests."""
    rows = await session.scalars(
        select(FundingPlan)
        .outerjoin(FundraisingRound, FundraisingRound.id == FundingPlan.round_id)
        .where(
            FundingPlan.is_on,
            (FundingPlan.round_id.is_(None))
            | FundraisingRound.status.in_([RoundStatus.PLANNING, RoundStatus.ACTIVE]),
        )
        .order_by(FundingPlan.last_run_at.asc().nulls_first())
    )
    now = utcnow()
    return [
        p
        for p in rows
        # Two hours of slack, so a daily job never slips by a day.
        if p.last_run_at is None
        or now - p.last_run_at >= timedelta(days=p.every_days) - timedelta(hours=2)
    ]


async def run_due(
    maker: async_sessionmaker, settings: Settings, model: Any, **tools: Any
) -> dict[str, Any]:
    async with maker() as session:
        ids = [p.id for p in await due(session)]
    done: dict[str, Any] = {"plans": len(ids), "failed": 0}
    for plan_id in ids:
        async with maker() as session:
            plan = await session.get(FundingPlan, plan_id, with_for_update=True)
            kind = WorkKind.FIND_GRANTS if plan.kind == PlanKind.GRANTS else WorkKind.FIND_INVESTORS
            try:
                work = await queue(session, SYSTEM, kind, plan.subject, plan.brief, plan.id)
            except FundingError:
                # A person is searching right now. Tomorrow is soon enough.
                await session.rollback()
                continue
            plan.last_run_at = utcnow()
            await session.commit()
            work_id = work.id
        await run_all(maker, settings, work_id, model, **tools)
        async with maker() as session:
            work = await session.get(FundingWork, work_id)
            done["failed"] += work.state.value == "failed"
            grants = kind == WorkKind.FIND_GRANTS
            more = ""
            if work.results.get("campaign_id"):
                more = " Emails for the best are waiting for your addresses and approval."
            elif work.results.get("applications"):
                more = " Application texts are waiting for your answers."
            await notify_permission(
                session,
                "fundraising.write",
                kind="funding.autopilot",
                message=(
                    f"{'Grant' if grants else 'Investor'} autopilot: {summary_of(work)}.{more}"
                )[:500],
                dedupe_key=f"funding-autopilot:{work_id}",
                link="#/grants/found" if grants else f"#/fundraising/rounds/{plan.round_id}",
            )
            await session.commit()
    return done
