"""A prototype's plan: order, proof, acceptance, and what investors may hear."""

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from src.core.models import WorkItem
from tests.integration.conftest import requires_db
from tests.integration.helpers import TODAY, approve, ok, refused
from tests.integration.test_agents_run import run
from tests.integration.test_fundraising import make_target
from tests.integration.test_grants import awarded

pytestmark = [pytest.mark.integration, requires_db]

API = "/api/projects"
SOON, LATER = str(date.today() + timedelta(days=20)), str(date.today() + timedelta(days=50))


async def project(client, **values):
    return await ok(client.post(API, json={"name": "Painting drone, prototype 1"} | values))


async def milestone(client, project_id, title="First flight", due=SOON, **values):
    body = {"title": title, "done_when": "Hovers for ten minutes", "due_on": due} | values
    return await ok(client.post(f"{API}/{project_id}/milestones", json=body))


def at(item, step=""):
    return f"{API}/milestones/{item['id']}{step}"


async def finish(team, checker, item, note="Hovered for eleven minutes"):
    await ok(
        team.post(at(item, "/files"), params={"title": "Flight log", "filename": "log.csv"},
                  content=f"log of {item['id']}".encode())
    )  # fmt: skip
    request = await ok(
        team.post(at(item, "/submit"), json={"evidence": note, "completed_on": TODAY})
    )
    await approve(checker, request)
    return await ok(team.post(at(item, "/complete")))


async def test_a_milestone_is_finished_only_with_accepted_proof(company, maker):
    team, manager = await company("engineering"), await company("project_manager")
    plan = await project(team)
    item = await milestone(team, plan["id"], planned_cost="50000.00")
    handed_in = {"evidence": "It flew", "completed_on": TODAY}
    await refused(team.post(at(item, "/submit"), json=handed_in), "Attach the proof")
    await refused(team.post(at(item, "/complete")), "Hand in the proof")

    await ok(team.post(at(item, "/proofs"), json={"title": "Video", "location": "Drive, video 7"}))
    ahead = handed_in | {"completed_on": LATER}
    await refused(team.post(at(item, "/submit"), json=ahead), "in the future")
    request = await ok(team.post(at(item, "/submit"), json=handed_in))
    # Nobody accepts their own proof, and it cannot change while it is checked.
    await refused(team.post(at(item, "/complete")), "not been approved")
    await refused(
        team.post(f"/api/approvals/{request['id']}/decision", json={"approve": True}),
        "projects.approve",
        403,
    )
    await refused(team.patch(at(item), json={"title": "Easier"}), "being checked")
    await approve(manager, request)
    # The person who asked is told what is left to do.
    steps = (await ok(team.get("/api/tasks/next")))["items"]
    assert any(a["link"] == f"#/projects/milestones/{item['id']}" and a["kind"] == "approved"
               for a in steps)  # fmt: skip
    done = await ok(team.post(at(item, "/complete")))
    assert done["state"] == "completed"
    assert done["completed_by"] == "project_manager.one@example.com"
    await refused(team.patch(at(item), json={"title": "Later"}), "is completed")
    async with maker() as s:
        task = await s.scalar(select(WorkItem).where(WorkItem.kind == "milestone"))
        assert (task.state, task.completion_evidence) == ("completed", "It flew")


async def test_proof_taken_back_needs_a_new_decision(company):
    manager, second = await company("project_manager"), await company("project_manager", "two")
    item = await milestone(manager, (await project(manager))["id"])
    await ok(manager.post(at(item, "/proofs"), json={"title": "Video", "location": "Drive 7"}))
    given = {"evidence": "It flew", "completed_on": TODAY}
    first = await ok(manager.post(at(item, "/submit"), json=given))
    await refused(
        manager.post(f"/api/approvals/{first['id']}/decision", json={"approve": True}),
        "cannot also approve",
    )
    await approve(second, first)
    await ok(manager.post(at(item, "/take-back")))
    await ok(manager.post(at(item, "/submit"), json=given | {"evidence": "It flew twice"}))
    await refused(manager.post(at(item, "/complete")), "not been approved")


