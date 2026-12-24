"""Working on tasks together: parts, order, people, files, hours and repeats."""

from __future__ import annotations

import calendar
import hashlib
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.service import end_of, today
from src.core.access import leads
from src.core.audit import apply_changes, record
from src.core.enums import WorkState
from src.core.identity import Principal, tidy_words
from src.core.models import Team, TeamMember, User, WorkItem
from src.core.permissions import ALL_PERMISSIONS
from src.core.work import (
    CLOSED,
    FOLLOWS,
    WorkError,
    create_task,
    notify,
    update_task,
    visible_tasks,
)
from src.database.types import utcnow
from src.projects.models import Milestone, MilestoneState, Project, ProjectMember
from src.tasks.assign import give_to_best
from src.tasks.models import (
    Away,
    Every,
    RepeatingTask,
    TaskCheck,
    TaskComment,
    TaskFile,
    TaskPerson,
    TaskTime,
    TaskWait,
)

REPEATER = Principal("repeating tasks")
MOST_PARTS = 100
MOST_CHECKS = 50
MOST_FILES = 20
#: What a helper may change. The rest is for whoever is responsible or asked for it.
HELPER_FIELDS = {"state", "completion_evidence"}


class Tasks:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    async def get(self, task_id: int) -> WorkItem:
        """Only what the caller may see. Anything else does not exist for them."""
        item = await self.session.scalar(visible_tasks(self.by).where(WorkItem.id == task_id))
        if item is None:
            raise LookupError(f"No task {task_id}")
        return item

    # -- who may do what -----------------------------------------------------------

    async def standing(self, item: WorkItem) -> str:
        """``change`` everything, ``work`` on it, or only ``see`` and comment."""
        by = self.by
        if by.permissions == ALL_PERMISSIONS or by.name == item.created_by:
            return "change"
        if by.user_id is None:
            return "see"
        if item.assignee_id == by.user_id:
            return "change"
        if item.project_id:
            project = await self.session.get(Project, item.project_id)
            if by.can("projects.approve") or project.owner_id == by.user_id:
                return "change"
        if item.team_id:
            team = await self.session.get(Team, item.team_id)
            if team.lead_id == by.user_id:
                return "change"
            member = await self.session.get(TeamMember, (item.team_id, by.user_id))
            if member and item.assignee_id is None:
                return "change"
        elif item.assignee_id is None and any(p.endswith(".write") for p in by.permissions):
            return "change"
        if item.assignee_id in await leads(self.session, by.user_id):
            return "change"
        person = await self.session.get(TaskPerson, (item.id, by.user_id))
        if item.reviewer_id == by.user_id or (person and person.helps):
            return "work"
        return "see"

    async def _need(self, item: WorkItem, *enough: str) -> None:
        if await self.standing(item) not in enough:
            raise WorkError("You can see this task and comment on it, not change it")

    async def changeable(self, task_id: int) -> WorkItem:
        item = await self.get(task_id)
        await self._need(item, "change")
        return item

    async def workable(self, task_id: int) -> WorkItem:
        item = await self.get(task_id)
        await self._need(item, "change", "work")
        return item

    # -- making and changing -----------------------------------------------------------

    async def _check(self, values: dict[str, Any], item: WorkItem | None = None) -> None:
        def now(name: str) -> Any:
            return values.get(name, getattr(item, name) if item else None)

        for field in ("assignee_id", "reviewer_id"):
            if values.get(field) is not None:
                user = await self.session.get(User, values[field])
                if user is None or not user.is_active:
                    raise WorkError("Choose someone with an active account")
        if now("reviewer_id") and now("reviewer_id") == now("assignee_id"):
            raise WorkError("Somebody else has to check the work")
        if values.get("team_id"):
            team = await self.session.get(Team, values["team_id"])
            if team is None or not team.is_active:
                raise WorkError("Choose a team that exists")
        if values.get("milestone_id"):
            step = await self.session.get(Milestone, values["milestone_id"])
            if step is None or now("project_id") not in (None, step.project_id):
                raise WorkError("That milestone belongs to another project")
            if step.state in (MilestoneState.COMPLETED, MilestoneState.CANCELLED):
                raise WorkError("That milestone is closed")
            values["project_id"] = step.project_id
        elif item and values.get("project_id", item.project_id) != item.project_id:
            # The milestone stays behind with the old project.
            values["milestone_id"] = None
        if values.get("project_id") and (item is None or item.project_id != values["project_id"]):
            await self._may_join_project(values["project_id"])
        start, due = now("starts_on"), now("due_at")
        if start and due and end_of(start) > end_of(due.date()):
            raise WorkError("It cannot be due before it starts")
        if "labels" in values:
            values["labels"] = tidy_words(values["labels"] or [])

    async def _may_join_project(self, project_id: int) -> None:
        project = await self.session.get(Project, project_id)
        if project is None:
            raise WorkError(f"No project {project_id}")
        member = await self.session.get(ProjectMember, (project_id, self.by.user_id or 0))
        if not (member or self.by.can("projects.write") or project.owner_id == self.by.user_id):
            raise WorkError("You are not in that project")

    async def add(self, values: dict[str, Any], *, auto: bool = False) -> WorkItem:
        checks, people = values.pop("checks", []), values.pop("followers", [])
        parent_id = values.get("parent_id")
        if parent_id:
            parent = await self.workable(parent_id)
            if parent.parent_id:
                raise WorkError("A part cannot have parts of its own")
            if parent.state in CLOSED:
                raise WorkError("That task is closed")
            values["is_private"] = parent.is_private
            for field in ("project_id", "milestone_id", "team_id"):
                values[field] = values.get(field) or getattr(parent, field)
        await self._check(values)
        item = await create_task(self.session, by=self.by, **values)
        for text in checks:
            await self.add_check(item, text)
        if people:
            await self.set_people(item, followers=people)
        if auto and item.assignee_id is None:
            if not await give_to_best(self.session, item):
                raise WorkError("Nobody suitable has time. Choose a person or a team.")
        elif item.assignee_id is None and item.team_id:
            team = await self.session.get(Team, item.team_id)
            if team.assigns_itself:
                await give_to_best(self.session, item)
        return item

    async def change(self, item: WorkItem, values: dict[str, Any]) -> WorkItem:
        enough = ("change", "work") if set(values) <= HELPER_FIELDS else ("change",)
        await self._need(item, *enough)
        await self._check(values, item)
        return await update_task(self.session, item, values, by=self.by)

    async def assign_many(
        self, ids: Iterable[int], *, assignee_id: int | None, team_id: int | None, auto: bool
    ) -> dict[str, Any]:
        """Hand out several at once. One that cannot be changed does not stop the others."""
        done, refused = [], []
        for task_id in dict.fromkeys(ids):
            try:
                async with self.session.begin_nested():
                    item = await self.changeable(task_id)
                    if item.kind in FOLLOWS:
                        raise WorkError(f"Change this in the {FOLLOWS[item.kind]}")
                    values: dict[str, Any] = {}
                    if team_id:
                        values["team_id"] = team_id
                    if assignee_id:
                        values["assignee_id"] = assignee_id
                    if values:
                        await self.change(item, values)
                    if auto and not await give_to_best(self.session, item):
                        raise WorkError("Nobody suitable has time")
            except (WorkError, LookupError) as exc:
                refused.append({"id": task_id, "why": str(exc)})
            else:
                done.append(task_id)
        return {"done": done, "refused": refused}

    # -- people, parts and order ---------------------------------------------------------

    async def set_people(
        self, item: WorkItem, *, helpers: Iterable[int] = (), followers: Iterable[int] = ()
    ) -> None:
        wanted = dict.fromkeys(followers, False) | dict.fromkeys(helpers, True)
        wanted.pop(item.assignee_id, None)
        held = {
            p.user_id: p
            for p in await self.session.scalars(
                select(TaskPerson).where(TaskPerson.task_id == item.id)
            )
        }
        for user_id in held.keys() - wanted.keys():
            await self.session.delete(held[user_id])
        for user_id, helps in wanted.items():
            if user_id in held:
                held[user_id].helps = helps
                continue
            await self._check({"assignee_id": user_id})
            self.session.add(TaskPerson(task_id=item.id, user_id=user_id, helps=helps))
            if user_id != self.by.user_id:
                await self._tell(item, user_id, "You are asked to help with" if helps
                                 else "You now follow", f"joined:{helps}")  # fmt: skip
        await self.session.flush()
        record(self.session, self.by, "task.people", "task", item.id,
               {"people": {"from": sorted(held), "to": sorted(wanted)}})  # fmt: skip

    async def follow(self, item: WorkItem, on: bool) -> None:
        held = await self.session.get(TaskPerson, (item.id, self.by.user_id))
        if on and held is None:
            self.session.add(TaskPerson(task_id=item.id, user_id=self.by.user_id, helps=False))
        elif not on and held:
            await self.session.delete(held)
        await self.session.flush()

    async def _tell(self, item: WorkItem, user_id: int, says: str, key: str) -> None:
        await notify(
            self.session, user_id, kind="task", message=f"{says}: {item.title}",
            link=f"#/tasks/{item.id}", dedupe_key=f"task:{item.id}:{key}"[:200],
        )  # fmt: skip

    async def set_waits(self, item: WorkItem, ids: Iterable[int]) -> None:
        """What has to be finished first. Circles are refused."""
        wanted = sorted(set(ids))
        for task_id in wanted:
            await self.get(task_id)
        links: dict[int, set[int]] = defaultdict(set)
        # Locked, so that two links made at once cannot close a circle together.
        await self.session.execute(select(func.pg_advisory_xact_lock(func.hashtext("task_waits"))))
        for row in await self.session.scalars(select(TaskWait)):
            links[row.task_id].add(row.waits_for_id)
        seen, queue = set(), list(wanted)
        while queue:
            current = queue.pop()
            if current == item.id:
                raise WorkError("That would make tasks wait for each other in a circle")
            if current not in seen:
                seen.add(current)
                queue += links[current]
        before = sorted(links[item.id])
        await self.session.execute(delete(TaskWait).where(TaskWait.task_id == item.id))
        self.session.add_all(TaskWait(task_id=item.id, waits_for_id=i) for i in wanted)
        await self.session.flush()
        if before != wanted:
            record(self.session, self.by, "task.waits", "task", item.id,
                   {"waits_for": {"from": before, "to": wanted}})  # fmt: skip

    # -- checklist, words, files and hours -------------------------------------------------

    async def add_check(self, item: WorkItem, text: str) -> TaskCheck:
        count = await self.session.scalar(
            select(func.count()).select_from(TaskCheck).where(TaskCheck.task_id == item.id)
        )
        if count >= MOST_CHECKS:
            raise WorkError(f"A checklist has {MOST_CHECKS} lines at most")
        line = TaskCheck(task_id=item.id, text=text)
        self.session.add(line)
        await self.session.flush()
        return line

    async def _part(self, model: type, item: WorkItem, part_id: int) -> Any:
        found = await self.session.get(model, part_id)
        if found is None or found.task_id != item.id:
            raise LookupError(f"Nothing with number {part_id} on this task")
        return found

    async def tick(self, item: WorkItem, check_id: int, done: bool) -> None:
        line = await self._part(TaskCheck, item, check_id)
        line.done_by, line.done_at = (self.by.name, utcnow()) if done else (None, None)
        record(self.session, self.by, "task.check", "task", item.id,
               {line.text[:200]: {"to": done}})  # fmt: skip
        await self.session.flush()

    async def drop_check(self, item: WorkItem, check_id: int) -> None:
        await self.session.delete(await self._part(TaskCheck, item, check_id))
        await self.session.flush()

    async def comment(self, item: WorkItem, text: str, tell: Iterable[int] = ()) -> TaskComment:
        """Everyone on the task hears of it. Somebody named who was not on it now follows it."""
        remark = TaskComment(task_id=item.id, author=self.by.name, text=text)
        self.session.add(remark)
        people = set(
            await self.session.scalars(
                select(TaskPerson.user_id).where(TaskPerson.task_id == item.id)
            )
        )
        for user_id in set(tell) - people - {item.assignee_id, self.by.user_id}:
            if item.is_private:
                await self._need(item, "change")
            await self._check({"assignee_id": user_id})
            self.session.add(TaskPerson(task_id=item.id, user_id=user_id, helps=False))
            people.add(user_id)
        await self.session.flush()
        raiser = await self.session.scalar(select(User.id).where(User.email == item.created_by))
        for user_id in (people | {item.assignee_id, raiser}) - {None, self.by.user_id}:
            await self._tell(item, user_id, f"{self.by.name} wrote on", f"comment:{remark.id}")
        return remark

    async def add_file(self, item: WorkItem, filename: str, content: bytes) -> TaskFile:
        if not content:
            raise WorkError("The file is empty")
        digest = hashlib.sha256(content).hexdigest()
        held = list(
            await self.session.scalars(select(TaskFile.sha256).where(TaskFile.task_id == item.id))
        )
        if digest in held:
            raise WorkError("This file is already attached")
        if len(held) >= MOST_FILES:
            raise WorkError(f"A task holds {MOST_FILES} files at most")
        file = TaskFile(
            task_id=item.id, filename=filename, content=content, size=len(content),
            sha256=digest, added_by=self.by.name,
        )  # fmt: skip
        self.session.add(file)
        await self.session.flush()
        record(self.session, self.by, "task.file_added", "task", item.id,
               {"file": {"to": filename}, "sha256": {"to": digest}})  # fmt: skip
        return file

    async def file(self, item: WorkItem, file_id: int) -> TaskFile:
        file = await self._part(TaskFile, item, file_id)
        await self.session.refresh(file, ["content"])
        return file

    async def drop_file(self, item: WorkItem, file_id: int) -> None:
        file = await self._part(TaskFile, item, file_id)
        record(self.session, self.by, "task.file_removed", "task", item.id,
               {"file": {"from": file.filename}})  # fmt: skip
        await self.session.delete(file)
        await self.session.flush()

    async def log_time(self, item: WorkItem, on: date, hours: Decimal, note: str | None) -> None:
        """Hours are entered by the person who worked them, for themselves."""
        if self.by.user_id is None:
            raise WorkError("Sign in with your own account to enter hours")
        if on > today():
            raise WorkError("That day is in the future")
        same_day = await self.session.scalar(
            select(func.coalesce(func.sum(TaskTime.hours), 0)).where(
                TaskTime.user_id == self.by.user_id, TaskTime.on == on
            )
        )
        if same_day + hours > 24:
            raise WorkError("That makes more than 24 hours on one day")
        self.session.add(
            TaskTime(task_id=item.id, user_id=self.by.user_id, on=on, hours=hours, note=note)
        )
        await self.session.flush()

    async def drop_time(self, item: WorkItem, time_id: int) -> None:
        entry = await self._part(TaskTime, item, time_id)
        if entry.user_id != self.by.user_id:
            raise WorkError("Only the person who entered these hours can remove them")
        await self.session.delete(entry)
        await self.session.flush()

    # -- repeats ------------------------------------------------------------------------------

    async def add_repeat(self, values: dict[str, Any]) -> RepeatingTask:
        await self._check(dict(values))
        first = values["first_on"]
        if first < today():
            raise WorkError("The first day is in the past")
        values["labels"] = tidy_words(values.get("labels") or [])
        item = RepeatingTask(**values, next_on=first, created_by=self.by.name)
        self.session.add(item)
        await self.session.flush()
        record(self.session, self.by, "repeat.added", "repeating_task", item.id,
               {"title": {"to": item.title}, "every": {"to": item.every}})  # fmt: skip
        return item

    async def _own_repeat(self, repeat_id: int) -> RepeatingTask:
        item = await self.session.get(RepeatingTask, repeat_id)
        if item is None:
            raise LookupError(f"No repeating task {repeat_id}")
        team = await self.session.get(Team, item.team_id) if item.team_id else None
        mine = item.created_by == self.by.name or self.by.permissions == ALL_PERMISSIONS
        if not (mine or (team and team.lead_id == self.by.user_id)):
            raise WorkError("Only the person who set this up, or the team's lead, can change it")
        return item

    async def switch_repeat(self, repeat_id: int, on: bool) -> RepeatingTask:
        item = await self._own_repeat(repeat_id)
        if changes := apply_changes(item, {"is_active": on}):
            if on:
                item.next_on = next_day(item, today() - timedelta(days=1))
            record(self.session, self.by, "repeat.switched", "repeating_task", item.id, changes)
        await self.session.flush()
        return item

    async def drop_repeat(self, repeat_id: int) -> None:
        item = await self._own_repeat(repeat_id)
        record(self.session, self.by, "repeat.removed", "repeating_task", item.id,
               {"title": {"from": item.title}})  # fmt: skip
        await self.session.delete(item)
        await self.session.flush()

    # -- days away ---------------------------------------------------------------------------------

    async def add_away(self, user_id: int, start: date, end: date) -> Away:
        await self._over(user_id)
        if end < start or end < today():
            raise WorkError("Choose days that are still to come")
        same = await self.session.scalar(
            select(Away.id).where(
                Away.user_id == user_id, Away.starts_on <= end, Away.ends_on >= start
            )
        )
        if same:
            raise WorkError("Some of these days are entered already")
        item = Away(user_id=user_id, starts_on=start, ends_on=end)
        self.session.add(item)
        await self.session.flush()
        record(self.session, self.by, "away.added", "away", item.id,
               {"user": {"to": user_id}, "from": {"to": start}, "until": {"to": end}})  # fmt: skip
        return item

    async def _over(self, user_id: int) -> None:
        if user_id == self.by.user_id or self.by.permissions == ALL_PERMISSIONS:
            return
        if user_id not in await leads(self.session, self.by.user_id):
            raise WorkError("You can enter days for yourself and for people you lead")

    async def drop_away(self, away_id: int) -> None:
        item = await self.session.get(Away, away_id)
        if item is None:
            raise LookupError(f"No days away {away_id}")
        await self._over(item.user_id)
        record(self.session, self.by, "away.removed", "away", item.id)
        await self.session.delete(item)
        await self.session.flush()


