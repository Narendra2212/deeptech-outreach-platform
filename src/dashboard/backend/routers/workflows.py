"""Workflow rules: when this happens, hand out that work."""

from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import Field, StringConstraints
from sqlalchemy import func, select

from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import (
    In,
    Limit,
    Offset,
    out,
    page,
    patch_of,
    refusals,
    sent,
)
from src.workflows.catalogue import MODULES, RECIPES, TRIGGERS
from src.workflows.models import WorkflowRule, WorkflowRun
from src.workflows.service import Workflows, catalogue, preview

router = APIRouter(prefix="/api/workflows", tags=["workflows"])

Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]


class ConditionIn(In):
    field: Annotated[str, Field(max_length=40)]
    op: Annotated[str, Field(max_length=20)]
    value: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class StepIn(In):
    title: Line
    after_days: Annotated[int, Field(ge=0, le=365)] = 0
    #: Finishing the task then needs evidence of this.
    done_when: Annotated[str, Field(max_length=500)] | None = None


class RuleIn(In):
    name: Line
    trigger: Annotated[str, Field(max_length=80)]
    days: Annotated[int, Field(ge=-180, le=180)] = 0
    conditions: Annotated[list[ConditionIn], Field(max_length=5)] = []
    steps: Annotated[list[StepIn], Field(max_length=20)] = []
    to_owner: bool = True
    person_id: int | None = None
    team_id: int | None = None
    tell: bool = False


RulePatch = patch_of(RuleIn)


class UseIn(In):
    #: Gets the tasks when nobody looks after the record.
    person_id: int | None = None


class SwitchIn(In):
    is_enabled: bool


def rule_out(item: WorkflowRule, count: int = 0) -> dict[str, Any]:
    trigger = TRIGGERS.get(item.trigger)
    return out(item, answered=count, module=trigger.module if trigger else None,
               when=trigger.label if trigger else "Something that no longer exists")  # fmt: skip


@router.get("")
async def list_rules(session: Session, caller: Caller):
    """The rules in use, and the ready recipes for each module."""
    counts = dict(
        (
            await session.execute(
                select(WorkflowRun.rule_id, func.count()).group_by(WorkflowRun.rule_id)
            )
        ).all()
    )
    rules = list(await session.scalars(select(WorkflowRule).order_by(WorkflowRule.name)))
    used = {r.recipe: r.is_enabled for r in rules if r.recipe}
    return {
        "items": [rule_out(r, counts.get(r.id, 0)) for r in rules],
        "modules": MODULES,
        "recipes": [
            {"key": r.key, "trigger": r.trigger, "name": r.name, "why": r.why, "days": r.days,
             "steps": r.steps, "conditions": r.conditions,
             "module": TRIGGERS[r.trigger].module, "when": TRIGGERS[r.trigger].label,
             "in_use": used.get(r.key, False)}
            for r in RECIPES.values()
        ],
        **catalogue(),
    }  # fmt: skip


@router.get("/runs")
async def list_runs(
    session: Session,
    caller: Caller,
    rule_id: int | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    """What the rules did, newest first."""
    query = select(WorkflowRun)
    if rule_id:
        query = query.where(WorkflowRun.rule_id == rule_id)
    total, rows = await page(session, query, [WorkflowRun.id.desc()], limit, offset)
    names = dict((await session.execute(select(WorkflowRule.id, WorkflowRule.name))).all())
    return {"total": total, "items": [out(r, rule=names[r.rule_id]) for r in rows]}


@router.post("/preview")
async def preview_rule(payload: RuleIn, session: Session, caller: Caller):
    """What it would have answered in the last 30 days. Creates nothing."""
    async with refusals():
        return {"items": await preview(session, payload.model_dump())}


@router.post("", status_code=201)
async def add_rule(payload: RuleIn, session: Session, caller: Caller):
    async with refusals():
        item = await Workflows(session, caller).add(payload.model_dump())
        await session.commit()
    return rule_out(item)


@router.post("/recipes/{key}")
async def use_recipe(key: str, payload: UseIn, session: Session, caller: Caller):
    """Switch a ready recipe on."""
    async with refusals():
        item = await Workflows(session, caller).use(key, payload.person_id)
        await session.commit()
    return rule_out(item)


@router.patch("/{rule_id}")
async def change_rule(rule_id: int, payload: RulePatch, session: Session, caller: Caller):
    async with refusals():
        service = Workflows(session, caller)
        values = sent(
            payload, *(n for n in RulePatch.model_fields if n not in ("person_id", "team_id"))
        )
        item = await service.change(await service.rule(rule_id), values)
        await session.commit()
    return rule_out(item)


@router.post("/{rule_id}/switch")
async def switch_rule(rule_id: int, payload: SwitchIn, session: Session, caller: Caller):
    async with refusals():
        service = Workflows(session, caller)
        item = await service.switch(await service.rule(rule_id), payload.is_enabled)
        await session.commit()
    return rule_out(item)


@router.delete("/{rule_id}", status_code=204)
async def remove_rule(rule_id: int, session: Session, caller: Caller):
    async with refusals():
        service = Workflows(session, caller)
        await service.remove(await service.rule(rule_id))
        await session.commit()
