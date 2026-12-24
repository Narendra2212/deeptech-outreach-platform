"""Saving rules, and carrying them out."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.service import end_of, today
from src.core.audit import apply_changes, json_safe, record
from src.core.identity import Principal
from src.core.models import AuditEvent, Team, User
from src.core.work import create_task, notify_permission
from src.database.types import utcnow
from src.workflows.catalogue import RECIPES, TRIGGERS, Fact, Trigger
from src.workflows.models import WorkflowRule, WorkflowRun

logger = structlog.get_logger(__name__)

#: Who the work is said to come from. It may hold no permission at all.
RULES = Principal("workflow rules")
#: Looked at again, for work that was still being saved the last time.
OVERLAP = timedelta(minutes=10)
MOST_STEPS = 12
#: Answered in one go. The rest waits for the next.
MOST_AT_ONCE = 200

OPS = {
    "number": {"at_least": "is at least", "at_most": "is at most"},
    "text": {"is": "is", "is_not": "is not", "contains": "contains"},
    "choice": {"is": "is", "is_not": "is not"},
}


class WorkflowError(ValueError):
    """A rule that cannot be kept as asked."""


def _plain(value: Any) -> str:
    return str(getattr(value, "value", value) if value is not None else "").strip().casefold()


def holds(fact: Fact, op: str, wanted: str, found: Any) -> bool:
    """One condition. Something unknown never counts as reached or as equal."""
    if fact.kind == "number":
        if found is None:
            return False
        return found >= Decimal(wanted) if op == "at_least" else found <= Decimal(wanted)
    have, want = _plain(found), _plain(wanted)
    if op == "contains":
        return want in have
    return (have == want) == (op == "is")


def matches(trigger: Trigger, conditions: list[dict], item: Any, changes: dict) -> bool:
    if trigger.hidden(item):
        return False
    return all(
        holds(fact, c["op"], c["value"], fact.read(item, changes))
        for c in conditions
        for fact in (trigger.facts[c["field"]],)
    )


def check(values: dict[str, Any]) -> None:
    """Refuse a rule that could not work, or that says more than it can do."""
    trigger = TRIGGERS.get(values["trigger"])
    if trigger is None:
        raise WorkflowError(f"Nothing here is called {values['trigger']}")
    if values["days"] and not trigger.day:
        raise WorkflowError("Days before or after are only for a date that comes up")
    for c in values["conditions"]:
        fact = trigger.facts.get(c["field"])
        if fact is None or c["op"] not in OPS[fact.kind]:
            raise WorkflowError(f"“{trigger.label}” cannot be compared by {c['field']}")
        if fact.kind == "number":
            try:
                if not Decimal(c["value"]).is_finite():
                    raise InvalidOperation
            except InvalidOperation:
                raise WorkflowError(f"{fact.label} is compared with a number") from None
        if fact.choices and c["value"] not in fact.choices:
            raise WorkflowError(f"{fact.label} is one of {', '.join(fact.choices)}")
    if not values["steps"] and not values["tell"]:
        raise WorkflowError("Say which tasks to create, or that people are told")
    if len(values["steps"]) > MOST_STEPS:
        raise WorkflowError(f"A rule can create {MOST_STEPS} tasks at most")


class Workflows:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    def _in_charge(self) -> None:
        self.by.require("settings.write")
        if not self.by.verified:
            raise WorkflowError("Sign in with your own account to change a rule")

    async def rule(self, rule_id: int) -> WorkflowRule:
        item = await self.session.get(WorkflowRule, rule_id, with_for_update=True)
        if item is None:
            raise LookupError(f"No rule {rule_id}")
        return item

    async def _check(self, values: dict[str, Any], item: WorkflowRule | None = None) -> None:
        check(values)
        taken = await self.session.scalar(
            select(WorkflowRule.id).where(WorkflowRule.name == values["name"])
        )
        if taken and (item is None or taken != item.id):
            raise WorkflowError("There is already a rule with this name")
        needs = TRIGGERS[values["trigger"]].needs
        if values.get("team_id") and await self.session.get(Team, values["team_id"]) is None:
            raise WorkflowError("Choose a team that exists")
        if values["person_id"] and not await allowed(self.session, values["person_id"], needs):
            raise WorkflowError(f"That person may not see such records ({needs})")

    async def add(self, values: dict[str, Any], recipe: str | None = None) -> WorkflowRule:
        self._in_charge()
        await self._check(values)
        item = WorkflowRule(**values, recipe=recipe, updated_by=self.by.name)
        self.session.add(item)
        await self.session.flush()
        await self.session.refresh(item)
        record(self.session, self.by, "workflow.added", "workflow_rule", item.id,
               {"name": {"to": item.name}, "recipe": {"to": recipe}})  # fmt: skip
        return item

    async def use(self, key: str, person_id: int | None) -> WorkflowRule:
        """Switch a ready recipe on."""
        recipe = RECIPES.get(key)
        if recipe is None:
            raise LookupError(f"No recipe {key}")
        held = await self.session.scalar(select(WorkflowRule).where(WorkflowRule.recipe == key))
        if held:
            return await self.switch(held, True)
        return await self.add(
            {"name": recipe.name, "trigger": recipe.trigger, "days": recipe.days,
             "conditions": list(recipe.conditions), "steps": list(recipe.steps),
             "to_owner": True, "person_id": person_id, "tell": recipe.tell}, key,
        )  # fmt: skip

    async def change(self, item: WorkflowRule, values: dict[str, Any]) -> WorkflowRule:
        self._in_charge()
        names = ("name", "trigger", "days", "conditions", "steps", "person_id", "team_id", "tell")
        await self._check({n: getattr(item, n) for n in names} | values, item)
        changes = apply_changes(item, values)
        if changes:
            item.updated_by = self.by.name
            if {"trigger", "days", "conditions"} & set(changes):
                # What happened before was not what this rule asked about.
                item.enabled_at = item.checked_until = utcnow()
            record(self.session, self.by, "workflow.changed", "workflow_rule", item.id, changes)
        await self.session.flush()
        await self.session.refresh(item)
        return item

    async def switch(self, item: WorkflowRule, on: bool) -> WorkflowRule:
        self._in_charge()
        changes = apply_changes(item, {"is_enabled": on})
        if changes:
            item.updated_by = self.by.name
            if on:
                item.enabled_at = item.checked_until = utcnow()
            record(self.session, self.by, "workflow.switched", "workflow_rule", item.id, changes)
        await self.session.flush()
        await self.session.refresh(item)
        return item

    async def remove(self, item: WorkflowRule) -> None:
        self._in_charge()
        record(self.session, self.by, "workflow.removed", "workflow_rule", item.id,
               {"name": {"from": item.name}})  # fmt: skip
        await self.session.delete(item)
        await self.session.flush()


async def allowed(session: AsyncSession, user_id: int, needs: str) -> bool:
    user = await session.get(User, user_id)
    return bool(user and user.is_active and needs in user.permissions)


# -- carrying them out -----------------------------------------------------------


async def _receiver(
    session: AsyncSession, rule: WorkflowRule, trigger: Trigger, item: Any
) -> int | None:
    """Who gets the tasks. Never somebody who may not see the record."""
    found = []
    if rule.to_owner:
        owner = trigger.owner(item)
        if isinstance(owner, str):
            owner = await session.scalar(select(User.id).where(User.email == owner))
        found.append(owner)
    for user_id in (*found, rule.person_id):
        if user_id and await allowed(session, user_id, trigger.needs):
            return user_id
    return None


async def _answer(
    session: AsyncSession, rule: WorkflowRule, trigger: Trigger, item: Any, key: str
) -> int:
    """Do what the rule says about one record. Returns the number of tasks."""
    title = trigger.title(item)
    parts = {c.key: getattr(item, c.key) for c in item.__table__.columns if c.key.endswith("id")}
    link = trigger.link.format(**parts)
    person = await _receiver(session, rule, trigger, item)
    kinds = {t.model: t.event[1] for t in TRIGGERS.values() if t.event}
    made = 0
    takes = person or rule.team_id
    if takes:
        for n, step in enumerate(rule.steps, start=1):
            await create_task(
                session,
                by=RULES,
                title=f"{step['title']}: {title}"[:500],
                description=f"From the rule “{rule.name}”. See {link}",
                kind="workflow",
                assignee_id=person,
                team_id=None if person else rule.team_id,
                due_at=end_of(today() + timedelta(days=step["after_days"])),
                acceptance_criteria=step["done_when"],
                subject_type=kinds.get(trigger.model),
                subject_id=str(item.id),
                dedupe_key=f"rule:{rule.id}:{key}:{n}"[:200],
            )
            made += 1
    told = 0
    if rule.tell or (rule.steps and not takes):
        # With nobody to give the work to, those who may do it hear about it.
        says = "" if takes or not rule.steps else ". Nobody looks after it, so no task was made"
        told = await notify_permission(
            session, trigger.needs, kind="workflow", message=f"{rule.name}: {title}{says}"[:1000],
            link=link, dedupe_key=f"rule:{rule.id}:{key}"[:200],
        )  # fmt: skip
    session.add(
        WorkflowRun(
            rule_id=rule.id, key=key, record=title[:500], link=link,
            result=f"{made} tasks, {told} people told",
        )
    )  # fmt: skip
    await session.flush()
    return made


async def _happened(
    session: AsyncSession, rule: WorkflowRule, trigger: Trigger, now: datetime
) -> list[tuple[Any, str]]:
    action, kind = trigger.event
    since = max(rule.enabled_at, rule.checked_until - OVERLAP)
    events = await session.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.action == action,
            AuditEvent.entity_type == kind,
            AuditEvent.occurred_at >= since,
            AuditEvent.occurred_at <= now,
        )
        .order_by(AuditEvent.id)
    )
    found = []
    for event in events:
        item = await session.get(trigger.model, int(event.entity_id))
        if item is not None and matches(trigger, rule.conditions, item, event.changes or {}):
            found.append((item, f"event:{event.id}"))
    return found


async def _comes_up(
    session: AsyncSession, rule: WorkflowRule, trigger: Trigger, on: date
) -> list[tuple[Any, str]]:
    column = getattr(trigger.model, trigger.day)
    latest = on - timedelta(days=rule.days)
    # Before a date: everything still ahead. After it: only what passed since the rule began.
    earliest = on if rule.days <= 0 else rule.enabled_at.date() - timedelta(days=rule.days)
    rows = await session.scalars(
        select(trigger.model)
        .where(column.between(earliest, latest), *trigger.where())
        .order_by(column, trigger.model.id)
    )
    return [
        (item, f"date:{item.id}:{getattr(item, trigger.day)}")
        for item in rows.unique()
        if matches(trigger, rule.conditions, item, {})
    ]


async def preview(session: AsyncSession, values: dict[str, Any]) -> list[dict[str, str]]:
    """What a rule would have answered in the last 30 days, or would answer today."""
    check(values)
    trigger = TRIGGERS[values["trigger"]]
    before = utcnow() - timedelta(days=30)
    rule = WorkflowRule(**values, enabled_at=before, checked_until=before)
    if trigger.event:
        found = await _happened(session, rule, trigger, utcnow())
    else:
        found = await _comes_up(session, rule, trigger, today())
    return [{"record": trigger.title(item)} for item, _ in found[-50:]]


async def _run_rule(session: AsyncSession, rule: WorkflowRule, now: datetime) -> tuple[int, int]:
    trigger = TRIGGERS[rule.trigger]
    if trigger.event:
        found = await _happened(session, rule, trigger, now)
    else:
        found = await _comes_up(session, rule, trigger, today())
    done = set(
        await session.scalars(
            select(WorkflowRun.key).where(
                WorkflowRun.rule_id == rule.id, WorkflowRun.key.in_([k for _, k in found])
            )
        )
    )
    fresh = [f for f in found if f[1] not in done]
    tasks = 0
    for item, key in fresh[:MOST_AT_ONCE]:
        tasks += await _answer(session, rule, trigger, item, key)
    if len(fresh) <= MOST_AT_ONCE:
        rule.checked_until = now
    await session.flush()
    return min(len(fresh), MOST_AT_ONCE), tasks


async def run_rules(session: AsyncSession) -> dict[str, Any]:
    """The scheduled step. Everything is answered once, however often this runs."""
    counts: dict[str, Any] = {"rules": 0, "answered": 0, "tasks": 0}
    now = utcnow()
    rules = await session.scalars(
        select(WorkflowRule)
        .where(WorkflowRule.is_enabled.is_(True), WorkflowRule.trigger.in_(TRIGGERS))
        .order_by(WorkflowRule.id)
        .with_for_update(skip_locked=True)
    )
    for rule_id, name, rule in [(r.id, r.name, r) for r in rules]:
        try:
            async with session.begin_nested():
                answered, tasks = await _run_rule(session, rule, now)
        except Exception:
            # One rule that fails must not hold up the others. It is tried again next time.
            logger.exception("A workflow rule failed", rule_id=rule_id)
            counts.setdefault("failed", []).append(name)
            continue
        counts["rules"] += 1
        counts["answered"] += answered
        counts["tasks"] += tasks
    return counts


def catalogue() -> dict[str, Any]:
    """Everything a rule can be made of, for the form."""
    return json_safe(
        {
            "triggers": [
                {
                    "key": t.key, "module": t.module, "label": t.label, "is_date": bool(t.day),
                    "facts": [
                        {"key": k, "label": f.label, "kind": f.kind, "choices": f.choices,
                         "ops": OPS[f.kind]}
                        for k, f in t.facts.items()
                    ],
                }
                for t in TRIGGERS.values()
            ],
        }
    )  # fmt: skip
