"""A day-by-day plan for the open tasks of a project, from hours, order and days away.

Arithmetic only, and a proposal: dates change when a person takes them over.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.service import end_of, today
from src.core.enums import WorkPriority
from src.core.identity import Principal
from src.core.models import User, WorkItem
from src.core.work import CLOSED, FOLLOWS, WorkError, update_task
from src.database.types import utcnow
from src.projects.models import Milestone
from src.tasks.assign import UNKNOWN_HOURS
from src.tasks.models import Away, TaskWait

#: A plan that needs longer than this is not a plan.
LONGEST = 730


async def propose(session: AsyncSession, project_id: int) -> dict[str, Any]:
    """When each task can be done, given who does it and what comes first.

    People work on one task after another, the pressing ones first. Their work
    outside this project is counted as taken before anything is planned.
    """
    on = today()
    tasks = list(
        await session.scalars(
            select(WorkItem).where(
                WorkItem.project_id == project_id, WorkItem.state.not_in(CLOSED),
                WorkItem.kind.not_in(FOLLOWS), WorkItem.is_private.is_(False),
            )
        )
    )  # fmt: skip
    by_id = {t.id: t for t in tasks}
    waits: dict[int, set[int]] = defaultdict(set)
    for link in await session.scalars(select(TaskWait).where(TaskWait.task_id.in_(by_id))):
        if link.waits_for_id in by_id:
            waits[link.task_id].add(link.waits_for_id)
    # A task made of parts ends with the last of them and takes no hours itself.
    parts: dict[int, set[int]] = defaultdict(set)
    for t in tasks:
        if t.parent_id in by_id:
            parts[t.parent_id].add(t.id)
            waits[t.id] |= waits[t.parent_id]
    steps = {
        m.id: m
        for m in await session.scalars(select(Milestone).where(Milestone.project_id == project_id))
    }
    people = {
        u.id: u
        for u in await session.scalars(
            select(User).where(User.id.in_({t.assignee_id for t in tasks if t.assignee_id}))
        )
    }
    away: dict[int, list[Away]] = defaultdict(list)
    for row in await session.scalars(select(Away).where(Away.user_id.in_(people))):
        away[row.user_id].append(row)
    room: dict[tuple[int, date], float] = {}

    def room_of(user_id: int, day: date) -> float:
        if (user_id, day) not in room:
            free = day.weekday() < 5 and not any(
                a.starts_on <= day <= a.ends_on for a in away[user_id]
            )
            room[user_id, day] = people[user_id].weekly_hours / 5 if free else 0.0
        return room[user_id, day]

    def work(user_id: int | None, start: date, hours: float) -> tuple[date, date] | None:
        """Fill free hours from a day on. Nobody named: eight hours a working day."""
        began, day, left = None, start, hours
        while left > 1e-9:
            if (day - on).days > LONGEST:
                return None
            free = room_of(user_id, day) if user_id else 8.0 * (day.weekday() < 5)
            if free > 0:
                began = began or day
                used = min(free, left)
                left -= used
                if user_id:
                    room[user_id, day] = free - used
            if left > 1e-9:
                day += timedelta(days=1)
        return began or day, day

    other = await session.scalars(
        select(WorkItem).where(
            WorkItem.assignee_id.in_(people), WorkItem.state.not_in(CLOSED),
            WorkItem.kind.not_in(FOLLOWS),
            or_(WorkItem.project_id.is_(None), WorkItem.project_id != project_id),
            WorkItem.due_at.is_not(None),
        ).order_by(WorkItem.due_at, WorkItem.id)
    )  # fmt: skip
    for item in list(other):
        work(item.assignee_id, max(item.starts_on or on, on), float(item.estimate_hours or
                                                                    UNKNOWN_HOURS))  # fmt: skip

    def wish(t: WorkItem) -> tuple:
        step = steps.get(t.milestone_id)
        order = list(reversed(WorkPriority)).index(t.priority)
        return (
            step.due_on if step else date.max,
            order,
            t.due_at or end_of(date(2999, 1, 1)),
            t.id,
        )

    ends: dict[int, tuple[date, date] | None] = {}
    left = set(by_id)
    while left:
        ready = [i for i in left if not (waits[i] | parts[i]) & left]
        if not ready:
            break  # Waits inside a parent and its part; shown as not planned.
        i = min(ready, key=lambda n: wish(by_id[n]))
        left.remove(i)
        t = by_id[i]
        inner = [ends[p] for p in parts[i]]
        before = [ends[w] for w in waits[i]]
        if None in inner or None in before:
            ends[i] = None
            continue
        if inner:
            ends[i] = min(s for s, _ in inner), max(e for _, e in inner)
            continue
        start = max([on, t.starts_on or on, *(e + timedelta(days=1) for _, e in before)])
        ends[i] = work(t.assignee_id, start, float(t.estimate_hours or UNKNOWN_HOURS))
    lines = []
    for t in sorted(tasks, key=wish):
        span = ends.get(t.id)
        step = steps.get(t.milestone_id)
        notes = []
        if t.assignee_id is None:
            notes.append("Nobody has it yet")
        if t.estimate_hours is None and not parts[t.id]:
            notes.append(f"No estimate; {UNKNOWN_HOURS} hours assumed")
        if span is None:
            notes.append("Cannot be placed. Check who does it and what it waits for")
        elif step and span[1] > step.due_on:
            notes.append(f"After the date of “{step.title}” ({step.due_on})")
        lines.append({
            "id": t.id, "title": t.title, "assignee_id": t.assignee_id,
            "milestone": step.title if step else None,
            "starts_on": span[0] if span else None, "due_on": span[1] if span else None,
            "now_due": t.due_at.date() if t.due_at else None, "notes": notes,
            "is_problem": span is None or bool(step and span[1] > step.due_on),
        })  # fmt: skip
    placed = [line["due_on"] for line in lines if line["due_on"]]
    return {"items": lines, "ready_on": max(placed, default=None), "made_at": utcnow()}


async def take_over(
    session: AsyncSession, project_id: int, seen: dict[int, date], by: Principal
) -> int:
    """Write the proposed dates to the tasks, if the proposal is still the one seen."""
    plan = [t for t in (await propose(session, project_id))["items"] if t["due_on"]]
    if {t["id"]: t["due_on"] for t in plan} != seen:
        raise WorkError("The plan changed meanwhile. Look at it again.")
    moved = 0
    for line in plan:
        item = await session.get(WorkItem, line["id"])
        values = {"starts_on": line["starts_on"], "due_at": end_of(line["due_on"])}
        if any(getattr(item, k) != v for k, v in values.items()):
            await update_task(session, item, values, by=by)
            moved += 1
    return moved
