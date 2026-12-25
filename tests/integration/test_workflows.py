"""Rules: answered once, given only to those who may know, and only with tasks."""

from datetime import timedelta

import pytest

from src.compliance.service import today
from src.core.models import WorkItem
from src.workflows import service
from src.workflows.catalogue import MODULES, RECIPES, TRIGGERS
from src.workflows.service import RULES, check, run_rules
from tests.integration.conftest import requires_db
from tests.integration.helpers import ok, refused
from tests.integration.test_compliance import user_id
from tests.integration.test_grants import awarded
from tests.integration.test_sales import make_opportunity
from tests.integration.test_spending import bill, budget

pytestmark = [pytest.mark.integration, requires_db]

W = "/api/workflows"
RULE = {"name": "Look at large bills", "trigger": "bill.added",
        "conditions": [{"field": "amount", "op": "at_least", "value": "50000"}],
        "steps": [{"title": "Compare with the order", "after_days": 2}]}  # fmt: skip


async def run(maker):
    async with maker() as s:
        counts = await run_rules(s)
        await s.commit()
        return counts


async def work(client):
    items = (await ok(client.get("/api/tasks")))["items"]
    return [t for t in items if t["kind"] == "workflow"]


async def use(founder, key, **values):
    return await ok(founder.post(f"{W}/recipes/{key}", json=values))


def test_every_recipe_is_a_rule_that_works_and_every_module_has_one():
    for r in RECIPES.values():
        check({"trigger": r.trigger, "days": r.days, "conditions": list(r.conditions),
               "steps": list(r.steps), "tell": r.tell})  # fmt: skip
    assert {TRIGGERS[r.trigger].module for r in RECIPES.values()} == set(MODULES)
    for t in TRIGGERS.values():
        assert bool(t.event) != bool(t.day)
        # A task made by a rule must not start a rule.
        if t.event and t.event[0].startswith("task."):
            assert t.hidden(WorkItem(kind="workflow", is_private=False))
    # A rule acts with no permission at all.
    assert not RULES.permissions


async def test_a_rule_answers_each_bill_once(company, maker):
    finance, founder = await company("finance"), await company("founder")
    await bill(finance, number="OLD")
    made = await ok(founder.post(W, json=RULE))
    await refused(founder.post(W, json=RULE), "already a rule")
    assert (await finance.post(W, json=RULE)).status_code == 403
    await bill(finance, number="B-1")
    await bill(finance, number="B-2", amount="100.00", tax=None)
    assert (await run(maker))["tasks"] == 1
    assert (await run(maker))["answered"] == 0
    (task,) = await work(finance)
    assert "B-1" in task["title"] and task["due_at"].startswith(str(today() + timedelta(2)))
    (done,) = (await ok(founder.get(f"{W}/runs")))["items"]
    assert done["result"] == "1 tasks, 0 people told" and done["link"].startswith("#/spending")

    # Switched off, it says nothing, also later about what happened meanwhile.
    await ok(founder.post(f"{W}/{made['id']}/switch", json={"is_enabled": False}))
    await bill(finance, number="B-3")
    await run(maker)
    await ok(founder.post(f"{W}/{made['id']}/switch", json={"is_enabled": True}))
    await run(maker)
    assert len(await work(finance)) == 1
    seen = await ok(founder.post(f"{W}/preview", json=RULE | {"name": "Try it"}))
    assert len(seen["items"]) == 3
    assert (await founder.delete(f"{W}/{made['id']}")).status_code == 204


async def test_a_checklist_follows_a_lost_deal_and_an_awarded_grant(company, maker):
    founder, sales = await company("founder"), await company("sales")
    for key in ("deal-won", "deal-lost", "grant-awarded"):
        await use(founder, key, person_id=await user_id(founder))
    _, deal = await make_opportunity(sales)
    lost = {"stage": "lost", "reason": "Price"}
    await ok(sales.post(f"/api/sales/opportunities/{deal['id']}/stage", json=lost))
    await awarded(company)
    counts = await run(maker)
    assert counts["answered"] == 2
    assert counts["tasks"] == len(RECIPES["grant-awarded"].steps) + 1
    # Told too: everyone who works on grants.
    team = await company("fundraising")
    notes = (await ok(team.get("/api/notifications")))["items"]
    assert any("Set up an awarded grant" in n["message"] for n in notes)


async def test_confidential_records_start_nothing(company, maker):
    finance, founder = await company("finance"), await company("founder")
    await use(founder, "large-bill")
    secret = await budget(finance, founder, confidential=True)
    line = secret["lines"][0]["id"]
    await bill(finance, amount="200000.00", tax=None, budget_line_id=line)
    assert (await run(maker))["answered"] == 0


