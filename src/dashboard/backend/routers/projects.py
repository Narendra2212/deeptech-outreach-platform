"""Projects API: the plan of each prototype, its proof, and what it cost."""

from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import undefer

from src.compliance.service import today
from src.config.settings import get_settings
from src.core.audit import json_safe, record
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    Currency,
    In,
    Money,
    Short,
    Text,
    approval_of,
    as_download,
    out,
    patch_of,
    read_upload,
    refusals,
    sent,
)
from src.dashboard.backend.routers.core import approval_out
from src.projects import service
from src.projects.models import Milestone, MilestoneProof, Project, ProjectKind, ProjectState
from src.projects.schedule import TEMPLATES, forecast
from src.projects.service import Projects, problems, progress
from src.spending.models import Budget
from src.spending.service import NOTHING, usage
from src.tasks import planner
from src.tasks.timeline import timeline, work_done

router = APIRouter(prefix="/api/projects", tags=["projects"])

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=5000)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class ProjectIn(In):
    name: Name
    summary: Text | None = None
    kind: ProjectKind = ProjectKind.PROTOTYPE
    team_id: int | None = None
    owner_id: int | None = None
    currency: Currency = "INR"
    starts_on: date | None = None
    target_on: date | None = None
    grant_application_id: int | None = None


ProjectPatch = patch_of(ProjectIn)


class MoveIn(In):
    state: ProjectState
    reason: Reason


class MilestoneIn(In):
    title: Name
    done_when: Reason
    due_on: date
    owner_id: int | None = None
    starts_on: date | None = None
    planned_cost: Money | None = None
    grant_milestone_id: int | None = None
    waits_for: Annotated[list[int], Field(max_length=50)] = []


MilestonePatch = patch_of(MilestoneIn)


class LinkProofIn(In):
    title: Short
    location: Annotated[str, Field(min_length=3, max_length=1000)]


class SubmitIn(In):
    evidence: Reason
    completed_on: date


class ReasonIn(In):
    reason: Reason


class NoteIn(In):
    note: Reason | None = None


def _service(session, caller) -> Projects:
    return Projects(session, caller, get_settings())


def _costs(caller) -> bool:
    """Money is for those who run projects or finance, not for every reader."""
    return caller.can("projects.write") or caller.can("finance.read")


def milestone_out(item: Milestone, grants: dict, used: dict, caller) -> dict[str, Any]:
    grant = grants.get(item.grant_milestone_id)
    use = used.get(item.id, NOTHING)
    cost: dict[str, Any] = {}
    if _costs(caller):
        spent = use["committed"] + use["billed"]
        cost = {k: str(v) for k, v in use.items()} | {
            "over": bool(item.planned_cost is not None and spent > item.planned_cost)
        }
    shown = out(
        item,
        project_name=item.project.name,
        currency=item.project.currency,
        waits_for=[{"id": m.id, "title": m.title, "state": m.state} for m in item.waits_for],
        proofs=[
            json_safe({c: getattr(p, c) for c in
                       ("id", "title", "location", "filename", "size", "added_by", "added_at")})
            for p in item.proofs
        ],
        problems=problems(item, grant),
        days_moved=(item.due_on - item.first_due_on).days,
        cost=cost or None,
        grant_milestone=grant
        and {"id": grant.id, "title": grant.title, "due_on": grant.due_on,
             "application_id": grant.application_id, "completed_on": grant.completed_on},
    )  # fmt: skip
    if not cost:
        shown["planned_cost"] = None
    return shown


async def _milestones(session, caller, items: list[Milestone]) -> list[dict[str, Any]]:
    grants = await service.grants_for(session, items)
    used = await usage(session, "milestone_id") if _costs(caller) else {}
    return [milestone_out(m, grants, used, caller) for m in items]


async def _one(session, caller, item: Milestone) -> dict[str, Any]:
    shown = (await _milestones(session, caller, [item]))[0]
    later = await _service(session, caller).waiting_for(item)
    return shown | {
        "needed_by": [{"id": m.id, "title": m.title, "state": m.state} for m in later],
        "approval": await approval_of(session, "milestone", item.id),
    }


def project_out(item: Project, caller) -> dict[str, Any]:
    summary = progress(item)
    if not _costs(caller):
        summary.pop("planned_cost")
    return out(item, progress=summary)


@router.get("")
async def list_projects(session: Session, caller: Caller):
    rows = await session.scalars(select(Project).order_by(Project.state, Project.name))
    return {"items": [project_out(p, caller) for p in rows.unique()]}


@router.post("", status_code=201)
async def add_project(payload: ProjectIn, session: Session, caller: Caller):
    async with refusals():
        item = await _service(session, caller).add(payload.model_dump())
        await session.commit()
    return project_out(item, caller)


@router.get("/choices")
async def choices(session: Session, caller: Caller):
    """Awarded grants and their milestones, for linking."""
    grants = await service.awarded_grants(session)
    return {
        "grants": [
            {
                "id": g.id,
                "name": f"{g.programme}, {g.funder}",
                "milestones": [
                    {"id": m.id, "title": m.title, "due_on": m.due_on}
                    for m in g.milestones
                    if not m.completed_on
                ],
            }
            for g in grants
        ],
        "plans": [{"key": k, "name": name} for k, (name, _) in TEMPLATES.items()],
    }


