"""Rules of the project plan.

A milestone counts as finished only when somebody hands in proof that its
condition is met and an approver agrees. No agent can do either.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.service import end_of, today
from src.config.settings import Settings
from src.core.approvals import ApprovalService
from src.core.audit import apply_changes, record
from src.core.enums import WorkState
from src.core.identity import Principal
from src.core.models import ApprovalRequest, Team, User, WorkItem
from src.core.work import CLOSED, FOLLOWS, create_task, follow, notify, update_task
from src.grants.applications import Applications
from src.grants.models import GrantApplication, GrantMilestone, GrantState
from src.projects.models import (
    MOST_MILESTONES,
    Milestone,
    MilestoneProof,
    MilestoneState,
    Project,
    ProjectMember,
    ProjectState,
)
from src.projects.schedule import TEMPLATES, forecast

COMPLETE = "milestone.complete"
#: Only these can be moved.
MOVABLE = (MilestoneState.PLANNED, MilestoneState.IN_PROGRESS)
OPEN = (MilestoneState.PLANNED, MilestoneState.IN_PROGRESS, MilestoneState.PENDING_APPROVAL)
#: How long a finished milestone is news for an investor update.
RECENT = timedelta(days=120)


class ProjectError(ValueError):
    """The plan refused the change. The message is shown to the user."""


def problems(milestone: Milestone, grant: GrantMilestone | None = None) -> list[str]:
    """What stands in the way of the date, worked out from the plan itself."""
    if milestone.state not in OPEN:
        return []
    found = []
    late = (today() - milestone.due_on).days
    if late > 0:
        found.append(f"{late} day{'s' if late > 1 else ''} late")
    for other in milestone.waits_for:
        if other.state in OPEN and other.due_on > milestone.due_on:
            found.append(f"Waits for “{other.title}”, which is due later ({other.due_on})")
    if grant and not grant.completed_on and grant.due_on < milestone.due_on:
        found.append(f"The grant expects “{grant.title}” by {grant.due_on}")
    if milestone.owner_id is None:
        found.append("Nobody looks after it")
    return found


class Projects:
    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings

    def _log(self, item: Any, action: str, changes: dict | None = None, reason: str | None = None):
        kind = "project" if isinstance(item, Project) else "milestone"
        record(self.session, self.by, f"{kind}.{action}", kind, item.id, changes, reason)

    async def _saved(self, item: Any) -> Any:
        await self.session.flush()
        await self.session.refresh(item)
        return item

    # -- projects ----------------------------------------------------------------

    async def get(self, project_id: int, *, lock: bool = False) -> Project:
        query = select(Project).where(Project.id == project_id)
        if lock:
            # Two links added at once could otherwise make a circle together.
            query = query.with_for_update(of=Project).execution_options(populate_existing=True)
        item = await self.session.scalar(query)
        if item is None:
            raise LookupError(f"No project {project_id}")
        return item

    async def _check_people(self, owner_id: int | None) -> None:
        if owner_id is None:
            return
        user = await self.session.get(User, owner_id)
        if user is None or not user.is_active:
            raise ProjectError("Choose someone with an active account")

    async def _check_project(self, values: dict[str, Any], item: Project | None = None) -> None:
        await self._check_people(values.get("owner_id"))
        if values.get("team_id") and await self.session.get(Team, values["team_id"]) is None:
            raise ProjectError("Choose a team that exists")
        if grant_id := values.get("grant_application_id"):
            grant = await self.session.get(GrantApplication, grant_id)
            if grant is None:
                raise ProjectError(f"No grant application {grant_id}")
        start, end = (
            values.get(k, getattr(item, k, None) if item else None)
            for k in ("starts_on", "target_on")
        )
        if start and end and end < start:
            raise ProjectError("The project cannot end before it starts")

    async def _name_free(self, name: str, item: Project | None = None) -> None:
        taken = await self.session.scalar(select(Project.id).where(Project.name == name))
        if taken and (item is None or taken != item.id):
            raise ProjectError(f"There is already a project called {name}")

    async def add(self, values: dict[str, Any]) -> Project:
        await self._check_project(values)
        await self._name_free(values["name"])
        item = Project(created_by=self.by.name, **values)
        self.session.add(item)
        await self._saved(item)
        self._log(item, "added", {"name": {"to": item.name}})
        return item

    async def change(self, item: Project, values: dict[str, Any]) -> Project:
        await self._check_project(values, item)
        if "name" in values:
            await self._name_free(values["name"], item)
        if (
            "grant_application_id" in values
            and values["grant_application_id"] != item.grant_application_id
            and any(m.grant_milestone_id for m in item.milestones)
        ):
            raise ProjectError("Milestones here answer to that grant. Unlink them first.")
        if values.get("currency", item.currency) != item.currency:
            await self._no_money_yet(item)
        if changes := apply_changes(item, values):
            self._log(item, "changed", changes)
        return await self._saved(item)

    async def _no_money_yet(self, item: Project) -> None:
        from src.spending.models import Budget

        if any(m.planned_cost for m in item.milestones) or await self.session.scalar(
            select(Budget.id).where(Budget.project_id == item.id).limit(1)
        ):
            raise ProjectError("There are amounts in the old currency already")

    async def move(self, item: Project, state: ProjectState, reason: str) -> Project:
        if state == item.state:
            return item
        waiting = [m.title for m in item.milestones if m.state in OPEN]
        if state == ProjectState.FINISHED and waiting:
            raise ProjectError(f"Still open: {', '.join(waiting[:5])}")
        work = await self.open_work(WorkItem.project_id == item.id)
        if state == ProjectState.FINISHED and work:
            raise ProjectError(f"Tasks still open: {', '.join(t.title for t in work[:5])}")
        if state == ProjectState.CANCELLED:
            await self._drop_work(work)
        before, item.state = item.state, state
        self._log(item, "moved", {"state": {"from": before, "to": state}}, reason)
        await self._saved(item)
        for milestone in item.milestones:
            await self.sync(milestone)
        return item

    async def open_work(self, where: Any) -> list[WorkItem]:
        """Tasks still to do. The milestones' own reminders do not count."""
        rows = await self.session.scalars(
            select(WorkItem)
            .where(where, WorkItem.state.not_in(CLOSED), WorkItem.kind.not_in(FOLLOWS))
            .order_by(WorkItem.id)
        )
        return list(rows)

    async def _drop_work(self, items: Iterable[WorkItem]) -> None:
        # Parts first: a task with open parts cannot be closed.
        for task in sorted(items, key=lambda t: t.parent_id is None):
            await update_task(self.session, task, {"state": WorkState.CANCELLED}, by=self.by)

    async def members(self, project_id: int) -> list[User]:
        rows = await self.session.scalars(
            select(User)
            .join(ProjectMember, ProjectMember.user_id == User.id)
            .where(ProjectMember.project_id == project_id)
            .order_by(User.full_name)
        )
        return list(rows)

    async def set_members(self, project_id: int, user_ids: Iterable[int]) -> None:
        """Who sees the project's tasks and can be given some, whatever their role."""
        item = await self.get(project_id)
        held = {u.id for u in await self.members(project_id)}
        wanted = set(user_ids)
        for user_id in wanted - held:
            await self._check_people(user_id)
            self.session.add(ProjectMember(project_id=project_id, user_id=user_id))
            if user_id != self.by.user_id:
                await notify(
                    self.session, user_id, kind="project", message=f"You now work on {item.name}",
                    link=f"#/tasks/project/{project_id}",
                    dedupe_key=f"project:{project_id}:joined",
                )  # fmt: skip
        for user_id in held - wanted:
            gone = await self.session.get(ProjectMember, (project_id, user_id))
            await self.session.delete(gone)
        await self.session.flush()
        if held != wanted:
            changes = {"members": {"from": sorted(held), "to": sorted(wanted)}}
            self._log(item, "members", changes)

    # -- the plan ----------------------------------------------------------------

    async def milestone(self, milestone_id: int) -> Milestone:
        item = await self.session.get(Milestone, milestone_id)
        if item is None:
            raise LookupError(f"No milestone {milestone_id}")
        return item

    def _editable(self, item: Milestone) -> None:
        if item.state == MilestoneState.PENDING_APPROVAL:
            raise ProjectError("Its proof is being checked. Take it back to change it.")
        if item.state not in OPEN:
            raise ProjectError(f"This milestone is {item.state.value}")
        if item.project.state != ProjectState.ACTIVE:
            raise ProjectError(f"The project is {item.project.state.value}")

    async def _check_milestone(
        self, project: Project, values: dict[str, Any], item: Milestone | None = None
    ) -> None:
        await self._check_people(values.get("owner_id"))
        start = values.get("starts_on", item.starts_on if item else None)
        if start and start > values.get("due_on", item.due_on if item else None):
            raise ProjectError("It cannot be due before it starts")
        if grant_id := values.get("grant_milestone_id"):
            grant = await self.session.get(GrantMilestone, grant_id)
            if grant is None or grant.application_id != project.grant_application_id:
                raise ProjectError("That milestone is not part of this project's grant")
            taken = await self.session.scalar(
                select(Milestone).where(Milestone.grant_milestone_id == grant_id)
            )
            if taken and (item is None or taken.id != item.id):
                raise ProjectError(f"“{taken.title}” already answers to it")

    async def add_milestone(
        self, project_id: int, values: dict[str, Any], waits_for: Iterable[int] = ()
    ) -> Milestone:
        project = await self.get(project_id, lock=True)
        if project.state != ProjectState.ACTIVE:
            raise ProjectError(f"The project is {project.state.value}")
        if len(project.milestones) >= MOST_MILESTONES:
            raise ProjectError(f"A project can have {MOST_MILESTONES} milestones. Start another.")
        await self._check_milestone(project, values)
        item = Milestone(project_id=project.id, first_due_on=values["due_on"], **values)
        self.session.add(item)
        await self.session.flush()
        await self.session.refresh(item, ["waits_for", "proofs", "project"])
        await self._link(project, item, waits_for)
        self._log(item, "added", {"title": {"to": item.title}, "due_on": {"to": item.due_on}})
        await self._saved(item)
        await self.sync(item)
        return item

    async def change_milestone(
        self, item: Milestone, values: dict[str, Any], waits_for: Iterable[int] | None = None
    ) -> Milestone:
        self._editable(item)
        project = await self.get(item.project_id, lock=True)
        await self._check_milestone(project, values, item)
        changes = apply_changes(item, values)
        if waits_for is not None:
            before = [m.title for m in item.waits_for]
            await self._link(project, item, waits_for)
            after = [m.title for m in item.waits_for]
            if after != before:
                changes["waits_for"] = {"from": before, "to": after}
        if changes:
            self._log(item, "changed", changes)
        await self._saved(item)
        await self.sync(item)
        if "due_on" in changes:
            await self._tell_waiting(item, f"“{item.title}” is now due {item.due_on}", item.due_on)
        return item

    async def take_forecast(self, project_id: int, expected: dict[int, date]) -> Project:
        """Move the dates to what the forecast says, if it still says what was seen."""
        project = await self.get(project_id, lock=True)
        if project.state != ProjectState.ACTIVE:
            raise ProjectError(f"The project is {project.state.value}")
        moves = {m["id"]: m["to"] for m in forecast(project.milestones, today())["moves"]}
        if moves != expected:
            raise ProjectError("The plan changed meanwhile. Look at the forecast again.")
        for item in list(project.milestones):
            # What is being checked keeps its date until the check is over.
            if item.id in moves and item.state in MOVABLE:
                await self.change_milestone(item, {"due_on": moves[item.id]})
        return project

    async def add_plan(self, project_id: int, key: str, start: date) -> Project:
        """Put a ready-made plan into an empty project, for somebody to adjust."""
        if key not in TEMPLATES:
            raise LookupError(f"No plan {key}")
        project = await self.get(project_id, lock=True)
        if any(m.state != MilestoneState.CANCELLED for m in project.milestones):
            raise ProjectError("This project already has milestones")
        made: list[Milestone] = []
        for step in TEMPLATES[key][1]:
            values = {
                "title": step.title, "done_when": step.done_when,
                "due_on": start + timedelta(days=step.day), "owner_id": project.owner_id,
            }  # fmt: skip
            waits = [made[n].id for n in step.after]
            made.append(await self.add_milestone(project_id, values, waits))
            for title in step.tasks:
                await create_task(
                    self.session, by=self.by, title=title, project_id=project.id,
                    milestone_id=made[-1].id, team_id=project.team_id,
                    due_at=end_of(made[-1].due_on),
                )  # fmt: skip
        await self.session.refresh(project, ["milestones"])
        return project

    async def _link(self, project: Project, item: Milestone, waits_for: Iterable[int]) -> None:
        plan = {
            m.id: m
            for m in await self.session.scalars(
                select(Milestone).where(Milestone.project_id == project.id)
            )
        }
        wanted = sorted(set(waits_for))
        if any(i not in plan for i in wanted):
            raise ProjectError("A milestone can only wait for others in the same project")
        # From each, follow what it waits for. Meeting this one means a circle.
        seen, queue = set(), list(wanted)
        while queue:
            current = queue.pop()
            if current == item.id:
                raise ProjectError("That would make milestones wait for each other in a circle")
            if current not in seen:
                seen.add(current)
                queue += [m.id for m in plan[current].waits_for]
        for i in wanted:
            if plan[i].state == MilestoneState.CANCELLED and plan[i] not in item.waits_for:
                raise ProjectError(f"“{plan[i].title}” is cancelled")
        item.waits_for[:] = [plan[i] for i in wanted]

    async def waiting_for(self, item: Milestone) -> list[Milestone]:
        rows = await self.session.scalars(
            select(Milestone).where(Milestone.waits_for.any(Milestone.id == item.id))
        )
        return list(rows.unique())

    async def _tell_waiting(self, item: Milestone, message: str, about: Any) -> None:
        for other in await self.waiting_for(item):
            if other.state in OPEN and other.owner_id and other.owner_id != self.by.user_id:
                await notify(
                    self.session,
                    other.owner_id,
                    kind="milestone",
                    message=f"{message}. “{other.title}” waits for it.",
                    link=f"#/projects/milestones/{other.id}",
                    dedupe_key=f"milestone:{other.id}:after:{item.id}:{about}"[:200],
                )

    async def start(self, item: Milestone) -> Milestone:
        self._editable(item)
        if item.state == MilestoneState.PLANNED:
            item.state = MilestoneState.IN_PROGRESS
            self._log(item, "started")
        await self._saved(item)
        await self.sync(item)
        return item

    async def cancel(self, item: Milestone, reason: str) -> Milestone:
        if item.state not in OPEN:
            raise ProjectError(f"This milestone is {item.state.value}")
        waiting = [m.title for m in await self.waiting_for(item) if m.state in OPEN]
        if waiting:
            raise ProjectError(f"Others wait for it: {', '.join(waiting)}. Change those first.")
        await self._withdraw(item)
        await self._drop_work(await self.open_work(WorkItem.milestone_id == item.id))
        item.state, item.closed_reason = MilestoneState.CANCELLED, reason
        self._log(item, "cancelled", None, reason)
        await self._saved(item)
        await self.sync(item)
        return item

    # -- proof -------------------------------------------------------------------

    async def add_proof(
        self,
        item: Milestone,
        *,
        title: str,
        location: str | None = None,
        filename: str | None = None,
        content: bytes | None = None,
    ) -> Milestone:
        self._editable(item)
        if content is not None and not content:
            raise ProjectError("The file is empty")
        digest = hashlib.sha256(content).hexdigest() if content else None
        if digest and any(p.sha256 == digest for p in item.proofs):
            raise ProjectError("This file is already attached")
        self.session.add(
            MilestoneProof(
                milestone_id=item.id,
                title=title,
                location=location,
                filename=filename,
                content=content,
                size=len(content) if content else None,
                sha256=digest,
                added_by=self.by.name,
            )
        )
        self._log(item, "proof_added", {"proof": {"to": title}, "sha256": {"to": digest}})
        return await self._saved(item)

    async def remove_proof(self, item: Milestone, proof_id: int) -> Milestone:
        self._editable(item)
        proof = next((p for p in item.proofs if p.id == proof_id), None)
        if proof is None:
            raise LookupError(f"No proof {proof_id} on this milestone")
        self._log(item, "proof_removed", {"proof": {"from": proof.title}})
        await self.session.delete(proof)
        return await self._saved(item)

    def _content(self, item: Milestone) -> dict[str, Any]:
        return {
            "title": item.title,
            "done_when": item.done_when,
            "evidence": item.evidence,
            "completed_on": item.completed_on,
            "proofs": [[p.id, p.title, p.sha256 or p.location] for p in item.proofs],
        }

    async def submit(self, item: Milestone, evidence: str, completed_on: date) -> ApprovalRequest:
        """Hand in the proof. Another person decides whether it is enough."""
        self._editable(item)
        unfinished = [m.title for m in item.waits_for if m.state != MilestoneState.COMPLETED]
        if unfinished:
            raise ProjectError(f"It waits for: {', '.join(unfinished)}")
        if work := await self.open_work(WorkItem.milestone_id == item.id):
            raise ProjectError(f"Tasks still open: {', '.join(t.title for t in work[:5])}")
        if not item.proofs:
            raise ProjectError("Attach the proof first: a file, or where the record is kept")
        if completed_on > today():
            raise ProjectError("That date is in the future")
        item.evidence, item.completed_on = evidence, completed_on
        item.state = MilestoneState.PENDING_APPROVAL
        await self.session.flush()
        request = await ApprovalService(self.session).request(
            action=COMPLETE,
            permission="projects.approve",
            subject_type="milestone",
            subject_id=item.id,
            content=self._content(item),
            summary=f"Milestone finished: {item.title} ({item.project.name})",
            by=self.by,
        )
        self._log(item, "submitted", None, evidence)
        await self._saved(item)
        await self.sync(item)
        return request

    async def _withdraw(self, item: Milestone) -> None:
        await ApprovalService(self.session).withdraw(
            action=COMPLETE, subject_type="milestone", subject_id=item.id
        )

    async def take_back(self, item: Milestone) -> Milestone:
        if item.state != MilestoneState.PENDING_APPROVAL:
            raise ProjectError("Its proof is not being checked")
        await self._withdraw(item)
        item.state, item.completed_on = MilestoneState.IN_PROGRESS, None
        self._log(item, "taken_back")
        await self._saved(item)
        await self.sync(item)
        return item

    async def complete(self, item: Milestone) -> Milestone:
        """Record it as finished, once an approver has agreed to exactly this proof."""
        if item.state != MilestoneState.PENDING_APPROVAL:
            raise ProjectError("Hand in the proof first")
        request = await ApprovalService(self.session).consume(
            action=COMPLETE,
            subject_type="milestone",
            subject_id=item.id,
            content=self._content(item),
        )
        item.state = MilestoneState.COMPLETED
        item.completed_by = ", ".join(d.decided_by for d in request.decisions if d.approved)[:320]
        self._log(item, "completed", {"approved_by": {"to": item.completed_by}}, item.evidence)
        await self._saved(item)
        await self.sync(item)
        await self._tell_waiting(item, f"“{item.title}” is finished", "finished")
        return item

    # -- grants and investors ------------------------------------------------------

    async def report_to_grant(self, item: Milestone) -> Milestone:
        """Copy the accepted proof to the grant's own milestone.

        This records it here. Reporting to the funder is done by a person.
        """
        self.by.require("fundraising.write")
        if item.state != MilestoneState.COMPLETED or not item.grant_milestone_id:
            raise ProjectError("Only a finished milestone that answers to a grant can be reported")
        grant = await self.session.get(GrantMilestone, item.grant_milestone_id)
        service = Applications(self.session, self.by, self.settings)
        proof = "; ".join(p.title for p in item.proofs)
        await service.complete_milestone(
            await service.get(grant.application_id),
            grant.id,
            f"{item.evidence}\nProof on milestone {item.id}: {proof}",
            item.completed_on,
        )
        self._log(item, "reported_to_grant", {"grant_milestone": {"to": grant.id}})
        return await self._saved(item)

    async def tell_investors(self, item: Milestone, note: str | None) -> Milestone:
        """Agree to the wording an update may use, or take that back."""
        self.by.require("projects.approve")
        if not self.by.verified:
            raise ProjectError("This needs a personal account; sign in as yourself")
        if item.state != MilestoneState.COMPLETED:
            raise ProjectError("Only finished work may be reported to investors")
        changes = apply_changes(item, {"investor_note": note})
        item.investor_cleared_by = self.by.name if note else None
        if changes:
            self._log(item, "investor_note", changes)
        return await self._saved(item)

    # -- reminders -----------------------------------------------------------------

    async def sync(self, item: Milestone) -> None:
        """Make the owner's task agree with the plan."""
        ended = None
        if item.state == MilestoneState.COMPLETED:
            ended = WorkState.COMPLETED
        elif item.state == MilestoneState.CANCELLED or item.project.state != ProjectState.ACTIVE:
            ended = WorkState.CANCELLED
        states = {
            MilestoneState.IN_PROGRESS: WorkState.IN_PROGRESS,
            MilestoneState.PENDING_APPROVAL: WorkState.REVIEW,
        }
        await follow(
            self.session,
            f"milestone:{item.id}",
            by=self.by,
            ended=ended,
            evidence=item.evidence,
            state=states.get(item.state, WorkState.READY),
            kind="milestone",
            subject=("milestone", item.id),
            description="Closes by itself when the milestone is finished in the project plan.",
            title=f"{item.project.name}: {item.title}"[:500],
            assignee_id=item.owner_id,
            due_at=end_of(item.due_on),
            acceptance_criteria=item.done_when,
        )