async def test_order_is_kept_and_circles_are_refused(company):
    team, manager = await company("engineering"), await company("project_manager")
    plan = await project(team)
    first = await milestone(team, plan["id"], "Frame")
    second = await milestone(team, plan["id"], "Flight", LATER, waits_for=[first["id"]])
    third = await milestone(team, plan["id"], "Painting", LATER, waits_for=[second["id"]])
    await refused(team.patch(at(first), json={"waits_for": [third["id"]]}), "circle")
    await refused(team.patch(at(first), json={"waits_for": [first["id"]]}), "circle")
    other = await project(team, name="Another")
    away = await milestone(team, other["id"], "Elsewhere")
    await refused(team.patch(at(first), json={"waits_for": [away["id"]]}), "same project")

    await ok(team.post(at(second, "/proofs"), json={"title": "Video", "location": "Drive 7"}))
    given = {"evidence": "It flew", "completed_on": TODAY}
    await refused(team.post(at(second, "/submit"), json=given), "waits for: Frame")
    await refused(team.post(at(first, "/cancel"), json={"reason": "No need"}), "Others wait")
    moved = await ok(team.patch(at(first), json={"due_on": str(date.today() + timedelta(days=90))}))
    assert moved["days_moved"] == 70
    second = await ok(team.get(at(second)))
    assert "due later" in second["problems"][0]
    await finish(team, manager, first)
    assert (await ok(team.post(at(second, "/submit"), json=given)))["state"] == "pending"

    await refused(
        team.post(f"{API}/{plan['id']}/state", json={"state": "finished", "reason": "Done"}),
        "Still open",
    )
    shown = await ok(team.get(f"{API}/{plan['id']}"))
    assert (shown["progress"]["milestones"], shown["progress"]["completed"]) == (3, 1)


async def test_accepted_proof_reaches_the_grant_once(company):
    fundraising, url, grant = await awarded(company)
    step = {"title": "Prototype flies", "due_on": SOON, "amount": "1000000.00"}
    grant = await ok(fundraising.post(f"{url}/milestones", json=step))
    team, manager = await company("engineering"), await company("project_manager")
    plan = await project(team)
    target = grant["milestones"][0]["id"]
    body = {"title": "Flight", "done_when": "Hovers", "due_on": LATER, "grant_milestone_id": target}
    await refused(team.post(f"{API}/{plan['id']}/milestones", json=body), "not part of")
    await ok(team.patch(f"{API}/{plan['id']}", json={"grant_application_id": grant["id"]}))
    item = await ok(team.post(f"{API}/{plan['id']}/milestones", json=body))
    assert any("The grant expects" in p for p in item["problems"])
    await refused(team.post(f"{API}/{plan['id']}/milestones", json=body), "already answers")
    await refused(team.patch(f"{API}/{plan['id']}", json={"grant_application_id": None}), "Unlink")
    await finish(team, manager, item)
    await refused(team.post(at(item, "/report-to-grant")), "fundraising.write", 403)
    founder = await company("founder")
    await ok(founder.post(at(item, "/report-to-grant")))
    entry = (await ok(fundraising.get(url)))["milestones"][0]
    assert entry["completed_on"] == TODAY and "Flight log" in entry["completion_evidence"]
    await refused(founder.post(at(item, "/report-to-grant")), "already complete")


async def test_investors_hear_only_cleared_wording(company):
    team, manager = await company("engineering"), await company("project_manager")
    fundraising = await company("fundraising")
    plan = await project(team)
    told = await milestone(team, plan["id"], "Flight")
    kept = await milestone(team, plan["id"], "Secret coating")
    note = {"note": "The first prototype hovered for eleven minutes."}
    await refused(manager.put(at(told, "/investor-note"), json=note), "Only finished work")
    await finish(team, manager, told)
    await finish(team, manager, kept)
    await refused(team.put(at(told, "/investor-note"), json=note), "projects.approve", 403)
    await ok(manager.put(at(told, "/investor-note"), json=note))

    round_, _, _ = await make_target(fundraising)
    shown = await run(fundraising, "investor-update", round_id=round_["id"])
    assert note["note"] in shown["output"] and "Secret coating" not in str(shown)
    await ok(manager.put(at(told, "/investor-note"), json={"note": None}))


async def test_costs_and_changes_are_for_the_team(company):
    team, sales = await company("engineering"), await company("sales")
    item = await milestone(team, (await project(team))["id"], planned_cost="50000.00")
    assert (await ok(team.get(at(item))))["planned_cost"] == "50000.00"
    seen = await ok(sales.get(at(item)))
    assert seen["planned_cost"] is None and seen["cost"] is None
    await refused(sales.post(at(item, "/start")), "projects.write", 403)
    await refused((await company("accountant")).get(API), "projects.read", 403)


async def test_a_reminder_follows_the_plan(company, maker):
    team = await company("engineering")
    plan = await project(team)
    item = await milestone(team, plan["id"])
    task = (await ok(team.get("/api/tasks")))["items"][0]
    await refused(
        team.patch(f"/api/tasks/{task['id']}", json={"state": "cancelled"}), "project plan"
    )
    await ok(team.post(f"{API}/{plan['id']}/state", json={"state": "paused", "reason": "Money"}))
    assert (await ok(team.get("/api/tasks")))["items"] == []
    await refused(team.post(at(item, "/start")), "is paused")
    await ok(team.post(f"{API}/{plan['id']}/state", json={"state": "active", "reason": "Money"}))
    assert len((await ok(team.get("/api/tasks")))["items"]) == 1
