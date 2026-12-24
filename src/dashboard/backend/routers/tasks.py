"""Tasks: giving them out, working on them together, and seeing who has room."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import Field, StringConstraints, field_validator
from sqlalchemy import cast, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB

from src.compliance.service import end_of, today
from src.core.access import leads
from src.core.audit import json_safe
from src.core.enums import WorkPriority, WorkState
from src.core.models import AuditEvent, Team, User, WorkItem
from src.core.permissions import ALL_PERMISSIONS
from src.core.work import CLOSED, visible_tasks
from src.crm.actions import next_actions
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    In,
    Limit,
    Offset,
    Text,
    as_download,
    out,
    read_upload,
    refusals,
)
from src.database.types import utcnow
from src.projects.models import Milestone, Project
from src.tasks.assign import AHEAD, loads, suggest
from src.tasks.models import Away, Every, RepeatingTask
from src.tasks.service import MOST_CHECKS, Tasks, details

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Hours = Annotated[Decimal, Field(gt=0, le=2000, max_digits=7, decimal_places=2)]
Ids = Annotated[list[int], Field(max_length=200)]


class TaskIn(In):
    title: Line
    description: Text | None = None
    priority: WorkPriority = WorkPriority.MEDIUM
    assignee_id: int | None = None
    team_id: int | None = None
    project_id: int | None = None
    milestone_id: int | None = None
    reviewer_id: int | None = None
    starts_on: date | None = None
    due_at: datetime | None = None
    estimate_hours: Hours | None = None
    labels: list[Annotated[str, Field(max_length=60)]] = Field(default=[], max_length=20)
    acceptance_criteria: Text | None = None
    is_private: bool = False
    subject_type: str | None = Field(default=None, max_length=80)
    subject_id: str | None = Field(default=None, max_length=140)

    @field_validator("due_at")
    @classmethod
    def _naive_utc(cls, value: datetime | None) -> datetime | None:
        """Columns hold naive UTC. A day without a time means the end of that day."""
        if value is not None and value.time() == time.min and value.tzinfo is None:
            return end_of(value.date())
        if value is not None and value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
        return value


class NewTaskIn(TaskIn):
    parent_id: int | None = None
    checks: list[Line] = Field(default=[], max_length=MOST_CHECKS)
    followers: Ids = []
    #: Let the platform choose the person.
    choose_for_me: bool = False


class TaskPatch(TaskIn):
    title: Line | None = None
    priority: WorkPriority | None = None
    labels: list[Annotated[str, Field(max_length=60)]] | None = Field(default=None, max_length=20)
    is_private: bool | None = None
    state: WorkState | None = None
    completion_evidence: Text | None = None


class AssignIn(In):
    ids: Annotated[list[int], Field(min_length=1, max_length=200)]
    assignee_id: int | None = None
    team_id: int | None = None
    choose_for_me: bool = False


class PeopleIn(In):
    helpers: Ids = []
    followers: Ids = []


class WaitsIn(In):
    waits_for: Ids


class CheckIn(In):
    text: Line


class TickIn(In):
    done: bool


class CommentIn(In):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000)]
    #: People who should read it, whether or not they were on the task.
    tell: Annotated[list[int], Field(max_length=30)] = []


class TimeIn(In):
    on: date
    hours: Annotated[Decimal, Field(gt=0, le=24, max_digits=4, decimal_places=2)]
    note: str | None = Field(default=None, max_length=500)


class RepeatIn(In):
    title: Line
    description: Text | None = None
    acceptance_criteria: Text | None = None
    checks: list[Line] = Field(default=[], max_length=MOST_CHECKS)
    labels: list[Annotated[str, Field(max_length=60)]] = Field(default=[], max_length=20)
    priority: WorkPriority = WorkPriority.MEDIUM
    estimate_hours: Hours | None = None
    assignee_id: int | None = None
    team_id: int | None = None
    project_id: int | None = None
    every: Every
    first_on: date
    days_to_do: int = Field(default=1, ge=0, le=365)


class SwitchIn(In):
    is_active: bool


class AwayIn(In):
    user_id: int
    starts_on: date
    ends_on: date


def task_out(item: WorkItem) -> dict[str, Any]:
    return out(
        item,
        is_overdue=bool(item.due_at and item.due_at < utcnow() and item.state not in CLOSED),
    )


# -- lists ---------------------------------------------------------------------


@router.get("/next")
async def my_next_actions(session: Session, caller: Caller, days: int = Query(14, ge=1, le=90)):
    """Everything waiting for the caller: approvals, tasks, meetings, drafts, problems."""
    items = await next_actions(session, caller, days=days)
    return {"total": len(items), "late": sum(a["late"] for a in items), "items": items}


@router.get("")
async def list_tasks(
    session: Session,
    caller: Caller,
    mine: bool = False,
    include_closed: bool = False,
    assignee_id: int | None = None,
    unassigned: bool = False,
    team_id: int | None = None,
    project_id: int | None = None,
    milestone_id: int | None = None,
    state: WorkState | None = None,
    label: str | None = Query(None, max_length=60),
    q: str | None = Query(None, max_length=200),
    due_from: date | None = None,
    due_until: date | None = None,
    late: bool = False,
    limit: Limit = 100,
    offset: Offset = 0,
):
    query = visible_tasks(caller)
    for column, value in (
        (WorkItem.assignee_id, caller.user_id if mine else assignee_id),
        (WorkItem.team_id, team_id), (WorkItem.project_id, project_id),
        (WorkItem.milestone_id, milestone_id), (WorkItem.state, state),
    ):  # fmt: skip
        if value is not None:
            query = query.where(column == value)
    if unassigned:
        query = query.where(WorkItem.assignee_id.is_(None))
    if label:
        held = cast(WorkItem.labels, JSONB)
        query = query.where(held.contains([label.strip().casefold()]))
    if q:
        query = query.where(
            or_(WorkItem.title.icontains(q, autoescape=True),
                WorkItem.description.icontains(q, autoescape=True))
        )  # fmt: skip
    if due_from:
        query = query.where(WorkItem.due_at >= datetime.combine(due_from, datetime.min.time()))
    if due_until:
        end = datetime.combine(due_until + timedelta(days=1), datetime.min.time())
        query = query.where(WorkItem.due_at < end)
    if late:
        query = query.where(WorkItem.due_at < utcnow())
    if late or not (include_closed or state):
        query = query.where(WorkItem.state.not_in(CLOSED))
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    items = await session.scalars(
        query.order_by(WorkItem.due_at.asc().nulls_last(), WorkItem.id).limit(limit).offset(offset)
    )
    return {"total": total, "items": [task_out(i) for i in items]}


@router.get("/choices")
async def choices(session: Session, caller: Caller):
    """What a task can be given to and belong to, for the forms."""
    people = await session.scalars(select(User).where(User.is_active).order_by(User.full_name))
    teams = await session.scalars(select(Team).where(Team.is_active).order_by(Team.name))
    projects: list = []
    if caller.can("projects.read"):
        rows = await session.scalars(
            select(Project).where(Project.state == "active").order_by(Project.name)
        )
        projects = [
            {"id": p.id, "name": p.name,
             "milestones": [{"id": m.id, "title": m.title} for m in p.milestones
                            if m.state in ("planned", "in_progress")]}
            for p in rows.unique()
        ]  # fmt: skip
    return {
        "people": [{"id": u.id, "full_name": u.full_name} for u in people],
        "teams": [{"id": t.id, "name": t.name, "lead_id": t.lead_id} for t in teams],
        "projects": projects,
        "leads_someone": bool(await leads(session, caller.user_id)),
    }


@router.get("/workload")
async def show_workload(session: Session, caller: Caller, days: int = Query(AHEAD, ge=1, le=90)):
    """How full people are. A lead sees the team, who runs projects or the company sees all."""
    query = select(User).where(User.is_active).order_by(User.full_name)
    everybody = caller.permissions == ALL_PERMISSIONS or caller.can("projects.approve")
    if not everybody:
        query = query.where(User.id.in_(await leads(session, caller.user_id) | {caller.user_id}))
    until = today() + timedelta(days=days)
    held = await loads(session, await session.scalars(query), until)
    waiting = await session.scalar(
        select(func.count()).select_from(
            visible_tasks(caller)
            .where(WorkItem.assignee_id.is_(None), WorkItem.state.not_in(CLOSED))
            .subquery()
        )
    )
    return {
        "until": until, "nobody_has": waiting,
        "items": [
            {"user_id": x.user.id, "full_name": x.user.full_name, "skills": x.user.skills,
             "weekly_hours": x.user.weekly_hours, "tasks": x.tasks, "late": x.late,
             "hours_taken": round(x.taken, 1), "hours_there": round(x.room, 1),
             "is_over": x.taken > x.room,
             "away": [{"starts_on": a, "ends_on": b} for a, b in x.away]}
            for x in held.values()
        ],
    }  # fmt: skip


# -- repeating tasks and days away -------------------------------------------------


@router.get("/repeats")
async def list_repeats(session: Session, caller: Caller):
    rows = await session.scalars(
        select(RepeatingTask).order_by(RepeatingTask.next_on, RepeatingTask.id)
    )
    led = set(
        await session.scalars(select(Team.id).where(Team.lead_id == caller.user_id, Team.is_active))
    )
    everything = caller.permissions == ALL_PERMISSIONS
    return {
        "items": [
            out(r) for r in rows
            if everything or r.created_by == caller.name or r.assignee_id == caller.user_id
            or r.team_id in led
        ]
    }  # fmt: skip


@router.post("/repeats", status_code=201)
async def add_repeat(payload: RepeatIn, session: Session, caller: Caller):
    async with refusals():
        item = await Tasks(session, caller).add_repeat(payload.model_dump())
        await session.commit()
        return out(item)


@router.patch("/repeats/{repeat_id}")
async def switch_repeat(repeat_id: int, payload: SwitchIn, session: Session, caller: Caller):
    async with refusals():
        item = await Tasks(session, caller).switch_repeat(repeat_id, payload.is_active)
        await session.commit()
        await session.refresh(item)
        return out(item)


@router.delete("/repeats/{repeat_id}", status_code=204)
async def drop_repeat(repeat_id: int, session: Session, caller: Caller) -> None:
    async with refusals():
        await Tasks(session, caller).drop_repeat(repeat_id)
        await session.commit()


@router.get("/away")
async def list_away(session: Session, caller: Caller):
    """Who is not there and when. Colleagues need to know it to plan."""
    rows = await session.execute(
        select(Away, User.full_name)
        .join(User, User.id == Away.user_id)
        .where(Away.ends_on >= today(), User.is_active)
        .order_by(Away.starts_on, Away.id)
    )
    return {"items": [out(a, full_name=name) for a, name in rows]}


@router.post("/away", status_code=201)
async def add_away(payload: AwayIn, session: Session, caller: Caller):
    async with refusals():
        item = await Tasks(session, caller).add_away(
            payload.user_id, payload.starts_on, payload.ends_on
        )
        await session.commit()
        return out(item)


@router.delete("/away/{away_id}", status_code=204)
async def drop_away(away_id: int, session: Session, caller: Caller) -> None:
    async with refusals():
        await Tasks(session, caller).drop_away(away_id)
        await session.commit()


# -- making and giving out ------------------------------------------------------------


@router.post("", status_code=201)
async def add_task(payload: NewTaskIn, session: Session, caller: Caller):
    values = payload.model_dump()
    auto = values.pop("choose_for_me")
    async with refusals():
        item = await Tasks(session, caller).add(values, auto=auto)
        await session.commit()
        await session.refresh(item)
        return task_out(item)


@router.post("/assign")
async def assign_many(payload: AssignIn, session: Session, caller: Caller):
    """Give several tasks to a person, a team, or whoever fits best."""
    async with refusals():
        result = await Tasks(session, caller).assign_many(
            payload.ids, assignee_id=payload.assignee_id, team_id=payload.team_id,
            auto=payload.choose_for_me,
        )  # fmt: skip
        await session.commit()
        return result


# -- one task ------------------------------------------------------------------------------


@router.get("/{task_id}")
async def get_task(task_id: int, session: Session, caller: Caller):
    desk = Tasks(session, caller)
    async with refusals():
        item = await desk.get(task_id)
    found = await details(session, item, caller)
    parent = None
    if item.parent_id:
        parent = await session.scalar(visible_tasks(caller).where(WorkItem.id == item.parent_id))
    project = await session.get(Project, item.project_id) if item.project_id else None
    step = await session.get(Milestone, item.milestone_id) if item.milestone_id else None
    events = await session.scalars(
        select(AuditEvent)
        .where(AuditEvent.entity_type == "task", AuditEvent.entity_id == str(item.id))
        .order_by(AuditEvent.id.desc())
        .limit(50)
    )
    for name in ("parts", "waits_for", "waited_for_by"):
        found[name] = [task_out(t) for t in found[name]]
    for name in ("checks", "comments", "files", "time"):
        found[name] = [
            json_safe({
                c.key: getattr(row, c.key)
                for c in row.__mapper__.column_attrs if c.key != "content"
            })
            for row in found[name]
        ]  # fmt: skip
    return task_out(item) | json_safe(found) | {
        "standing": await desk.standing(item),
        "parent": parent and {"id": parent.id, "title": parent.title},
        "project": project and {"id": project.id, "name": project.name},
        "milestone": step and {"id": step.id, "title": step.title},
        "history": [
            {"at": e.occurred_at, "by": e.actor, "action": e.action, "changes": e.changes,
             "reason": e.reason}
            for e in events
        ],
    }  # fmt: skip


@router.patch("/{task_id}")
async def change_task(task_id: int, payload: TaskPatch, session: Session, caller: Caller):
    values = payload.model_dump(exclude_unset=True)
    for name in ("title", "priority", "state", "is_private", "labels"):
        if name in values and values[name] is None:
            del values[name]
    desk = Tasks(session, caller)
    async with refusals():
        item = await desk.change(await desk.get(task_id), values)
        await session.commit()
        await session.refresh(item)
        return task_out(item)


@router.get("/{task_id}/suggestions")
async def show_suggestions(task_id: int, session: Session, caller: Caller):
    """Who could take it, best first, with the reason. Changes nothing."""
    async with refusals():
        item = await Tasks(session, caller).changeable(task_id)
        return {"items": await suggest(session, item)}


@router.put("/{task_id}/people", status_code=204)
async def set_people(task_id: int, payload: PeopleIn, session: Session, caller: Caller) -> None:
    desk = Tasks(session, caller)
    async with refusals():
        await desk.set_people(
            await desk.changeable(task_id), helpers=payload.helpers, followers=payload.followers
        )
        await session.commit()


@router.put("/{task_id}/follow", status_code=204)
async def follow_task(task_id: int, session: Session, caller: Caller) -> None:
    desk = Tasks(session, caller)
    async with refusals():
        await desk.follow(await desk.get(task_id), True)
        await session.commit()


@router.delete("/{task_id}/follow", status_code=204)
async def unfollow_task(task_id: int, session: Session, caller: Caller) -> None:
    desk = Tasks(session, caller)
    async with refusals():
        await desk.follow(await desk.get(task_id), False)
        await session.commit()


@router.put("/{task_id}/waits-for", status_code=204)
async def set_waits(task_id: int, payload: WaitsIn, session: Session, caller: Caller) -> None:
    desk = Tasks(session, caller)
    async with refusals():
        await desk.set_waits(await desk.changeable(task_id), payload.waits_for)
        await session.commit()


@router.post("/{task_id}/checks", status_code=201)
async def add_check(task_id: int, payload: CheckIn, session: Session, caller: Caller):
    desk = Tasks(session, caller)
    async with refusals():
        line = await desk.add_check(await desk.workable(task_id), payload.text)
        await session.commit()
        return out(line)


@router.put("/{task_id}/checks/{check_id}", status_code=204)
async def tick(
    task_id: int, check_id: int, payload: TickIn, session: Session, caller: Caller
) -> None:
    desk = Tasks(session, caller)
    async with refusals():
        await desk.tick(await desk.workable(task_id), check_id, payload.done)
        await session.commit()


@router.delete("/{task_id}/checks/{check_id}", status_code=204)
async def drop_check(task_id: int, check_id: int, session: Session, caller: Caller) -> None:
    desk = Tasks(session, caller)
    async with refusals():
        await desk.drop_check(await desk.changeable(task_id), check_id)
        await session.commit()


@router.post("/{task_id}/comments", status_code=201)
async def add_comment(task_id: int, payload: CommentIn, session: Session, caller: Caller):
    desk = Tasks(session, caller)
    async with refusals():
        remark = await desk.comment(await desk.get(task_id), payload.text, payload.tell)
        await session.commit()
        return out(remark)


@router.post("/{task_id}/files", status_code=201)
async def add_file(
    task_id: int,
    request: Request,
    session: Session,
    caller: Caller,
    filename: Annotated[str, Query(min_length=1, max_length=300)],
):
    """The request body is the file itself."""
    content, name = await read_upload(request, filename)
    desk = Tasks(session, caller)
    async with refusals():
        file = await desk.add_file(await desk.workable(task_id), name, content)
        await session.commit()
        return {"id": file.id, "filename": file.filename, "size": file.size}


@router.get("/{task_id}/files/{file_id}")
async def get_file(task_id: int, file_id: int, session: Session, caller: Caller):
    desk = Tasks(session, caller)
    async with refusals():
        file = await desk.file(await desk.get(task_id), file_id)
    return as_download(file.content, file.filename)


@router.delete("/{task_id}/files/{file_id}", status_code=204)
async def drop_file(task_id: int, file_id: int, session: Session, caller: Caller) -> None:
    desk = Tasks(session, caller)
    async with refusals():
        await desk.drop_file(await desk.changeable(task_id), file_id)
        await session.commit()


@router.post("/{task_id}/time", status_code=204)
async def log_time(task_id: int, payload: TimeIn, session: Session, caller: Caller) -> None:
    desk = Tasks(session, caller)
    async with refusals():
        await desk.log_time(await desk.workable(task_id), **payload.model_dump())
        await session.commit()


@router.delete("/{task_id}/time/{time_id}", status_code=204)
async def drop_time(task_id: int, time_id: int, session: Session, caller: Caller) -> None:
    desk = Tasks(session, caller)
    async with refusals():
        await desk.drop_time(await desk.get(task_id), time_id)
        await session.commit()


__all__ = ["router", "task_out"]