# -- for other parts of the platform -----------------------------------------------


async def grants_for(session: AsyncSession, items: Iterable[Milestone]) -> dict[int, Any]:
    ids = [m.grant_milestone_id for m in items if m.grant_milestone_id]
    rows = await session.scalars(select(GrantMilestone).where(GrantMilestone.id.in_(ids)))
    return {g.id: g for g in rows}


async def for_investors(session: AsyncSession) -> list[Milestone]:
    """Finished milestones whose wording was cleared, newest first."""
    rows = await session.scalars(
        select(Milestone)
        .where(
            Milestone.state == MilestoneState.COMPLETED,
            Milestone.investor_note.is_not(None),
            Milestone.completed_on >= today() - RECENT,
        )
        .order_by(Milestone.completed_on.desc(), Milestone.id)
    )
    return list(rows.unique())


async def open_milestones(session: AsyncSession, until: date | None = None) -> list[Milestone]:
    query = (
        select(Milestone)
        .join(Milestone.project)
        .where(Milestone.state.in_(OPEN), Project.state == ProjectState.ACTIVE)
        .order_by(Milestone.due_on, Milestone.id)
    )
    if until:
        query = query.where(Milestone.due_on <= until)
    return list((await session.scalars(query)).unique())


async def awarded_grants(session: AsyncSession) -> list[GrantApplication]:
    """Grants with an award: the ones a project can answer to and be paid from."""
    rows = await session.scalars(
        select(GrantApplication)
        .where(GrantApplication.state == GrantState.AWARDED)
        .order_by(GrantApplication.programme)
    )
    return list(rows)


def progress(project: Project) -> dict[str, Any]:
    plan = [m for m in project.milestones if m.state != MilestoneState.CANCELLED]
    done = [m for m in plan if m.state == MilestoneState.COMPLETED]
    waiting = [m for m in plan if m.state in OPEN]
    return {
        "milestones": len(plan),
        "completed": len(done),
        "late": sum(m.due_on < today() for m in waiting),
        "next_due_on": min((m.due_on for m in waiting), default=None),
        "last_due_on": max((m.due_on for m in plan), default=None),
        "planned_cost": str(sum((m.planned_cost or Decimal(0) for m in plan), Decimal(0))),
    }
