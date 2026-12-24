"""Tasks and notifications."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import apply_changes, record
from src.core.enums import WorkPriority, WorkState
from src.core.identity import Principal
from src.core.models import Notification, Team, TeamMember, User, WorkItem
from src.core.permissions import ALL_PERMISSIONS
from src.database.types import utcnow
from src.projects.models import Project, ProjectMember
from src.tasks.models import TaskCheck, TaskPerson, TaskWait

CLOSED = (WorkState.COMPLETED, WorkState.CANCELLED)

#: Tasks that follow a record. Closing one by hand would silence the reminder
#: while the matter itself is still open.
FOLLOWS = {
    "compliance": "compliance register",
    "milestone": "project plan",
    "document": "company documents",
}


class WorkError(ValueError):
    """A change to a task that is not allowed."""


async def notify(
    session: AsyncSession,
    user_id: int,
    *,
    kind: str,
    message: str,
    dedupe_key: str,
    link: str | None = None,
) -> bool:
    """Notify one user, at most once per ``dedupe_key``."""
    exists = await session.scalar(
        select(Notification.id).where(
            Notification.user_id == user_id, Notification.dedupe_key == dedupe_key
        )
    )
    if exists:
        return False
    session.add(
        Notification(user_id=user_id, kind=kind, message=message, link=link, dedupe_key=dedupe_key)
    )
    await session.flush()
    return True


async def notify_permission(
    session: AsyncSession, permission: str, *, exclude: str | None = None, **notice: Any
) -> int:
    """Notify every active user who holds a permission."""
    users = await session.scalars(select(User).where(User.is_active.is_(True)))
    sent = 0
    for user in users:
        if user.email != exclude and permission in user.permissions:
            sent += await notify(session, user.id, **notice)
    return sent


async def notify_user_named(session: AsyncSession, email: str, **notice: Any) -> bool:
    user_id = await session.scalar(select(User.id).where(User.email == email))
    return bool(user_id) and await notify(session, user_id, **notice)


def on_it(caller: Principal):
    """The people a private task is for."""
    return or_(
        WorkItem.assignee_id == caller.user_id,
        WorkItem.created_by == caller.name,
        WorkItem.reviewer_id == caller.user_id,
        WorkItem.id.in_(select(TaskPerson.task_id).where(TaskPerson.user_id == caller.user_id)),
    )


def of_my_projects(caller: Principal):
    mine = select(ProjectMember.project_id).where(ProjectMember.user_id == caller.user_id)
    owned = select(Project.id).where(Project.owner_id == caller.user_id)
    return or_(WorkItem.project_id.in_(mine), WorkItem.project_id.in_(owned))


def of_people_i_lead(caller: Principal):
    """Work of the members, but not tasks about papers only some may know of."""
    led = select(Team.id).where(Team.lead_id == caller.user_id, Team.is_active)
    members = select(TeamMember.user_id).where(TeamMember.team_id.in_(led))
    return and_(
        or_(WorkItem.team_id.in_(led), WorkItem.assignee_id.in_(members)),
        WorkItem.kind != "document",
    )


def visible_tasks(caller: Principal):
    """Tasks a caller may see.

    Their own, ones they raised, review, help with or follow; those of their
    teams, of people they lead and of their projects; and ones nobody has. A
    founder sees all of them, except private ones they have no part in.
    Unassigned work is for people who can do some, not for outside
    professionals and others who only read; in a project, for its people.
    """
    part = on_it(caller)
    if caller.permissions == ALL_PERMISSIONS:
        return select(WorkItem).where(or_(WorkItem.is_private.is_(False), part))
    teams = select(TeamMember.team_id).where(TeamMember.user_id == caller.user_id)
    more = [WorkItem.team_id.in_(teams), of_people_i_lead(caller), of_my_projects(caller)]
    if caller.can("projects.approve"):
        more.append(WorkItem.project_id.is_not(None))
    if any(p.endswith(".write") for p in caller.permissions):
        nobodys = [WorkItem.assignee_id.is_(None), WorkItem.team_id.is_(None)]
        if not caller.can("projects.write"):
            nobodys.append(WorkItem.project_id.is_(None))
        more.append(and_(*nobodys))
    return select(WorkItem).where(or_(part, and_(WorkItem.is_private.is_(False), or_(*more))))


async def create_task(
    session: AsyncSession, *, by: Principal, dedupe_key: str | None = None, **values: Any
) -> WorkItem:
    """Create a task. With a ``dedupe_key``, return the existing one instead."""
    if dedupe_key:
        existing = await session.scalar(select(WorkItem).where(WorkItem.dedupe_key == dedupe_key))
        if existing:
            return existing
    item = WorkItem(created_by=by.name, dedupe_key=dedupe_key, state_since=utcnow(), **values)
    session.add(item)
    await session.flush()
    record(session, by, "task.created", "task", item.id, {"title": {"to": item.title}})
    if item.assignee_id and item.assignee_id != by.user_id:
        await notify(
            session,
            item.assignee_id,
            kind="task",
            message=f"Assigned to you: {item.title}",
            link=f"#/tasks/{item.id}",
            dedupe_key=f"task:{item.id}:assigned:{item.assignee_id}",
        )
    return item


async def open_waits(session: AsyncSession, task_id: int) -> list[str]:
    """What has to be finished before this one."""
    rows = await session.scalars(
        select(WorkItem.title)
        .join(TaskWait, TaskWait.waits_for_id == WorkItem.id)
        .where(TaskWait.task_id == task_id, WorkItem.state.not_in(CLOSED))
        .order_by(WorkItem.id)
    )
    return list(rows)


async def _may_move(session: AsyncSession, item: WorkItem, to: WorkState, by: Principal) -> None:
    """Whether a task is ready for its new state."""
    started = to in (WorkState.IN_PROGRESS, WorkState.REVIEW, WorkState.COMPLETED)
    if started and (waits := await open_waits(session, item.id)):
        raise WorkError(f"It waits for: {', '.join(waits[:5])}")
    if to not in (WorkState.REVIEW, WorkState.COMPLETED):
        return
    parts = await session.scalar(
        select(func.count())
        .select_from(WorkItem)
        .where(WorkItem.parent_id == item.id, WorkItem.state.not_in(CLOSED))
    )
    if parts:
        raise WorkError(f"{parts} of its parts {'is' if parts == 1 else 'are'} still open")
    left = await session.scalar(
        select(func.count())
        .select_from(TaskCheck)
        .where(TaskCheck.task_id == item.id, TaskCheck.done_at.is_(None))
    )
    if left:
        raise WorkError(f"{left} line{'s' * (left > 1)} of the checklist left")
    if item.acceptance_criteria and not (item.completion_evidence or "").strip():
        raise WorkError("This task has acceptance criteria. Record the evidence that they are met.")
    if to == WorkState.COMPLETED and item.reviewer_id and item.reviewer_id != by.user_id:
        raise WorkError("Another person checks this one. Send it for review.")


async def _tell(session: AsyncSession, item: WorkItem, user_ids: Any, says: str, key: str) -> None:
    for user_id in user_ids:
        await notify(
            session, user_id, kind="task", message=f"{says}: {item.title}",
            link=f"#/tasks/{item.id}", dedupe_key=f"task:{item.id}:{key}",
        )  # fmt: skip


async def _after_move(session: AsyncSession, item: WorkItem, was: WorkState, by: Principal) -> None:
    """Tell whoever goes on from here, and free what waited."""
    stamp = f"{utcnow():%Y%m%d%H%M%S%f}"
    if item.state == WorkState.REVIEW and item.reviewer_id:
        await _tell(session, item, [item.reviewer_id], "Please check", f"review:{stamp}")
    if was == WorkState.REVIEW and item.state not in CLOSED and item.assignee_id != by.user_id:
        back = [item.assignee_id] if item.assignee_id else []
        await _tell(session, item, back, "Back from review", f"back:{stamp}")
    if item.state not in CLOSED:
        return
    raiser = await session.scalar(select(User.id).where(User.email == item.created_by))
    people = set(
        await session.scalars(select(TaskPerson.user_id).where(TaskPerson.task_id == item.id))
    )
    done = "Done" if item.state == WorkState.COMPLETED else "Cancelled"
    await _tell(session, item, (people | {raiser}) - {by.user_id, None}, done, f"closed:{stamp}")
    waiting = await session.scalars(
        select(WorkItem)
        .join(TaskWait, TaskWait.task_id == WorkItem.id)
        .where(TaskWait.waits_for_id == item.id, WorkItem.state.not_in(CLOSED))
    )
    for other in list(waiting):
        if await open_waits(session, other.id):
            continue
        if other.state == WorkState.BLOCKED:
            other.state, other.state_since = WorkState.READY, utcnow()
            record(session, by, "task.updated", "task", other.id,
                   {"state": {"from": WorkState.BLOCKED, "to": WorkState.READY}},
                   f"“{item.title}” is closed")  # fmt: skip
        if other.assignee_id:
            await _tell(session, other, [other.assignee_id], "You can start", f"free:{stamp}")


async def update_task(
    session: AsyncSession,
    item: WorkItem,
    values: dict[str, Any],
    *,
    by: Principal,
    from_source: bool = False,
) -> WorkItem:
    """Change a task, enforcing that completion is backed by evidence.

    ``from_source`` is for the record a task follows, see :data:`FOLLOWS`.
    """
    if item.kind in FOLLOWS and not from_source:
        fixed = {"title", "assignee_id", "due_at"} & {
            name for name, value in values.items() if getattr(item, name) != value
        }
        if fixed or values.get("state") in CLOSED:
            raise WorkError(f"Change this in the {FOLLOWS[item.kind]}; the task follows it")
    was = item.state
    changes = apply_changes(item, values)
    if not changes:
        return item
    if "state" in changes:
        if not from_source:
            await _may_move(session, item, item.state, by)
        item.completed_at = utcnow() if item.state == WorkState.COMPLETED else None
        item.state_since = utcnow()
    if "assignee_id" in changes and "assigned_because" not in values:
        item.assigned_because = None
    await session.flush()
    record(session, by, "task.updated", "task", item.id, changes)
    if "state" in changes:
        await _after_move(session, item, was, by)
    if "assignee_id" in changes and item.assignee_id and item.assignee_id != by.user_id:
        await notify(
            session,
            item.assignee_id,
            kind="task",
            message=f"Assigned to you: {item.title}",
            link=f"#/tasks/{item.id}",
            dedupe_key=f"task:{item.id}:assigned:{item.assignee_id}",
        )
    return item


async def follow(
    session: AsyncSession,
    key: str,
    *,
    by: Principal,
    ended: WorkState | None = None,
    evidence: str | None = None,
    state: WorkState | None = None,
    kind: str,
    subject: tuple[str, int],
    description: str,
    **values: Any,
) -> None:
    """Make the task that follows a record agree with it.

    ``ended`` is how the matter closed; without it the task is open, and is
    created or opened again as needed.
    """
    task = await session.scalar(select(WorkItem).where(WorkItem.dedupe_key == key))
    if ended:
        if task and task.state not in CLOSED:
            closing = {"state": ended, "completion_evidence": evidence}
            await update_task(session, task, closing, by=by, from_source=True)
        return
    if task is None:
        await create_task(
            session,
            by=by,
            dedupe_key=key,
            kind=kind,
            description=description,
            subject_type=subject[0],
            subject_id=str(subject[1]),
            state=state or WorkState.READY,
            **values,
        )
        return
    if state or task.state in CLOSED:
        values["state"] = state or WorkState.READY
    await update_task(session, task, values, by=by, from_source=True)


async def sweep_deadlines(
    session: AsyncSession, *, now: datetime | None = None, ahead: timedelta = timedelta(days=2)
) -> dict[str, int]:
    """Notify owners of tasks due soon or overdue. Safe to run any number of times."""
    now = now or utcnow()
    counts = {"due_soon": 0, "overdue": 0}
    items = await session.scalars(
        select(WorkItem).where(
            WorkItem.assignee_id.is_not(None),
            WorkItem.due_at.is_not(None),
            WorkItem.due_at <= now + ahead,
            WorkItem.state.not_in(CLOSED),
        )
    )
    for item in items:
        kind = "overdue" if item.due_at < now else "due_soon"
        label = "Overdue" if kind == "overdue" else "Due soon"
        # Keyed on the due date, so moving a deadline re-arms the reminder.
        counts[kind] += await notify(
            session,
            item.assignee_id,
            kind=kind,
            message=f"{label}: {item.title}",
            link=f"#/tasks/{item.id}",
            dedupe_key=f"task:{item.id}:{kind}:{item.due_at:%Y%m%d%H%M}",
        )
    return counts


__all__ = [
    "WorkError",
    "WorkPriority",
    "create_task",
    "follow",
    "notify",
    "notify_permission",
    "notify_user_named",
    "sweep_deadlines",
    "update_task",
]