@router.get("/milestones")
async def list_milestones(
    session: Session, caller: Caller, within_days: Annotated[int, Query(ge=0, le=3650)] = 60
):
    """Open milestones of all active projects, soonest first."""
    items = await service.open_milestones(session, today() + timedelta(days=within_days))
    return {"items": await _milestones(session, caller, items)}


@router.get("/milestones/{milestone_id}")
async def get_milestone(milestone_id: int, session: Session, caller: Caller):
    async with refusals():
        item = await _service(session, caller).milestone(milestone_id)
        return await _one(session, caller, item)


@router.patch("/milestones/{milestone_id}")
async def change_milestone(
    milestone_id: int, payload: MilestonePatch, session: Session, caller: Caller  # type: ignore
):
    values = sent(payload, "title", "done_when", "due_on", "waits_for")
    waits_for = values.pop("waits_for", None)
    async with refusals():
        desk = _service(session, caller)
        item = await desk.change_milestone(await desk.milestone(milestone_id), values, waits_for)
        await session.commit()
        return await _one(session, caller, item)


@router.post("/milestones/{milestone_id}/start")
async def start(milestone_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = _service(session, caller)
        item = await desk.start(await desk.milestone(milestone_id))
        await session.commit()
        return await _one(session, caller, item)


@router.post("/milestones/{milestone_id}/cancel")
async def cancel(milestone_id: int, payload: ReasonIn, session: Session, caller: Caller):
    async with refusals():
        desk = _service(session, caller)
        item = await desk.cancel(await desk.milestone(milestone_id), payload.reason)
        await session.commit()
        return await _one(session, caller, item)


@router.post("/milestones/{milestone_id}/proofs", status_code=201)
async def add_link(milestone_id: int, payload: LinkProofIn, session: Session, caller: Caller):
    async with refusals():
        desk = _service(session, caller)
        item = await desk.add_proof(await desk.milestone(milestone_id), **payload.model_dump())
        await session.commit()
        return await _one(session, caller, item)


@router.post("/milestones/{milestone_id}/files", status_code=201)
async def add_file(
    milestone_id: int,
    request: Request,
    session: Session,
    caller: Caller,
    title: Annotated[str, Query(min_length=1, max_length=300)],
    filename: Annotated[str, Query(min_length=1, max_length=300)],
):
    """Attach proof. The request body is the file itself."""
    content, name = await read_upload(request, filename)
    async with refusals():
        desk = _service(session, caller)
        item = await desk.add_proof(
            await desk.milestone(milestone_id), title=title, filename=name, content=content
        )
        await session.commit()
        return await _one(session, caller, item)


@router.get("/milestones/{milestone_id}/files/{proof_id}")
async def download_proof(milestone_id: int, proof_id: int, session: Session, caller: Caller):
    async with refusals():
        proof = await session.scalar(
            select(MilestoneProof)
            .where(MilestoneProof.id == proof_id, MilestoneProof.milestone_id == milestone_id)
            .options(undefer(MilestoneProof.content))
        )
        if proof is None or proof.content is None:
            raise LookupError(f"No file {proof_id} on this milestone")
        content, name = proof.content, proof.filename
        opened = {"proof": {"to": proof_id}}
        record(session, caller, "milestone.proof_opened", "milestone", milestone_id, opened)
        await session.commit()
    return as_download(content, name)


@router.delete("/milestones/{milestone_id}/proofs/{proof_id}")
async def remove_proof(milestone_id: int, proof_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = _service(session, caller)
        item = await desk.remove_proof(await desk.milestone(milestone_id), proof_id)
        await session.commit()
        return await _one(session, caller, item)


@router.post("/milestones/{milestone_id}/submit")
async def submit(milestone_id: int, payload: SubmitIn, session: Session, caller: Caller):
    """Hand in the proof for another person to check."""
    async with refusals():
        desk = _service(session, caller)
        request = await desk.submit(await desk.milestone(milestone_id), **payload.model_dump())
        await session.commit()
    return approval_out(request, caller)


@router.post("/milestones/{milestone_id}/take-back")
async def take_back(milestone_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = _service(session, caller)
        item = await desk.take_back(await desk.milestone(milestone_id))
        await session.commit()
        return await _one(session, caller, item)


@router.post("/milestones/{milestone_id}/complete")
async def complete(milestone_id: int, session: Session, caller: Caller):
    """Record an approved milestone as finished."""
    async with refusals():
        desk = _service(session, caller)
        item = await desk.complete(await desk.milestone(milestone_id))
        await session.commit()
        return await _one(session, caller, item)


@router.post("/milestones/{milestone_id}/report-to-grant")
async def report_to_grant(milestone_id: int, session: Session, caller: Caller):
    async with refusals():
        desk = _service(session, caller)
        item = await desk.report_to_grant(await desk.milestone(milestone_id))
        await session.commit()
        return await _one(session, caller, item)


@router.put("/milestones/{milestone_id}/investor-note")
async def investor_note(milestone_id: int, payload: NoteIn, session: Session, caller: Caller):
    """The wording an investor update may use for this milestone, or none."""
    async with refusals():
        desk = _service(session, caller)
        item = await desk.tell_investors(await desk.milestone(milestone_id), payload.note)
        await session.commit()
        return await _one(session, caller, item)


@router.get("/{project_id}")
async def get_project(project_id: int, session: Session, caller: Caller):
    async with refusals():
        item = await _service(session, caller).get(project_id)
    budgets = []
    if caller.can("spending.read"):
        query = select(Budget).where(Budget.project_id == item.id).order_by(Budget.name)
        if not caller.can("finance.read"):
            query = query.where(Budget.confidential.is_(False))
        budgets = [
            {"id": b.id, "name": b.name, "state": b.state} for b in await session.scalars(query)
        ]
    return project_out(item, caller) | {
        "plan": await _milestones(session, caller, item.milestones),
        "budgets": budgets,
        "members": [
            {"id": u.id, "full_name": u.full_name}
            for u in await _service(session, caller).members(item.id)
        ],
        "work": await work_done(session, item.id),
    }


class MoveDateIn(In):
    id: int
    to: date


class ForecastIn(In):
    #: The moves that were shown, so nothing else is changed than was agreed to.
    moves: Annotated[list[MoveDateIn], Field(min_length=1, max_length=300)]


class PlanIn(In):
    template: Annotated[str, Field(max_length=40)]
    starts_on: date


@router.get("/{project_id}/forecast")
async def show_forecast(project_id: int, session: Session, caller: Caller):
    """When the plan can still be ready, from its own dates. Changes nothing."""
    async with refusals():
        item = await _service(session, caller).get(project_id)
    return json_safe(forecast(item.milestones, today()))


@router.post("/{project_id}/forecast")
async def take_forecast(project_id: int, payload: ForecastIn, session: Session, caller: Caller):
    """Take the forecast's dates over into the plan."""
    async with refusals():
        item = await _service(session, caller).take_forecast(
            project_id, {m.id: m.to for m in payload.moves}
        )
        await session.commit()
        return project_out(item, caller)


@router.post("/{project_id}/plan", status_code=201)
async def add_plan(project_id: int, payload: PlanIn, session: Session, caller: Caller):
    """Fill an empty project with a ready-made plan."""
    async with refusals():
        item = await _service(session, caller).add_plan(
            project_id, payload.template, payload.starts_on
        )
        await session.commit()
        return project_out(item, caller)


@router.patch("/{project_id}")
async def change_project(
    project_id: int, payload: ProjectPatch, session: Session, caller: Caller  # type: ignore
):
    async with refusals():
        desk = _service(session, caller)
        item = await desk.change(
            await desk.get(project_id), sent(payload, "name", "currency", "kind")
        )
        await session.commit()
        return project_out(item, caller)


@router.post("/{project_id}/state")
async def move_project(project_id: int, payload: MoveIn, session: Session, caller: Caller):
    async with refusals():
        desk = _service(session, caller)
        item = await desk.move(await desk.get(project_id), payload.state, payload.reason)
        await session.commit()
        return project_out(item, caller)


@router.post("/{project_id}/milestones", status_code=201)
async def add_milestone(project_id: int, payload: MilestoneIn, session: Session, caller: Caller):
    values = payload.model_dump()
    waits_for = values.pop("waits_for")
    async with refusals():
        item = await _service(session, caller).add_milestone(project_id, values, waits_for)
        await session.commit()
        return await _one(session, caller, item)


class MembersIn(In):
    members: Annotated[list[int], Field(max_length=200)]


class WorkDateIn(In):
    id: int
    due_on: date


class WorkPlanIn(In):
    #: The dates that were shown, so nothing else is written than was agreed to.
    dates: Annotated[list[WorkDateIn], Field(min_length=1, max_length=2000)]


@router.put("/{project_id}/members", status_code=204)
async def set_members(project_id: int, payload: MembersIn, session: Session, caller: Caller):
    async with refusals():
        await _service(session, caller).set_members(project_id, payload.members)
        await session.commit()


@router.get("/{project_id}/timeline")
async def show_timeline(project_id: int, session: Session, caller: Caller):
    """Milestones and their tasks on one time line, with what decides the end."""
    async with refusals():
        item = await _service(session, caller).get(project_id)
    return json_safe(await timeline(session, item, caller))


@router.get("/{project_id}/work-plan")
async def show_work_plan(project_id: int, session: Session, caller: Caller):
    """When each open task can be done, from hours, order and days away. Changes nothing."""
    async with refusals():
        await _service(session, caller).get(project_id)
        return json_safe(await planner.propose(session, project_id))


@router.post("/{project_id}/work-plan")
async def take_work_plan(project_id: int, payload: WorkPlanIn, session: Session, caller: Caller):
    """Write the proposed dates to the tasks."""
    async with refusals():
        await _service(session, caller).get(project_id)
        moved = await planner.take_over(
            session, project_id, {d.id: d.due_on for d in payload.dates}, caller
        )
        await session.commit()
        return {"moved": moved}