async def test_a_task_goes_only_to_someone_who_may_see_the_record(company, maker):
    founder, finance = await company("founder"), await company("finance")
    seller = await company("marketing")
    who = await user_id(seller)
    await refused(founder.post(W, json=RULE | {"person_id": who}), "may not see")
    await ok(founder.post(W, json=RULE | {"to_owner": False}))
    await bill(finance)
    assert (await run(maker))["tasks"] == 0
    notes = (await ok(finance.get("/api/notifications")))["items"]
    assert any("Nobody looks after it" in n["message"] for n in notes)
    assert "Look at large bills" not in (await seller.get("/api/notifications")).text


async def test_dates_that_come_up(company, maker):
    finance, founder = await company("finance"), await company("founder")
    soon, later = today() + timedelta(days=3), today() + timedelta(days=30)
    due = {"name": "Before a bill is due", "trigger": "bill.due", "days": -5,
           "steps": [{"title": "Check the money is there"}]}  # fmt: skip
    await bill(finance, number="B-1", due_on=str(soon))
    far = await bill(finance, number="B-2", due_on=str(later))
    await ok(founder.post(W, json=due))
    assert (await run(maker))["tasks"] == 1
    assert (await run(maker))["tasks"] == 0
    # A new date is a new matter.
    url = f"/api/spending/bills/{far['id']}"
    await ok(finance.patch(url, json={"due_on": str(soon)}))
    assert (await run(maker))["tasks"] == 1


@pytest.mark.parametrize(
    ("values", "why"),
    [
        ({"trigger": "nothing"}, "Nothing here is called"),
        ({"days": -3}, "only for a date"),
        ({"conditions": [{"field": "colour", "op": "is", "value": "red"}]}, "cannot be compared"),
        ({"conditions": [{"field": "amount", "op": "at_least", "value": "many"}]}, "a number"),
        ({"conditions": [{"field": "amount", "op": "at_least", "value": "NaN"}]}, "a number"),
        ({"steps": []}, "which tasks"),
    ],
)
async def test_a_rule_that_cannot_work_is_refused(company, values, why):
    founder = await company("founder")
    await refused(founder.post(W, json=RULE | values), why)


async def test_the_shared_key_cannot_make_rules(company):
    await refused(
        (await company.anonymous(**{"X-API-Key": "shared-test-key"})).post(W, json=RULE),
        "own account",
    )


async def test_one_broken_rule_does_not_stop_the_others(company, maker, monkeypatch):
    finance, founder = await company("finance"), await company("founder")
    await ok(founder.post(W, json=RULE | {"name": "Broken"}))
    await ok(founder.post(W, json=RULE))
    await bill(finance)
    real = service._answer

    async def answer(session, rule, *rest):
        if rule.name == "Broken":
            raise RuntimeError("no")
        return await real(session, rule, *rest)

    monkeypatch.setattr(service, "_answer", answer)
    counts = await run(maker)
    assert counts["failed"] == ["Broken"] and counts["tasks"] == 1
    monkeypatch.setattr(service, "_answer", real)
    # It is tried again, and the other does not answer twice.
    assert (await run(maker))["tasks"] == 1


async def test_a_rule_can_give_its_tasks_to_a_team(company, maker):
    finance, founder = await company("finance"), await company("founder")
    team = await ok(founder.post("/api/teams", json={
        "name": "Accounts", "members": [await user_id(finance)]}))  # fmt: skip
    await ok(founder.post(W, json=RULE | {"team_id": team["id"], "to_owner": False}))
    await bill(finance, number="B-9")
    assert (await run(maker))["tasks"] == 1
    (task,) = await work(finance)
    assert task["team_id"] == team["id"] and task["assignee_id"] is None


async def test_a_rule_can_answer_a_task_but_never_its_own(company, maker):
    founder = await company("founder")
    rule = {"name": "Unblock", "trigger": "task.moved",
            "conditions": [{"field": "to", "op": "is", "value": "blocked"}],
            "steps": [{"title": "Ask what is missing", "after_days": 1}],
            "person_id": await user_id(founder)}  # fmt: skip
    await ok(founder.post(W, json=rule))
    task = await ok(founder.post("/api/tasks", json={"title": "Order parts"}))
    await ok(founder.patch(f"/api/tasks/{task['id']}", json={"state": "blocked"}))
    assert (await run(maker))["tasks"] == 1
    (made,) = await work(founder)
    await ok(founder.patch(f"/api/tasks/{made['id']}", json={"state": "blocked"}))
    assert (await run(maker))["tasks"] == 0
