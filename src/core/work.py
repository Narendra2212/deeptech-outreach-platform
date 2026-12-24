"""Tasks and notifications."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import apply_changes, record
from src.core.enums import WorkPriority, WorkState
from src.core.identity import Principal
from src.core.models import Notification, User, WorkItem
from src.core.permissions import ALL_PERMISSIONS, ROLES
from src.database.types import utcnow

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
    roles = {role for role, granted in ROLES.items() if permission in granted}
    users = await session.scalars(select(User).where(User.is_active.is_(True)))
    sent = 0
    for user in users:
        if user.email != exclude and roles.intersection(user.role_names):
            sent += await notify(session, user.id, **notice)
    return sent


async def notify_user_named(session: AsyncSession, email: str, **notice: Any) -> bool:
    user_id = await session.scalar(select(User.id).where(User.email == email))
    return bool(user_id) and await notify(session, user_id, **notice)


def visible_tasks(caller: Principal):
    """Tasks a caller may see: their own, ones they raised, ones nobody has.

    A founder sees all of them. Unassigned work is for people who can do some,
    not for outside professionals and others who only read.
    """
    if caller.permissions == ALL_PERMISSIONS:
        return select(WorkItem)
    if not any(p.endswith(".write") for p in caller.permissions):
        return select(WorkItem).where(
            or_(WorkItem.assignee_id == caller.user_id, WorkItem.created_by == caller.name)
        )
    return select(WorkItem).where(
        or_(
            WorkItem.assignee_id == caller.user_id,
            WorkItem.created_by == caller.name,
            WorkItem.assignee_id.is_(None),
        )
    )


async def create_task(
    session: AsyncSession, *, by: Principal, dedupe_key: str | None = None, **values: Any
) -> WorkItem:
    """Create a task. With a ``dedupe_key``, return the existing one instead."""
    if dedupe_key:
        existing = await session.scalar(select(WorkItem).where(WorkItem.dedupe_key == dedupe_key))
        if existing:
            return existing
    item = WorkItem(created_by=by.name, dedupe_key=dedupe_key, **values)
    session.add(item)
    await session.flush()
    record(session, by, "task.created", "task", item.id, {"title": {"to": item.title}})
    if item.assignee_id and item.assignee_id != by.user_id:
        await notify(
            session,
            item.assignee_id,
            kind="task",
            message=f"Assigned to you: {item.title}",
            link="#/inbox",
            dedupe_key=f"task:{item.id}:assigned:{item.assignee_id}",
        )
    return item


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
    changes = apply_changes(item, values)
    if not changes:
        return item
    if "state" in changes:
        if item.state == WorkState.COMPLETED:
            if item.acceptance_criteria and not (item.completion_evidence or "").strip():
                raise WorkError(
                    "This task has acceptance criteria. Record the evidence that they are met."
                )
            item.completed_at = utcnow()
        else:
            item.completed_at = None
    await session.flush()
    record(session, by, "task.updated", "task", item.id, changes)
    if "assignee_id" in changes and item.assignee_id and item.assignee_id != by.user_id:
        await notify(
            session,
            item.assignee_id,
            kind="task",
            message=f"Assigned to you: {item.title}",
            link="#/inbox",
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
            link="#/inbox",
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