def _months_later(first: date, months: int) -> date:
    year, month = divmod(first.month - 1 + months, 12)
    year += first.year
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(first.day, last))


def next_day(item: RepeatingTask, after: date) -> date:
    """The first of its days later than ``after``."""
    if after < item.first_on:
        return item.first_on
    if item.every in (Every.DAY, Every.WORKDAY):
        day = after + timedelta(days=1)
        while item.every == Every.WORKDAY and day.weekday() > 4:
            day += timedelta(days=1)
        return day
    if item.every == Every.WEEK:
        return after + timedelta(days=7 - (after - item.first_on).days % 7)
    size = {Every.MONTH: 1, Every.QUARTER: 3, Every.YEAR: 12}[item.every]
    months = (after.year - item.first_on.year) * 12 + after.month - item.first_on.month
    count = max(months // size, 0)
    while (day := _months_later(item.first_on, count * size)) <= after:
        count += 1
    return day


async def run_repeats(session: AsyncSession) -> dict[str, int]:
    """Make the tasks whose day has come. Days missed while nothing ran make one, not many."""
    on = today()
    made = 0
    rows = await session.scalars(
        select(RepeatingTask)
        .where(RepeatingTask.is_active, RepeatingTask.next_on <= on)
        .order_by(RepeatingTask.id)
        .with_for_update(skip_locked=True)
    )
    for item in list(rows):
        day = item.next_on
        while (later := next_day(item, day)) <= on:
            day = later
        values = {n: getattr(item, n) for n in (
            "title", "description", "acceptance_criteria", "labels", "priority",
            "estimate_hours", "assignee_id", "team_id", "project_id")}  # fmt: skip
        key = f"repeat:{item.id}:{day}"
        task = await create_task(
            session, by=REPEATER, dedupe_key=key, starts_on=day,
            due_at=end_of(day + timedelta(days=item.days_to_do)), **values,
        )  # fmt: skip
        session.add_all(TaskCheck(task_id=task.id, text=text) for text in item.checks)
        item.next_on = later
        made += 1
    await session.flush()
    return {"made": made}


async def details(session: AsyncSession, item: WorkItem, by: Principal) -> dict[str, Any]:
    """Everything on one task's page."""

    async def rows(model: type, *order: Any) -> list[Any]:
        query = select(model).where(model.task_id == item.id).order_by(*order)
        return list(await session.scalars(query))

    people = await rows(TaskPerson, TaskPerson.user_id)
    linked = visible_tasks(by).order_by(WorkItem.id)
    before = select(TaskWait.waits_for_id).where(TaskWait.task_id == item.id)
    after = select(TaskWait.task_id).where(TaskWait.waits_for_id == item.id)
    time = await rows(TaskTime, TaskTime.on, TaskTime.id)
    return {
        "helpers": [p.user_id for p in people if p.helps],
        "followers": [p.user_id for p in people if not p.helps],
        "checks": await rows(TaskCheck, TaskCheck.id),
        "comments": await rows(TaskComment, TaskComment.id),
        "files": await rows(TaskFile, TaskFile.id),
        "time": time,
        "hours_spent": sum((t.hours for t in time), Decimal(0)),
        "parts": list(await session.scalars(linked.where(WorkItem.parent_id == item.id))),
        "waits_for": list(await session.scalars(linked.where(WorkItem.id.in_(before)))),
        "waited_for_by": list(await session.scalars(linked.where(WorkItem.id.in_(after)))),
        "is_blocked": item.state == WorkState.BLOCKED,
    }
