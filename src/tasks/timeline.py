"""A project on one line of time."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.service import today
from src.core.enums import WorkState
from src.core.identity import Principal
from src.core.models import User, WorkItem
from src.core.work import CLOSED, FOLLOWS, visible_tasks
from src.projects.models import MilestoneState, Project
from src.projects.schedule import forecast
from src.tasks.models import TaskWait


async def work_done(session: AsyncSession, project_id: int) -> dict[int, dict[str, int]]:
    """Finished and all tasks of each milestone. Cancelled ones do not count."""
    rows = await session.execute(
        select(
            WorkItem.milestone_id,
            func.count().filter(WorkItem.state == WorkState.COMPLETED),
            func.count(),
        )
        .where(
            WorkItem.project_id == project_id, WorkItem.state != WorkState.CANCELLED,
            WorkItem.kind.not_in(FOLLOWS),
        )
        .group_by(WorkItem.milestone_id)
    )  # fmt: skip
    return {step or 0: {"done": done, "all": count} for step, done, count in rows}


async def timeline(session: AsyncSession, project: Project, by: Principal) -> dict[str, Any]:
    on = today()
    plan = [m for m in project.milestones if m.state != MilestoneState.CANCELLED]
    ahead = forecast(plan, on)
    deciding = {d["id"] for d in ahead["deciding"]}
    moves = {m["id"]: m["to"] for m in ahead["moves"]}
    work = await work_done(session, project.id)
    tasks = list(
        await session.scalars(
            visible_tasks(by)
            .where(
                WorkItem.project_id == project.id, WorkItem.state != WorkState.CANCELLED,
                WorkItem.kind.not_in(FOLLOWS),
            )
            .order_by(WorkItem.starts_on.asc().nulls_last(), WorkItem.due_at, WorkItem.id)
        )
    )  # fmt: skip
    waits = defaultdict(list)
    for link in await session.scalars(
        select(TaskWait).where(TaskWait.task_id.in_([t.id for t in tasks]))
    ):
        waits[link.task_id].append(link.waits_for_id)
    names = dict(
        (await session.execute(select(User.id, User.full_name).where(
            User.id.in_({t.assignee_id for t in tasks} | {m.owner_id for m in plan})
        ))).tuples().all()
    )  # fmt: skip
    of_step = defaultdict(list)
    for t in tasks:
        due = t.due_at.date() if t.due_at else None
        start = t.starts_on or (min(t.created_at.date(), due) if due else None)
        of_step[t.milestone_id].append({
            "id": t.id, "title": t.title, "state": t.state, "starts_on": start, "due_on": due,
            "who": names.get(t.assignee_id), "waits_for": waits[t.id],
            "is_late": bool(due and due < on and t.state not in CLOSED),
        })  # fmt: skip
    steps = []
    for m in plan:
        before = max((w.due_on for w in m.waits_for), default=project.starts_on)
        start = m.starts_on or before or m.due_on - timedelta(days=7)
        steps.append({
            "id": m.id, "title": m.title, "state": m.state, "who": names.get(m.owner_id),
            "starts_on": min(start, m.due_on), "due_on": m.due_on,
            "forecast": moves.get(m.id), "decides_the_end": m.id in deciding,
            "waits_for": [w.id for w in m.waits_for],
            "is_late": m.state != MilestoneState.COMPLETED and m.due_on < on,
            "work": work.get(m.id, {"done": 0, "all": 0}), "tasks": of_step.pop(m.id, []),
        })  # fmt: skip
    loose = [t for group in of_step.values() for t in group]
    dates = [on, *(d for row in (*steps, *loose, *(t for s in steps for t in s["tasks"]))
             for d in (row["starts_on"], row["due_on"], row.get("forecast")) if d)]  # fmt: skip
    return {
        "today": on, "from": min(dates), "until": max(dates),
        "milestones": steps, "other_tasks": loose, "ready_on": ahead["ready_on"],
        "planned_on": ahead["planned_on"],
    }  # fmt: skip
