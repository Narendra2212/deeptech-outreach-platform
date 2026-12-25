"""Giving out work, doing it together, and planning it."""

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import update

from src.compliance.service import today
from src.core.models import WorkItem
from src.tasks.assign import escalate, share_out
from src.tasks.models import RepeatingTask
from src.tasks.service import run_repeats
from tests.integration.conftest import requires_db
from tests.integration.helpers import TODAY, ok, refused
from tests.integration.test_compliance import user_id
from tests.integration.test_projects import at, milestone, project

pytestmark = [pytest.mark.integration, requires_db]

T = "/api/tasks"


def day(n):
    return str(today() + timedelta(days=n))


async def task(client, title="Order parts", **values):
    return await ok(client.post(T, json={"title": title} | values))


async def move(client, item, state, **values):
    return await ok(client.patch(f"{T}/{item['id']}", json={"state": state} | values))


async def team_of(founder, *clients, lead=None, **values):
    body = {"name": "Workshop", "members": [await user_id(c) for c in clients]} | values
    if lead:
        body["lead_id"] = await user_id(lead)
    return await ok(founder.post("/api/teams", json=body))


async def titles(client, **query):
    return [t["title"] for t in (await ok(client.get(T, params=query)))["items"]]


async def test_who_sees_and_changes_a_task(company):
    founder, lead = await company("founder"), await company("engineering")
    member, outside = await company("engineering", "two"), await company("sales")
    team = await team_of(founder, member, lead=lead)
    item = await task(lead, assignee_id=await user_id(member), team_id=team["id"])
    url = f"{T}/{item['id']}"
    assert (await outside.get(url)).status_code == 404
    assert (await outside.patch(url, json={"title": "x"})).status_code == 404
    assert (await ok(member.get(url)))["standing"] == "change"
    # A follower sees and comments, a helper works, neither gives it away.
    them = await user_id(outside)
    await ok(lead.put(f"{url}/people", json={"followers": [them]}))
    assert (await ok(outside.get(url)))["standing"] == "see"
    await refused(outside.patch(url, json={"state": "in_progress"}), "not change it")
    await ok(outside.post(f"{url}/comments", json={"text": "Which size?"}))
    await ok(lead.put(f"{url}/people", json={"helpers": [them]}))
    await ok(outside.patch(url, json={"state": "in_progress"}))
    await refused(outside.patch(url, json={"assignee_id": them}), "not change it")
    await refused(outside.put(f"{url}/people", json={"followers": []}), "not change it")
    notes = [n["message"] for n in (await ok(member.get("/api/notifications")))["items"]]
    assert any("wrote on" in n for n in notes)


async def test_a_private_task_is_for_the_people_on_it(company):
    founder, sales, other = (
        await company("founder"), await company("sales"), await company("sales", "two")
    )  # fmt: skip
    item = await task(sales, "Think about a raise", is_private=True)
    for client in (founder, other):
        assert (await client.get(f"{T}/{item['id']}")).status_code == 404
        assert item["title"] not in await titles(client)
    await ok(sales.post(f"{T}/{item['id']}/comments",
                        json={"text": "Your view?", "tell": [await user_id(other)]}))  # fmt: skip
    assert (await ok(other.get(f"{T}/{item['id']}")))["comments"][0]["text"] == "Your view?"
    part = await task(sales, "Collect figures", parent_id=item["id"])
    assert part["is_private"]


async def test_a_task_is_done_when_its_parts_list_and_check_are(company):
    sales, other = await company("sales"), await company("sales", "two")
    item = await task(sales, assignee_id=await user_id(sales), checks=["Ask for a price"],
                      reviewer_id=await user_id(other))  # fmt: skip
    url = f"{T}/{item['id']}"
    part = await task(sales, "Find a supplier", parent_id=item["id"])
    await refused(sales.post(T, json={"title": "x", "parent_id": part["id"]}), "parts of its own")
    await refused(sales.patch(url, json={"state": "review"}), "still open")
    await move(sales, part, "completed")
    await refused(sales.patch(url, json={"state": "review"}), "checklist")
    (line,) = (await ok(sales.get(url)))["checks"]
    await ok(sales.put(f"{url}/checks/{line['id']}", json={"done": True}))
    await refused(sales.patch(url, json={"state": "completed"}), "Another person")
    await move(sales, item, "review")
    waits = (await ok(other.get(f"{T}/next")))["items"]
    assert [w["why"] for w in waits if w["title"] == item["title"]] == ["Please check this"]
    await ok(other.patch(url, json={"state": "completed"}))
    history = (await ok(sales.get(url)))["history"]
    assert {h["action"] for h in history} >= {"task.created", "task.check", "task.updated"}


async def test_order_is_kept_and_circles_are_refused(company):
    sales = await company("sales")
    first, then, last = [await task(sales, n, assignee_id=await user_id(sales)) for n in "abc"]
    await ok(sales.put(f"{T}/{then['id']}/waits-for", json={"waits_for": [first["id"]]}))
    await ok(sales.put(f"{T}/{last['id']}/waits-for", json={"waits_for": [then["id"]]}))
    await refused(
        sales.put(f"{T}/{first['id']}/waits-for", json={"waits_for": [last["id"]]}), "circle"
    )
    await refused(sales.patch(f"{T}/{then['id']}", json={"state": "in_progress"}), "waits for: a")
    await move(sales, then, "blocked")
    await move(sales, first, "completed")
    assert (await ok(sales.get(f"{T}/{then['id']}")))["state"] == "ready"


async def test_files_and_hours(company):
    sales, other = await company("sales"), await company("sales", "two")
    item = await task(sales, assignee_id=await user_id(sales))
    url = f"{T}/{item['id']}"
    file = await ok(sales.post(f"{url}/files", params={"filename": "a.txt"}, content=b"hello"))
    await refused(
        sales.post(f"{url}/files", params={"filename": "b.txt"}, content=b"hello"), "already"
    )
    assert (await sales.get(f"{url}/files/{file['id']}")).content == b"hello"
    assert (await other.get(f"{url}/files/{file['id']}")).status_code == 404
    await ok(sales.post(f"{url}/time", json={"on": TODAY, "hours": "20"}))
    await refused(sales.post(f"{url}/time", json={"on": TODAY, "hours": "5"}), "24 hours")
    await refused(sales.post(f"{url}/time", json={"on": day(2), "hours": "1"}), "future")
    seen = await ok(sales.get(url))
    assert seen["hours_spent"] == "20.00"
    await ok(sales.delete(f"{url}/time/{seen['time'][0]['id']}"))


async def test_the_best_person_is_the_one_who_fits_and_has_room(company):
    founder = await company("founder")
    a, b, c = [await company("engineering", tag) for tag in ("a", "b", "c")]
    team = await team_of(founder, a, b, c)
    await ok(a.patch("/api/auth/account", json={"skills": ["Welding"]}))
    await ok(c.post(f"{T}/away", json={
        "user_id": await user_id(c), "starts_on": TODAY, "ends_on": day(60)}))  # fmt: skip
    item = await task(founder, team_id=team["id"], labels=["welding"], due_at=day(10))
    offers = (await ok(founder.get(f"{T}/{item['id']}/suggestions")))["items"]
    assert [o["user_id"] for o in offers] == [await user_id(a), await user_id(b)]
    assert "knows welding" in offers[0]["why"]
    # Full, the same person comes last although they know the work.
    await task(
        founder, "Big job", assignee_id=await user_id(a), estimate_hours="300", due_at=day(9)
    )
    offers = (await ok(founder.get(f"{T}/{item['id']}/suggestions")))["items"]
    assert offers[0]["user_id"] == await user_id(b)
    given = await ok(founder.post(f"{T}/assign", json={"ids": [item["id"], 9999],
                                                       "choose_for_me": True}))  # fmt: skip
    assert given["done"] == [item["id"]] and given["refused"][0]["id"] == 9999
    seen = await ok(b.get(f"{T}/{item['id']}"))
    assert seen["assignee_id"] == await user_id(b) and "hours taken" in seen["assigned_because"]


async def test_work_nobody_has_finds_its_team_and_person(company, maker):
    founder, a, b = (
        await company("founder"), await company("sales", "a"), await company("sales", "b")
    )  # fmt: skip
    team = await team_of(founder, a, b, takes=["sales"], assigns_itself=True)
    await refused(
        founder.post("/api/teams", json={"name": "Other", "takes": ["sales"]}), "already takes"
    )
    item = await task(founder, "Answer the lead", subject_type="sales_lead", subject_id="1")
    chosen = await task(founder, "Mine to give", assignee_id=await user_id(founder))
    async with maker() as s:
        assert await share_out(s) == {"to_teams": 1, "to_people": 1, "moved_on": 0}
        await s.commit()
        assert (await share_out(s))["to_people"] == 0
    seen = await ok(founder.get(f"{T}/{item['id']}"))
    assert seen["team_id"] == team["id"]
    has = seen["assignee_id"]
    assert (await ok(founder.get(f"{T}/{chosen['id']}")))["assignee_id"] == await user_id(founder)
    # The person is away for long: what the platform gave them moves on.
    await ok(founder.post(f"{T}/away", json={
        "user_id": has, "starts_on": TODAY, "ends_on": day(90)}))  # fmt: skip
    async with maker() as s:
        assert (await share_out(s))["moved_on"] == 1
        await s.commit()
    seen = await ok(founder.get(f"{T}/{item['id']}"))
    assert seen["assignee_id"] != has and "is away" in seen["assigned_because"]


async def test_a_team_that_does_not_assign_itself_picks(company, maker):
    founder, lead, a = (
        await company("founder"), await company("sales", "lead"), await company("sales", "a")
    )  # fmt: skip
    await team_of(founder, a, lead=lead, takes=["sales"])
    item = await task(founder, subject_type="sales_lead", subject_id="1")
    async with maker() as s:
        await share_out(s)
        await s.execute(update(WorkItem).values(state_since=datetime(2026, 1, 1)))
        await s.commit()
        assert (await escalate(s))["stuck"] == 2
        assert (await escalate(s))["stuck"] == 0
        await s.commit()
    said = [n["message"] for n in (await ok(lead.get("/api/notifications")))["items"]]
    assert f"Nobody has taken it: {item['title']}" in said
    await ok(a.patch(f"{T}/{item['id']}", json={"assignee_id": await user_id(a)}))


async def test_repeats_make_each_task_once_and_skip_missed_days(company, maker):
    sales, other = await company("sales"), await company("sales", "two")
    plan = {"title": "Look through the leads", "every": "day", "first_on": TODAY,
            "checks": ["Answer each"], "assignee_id": await user_id(sales)}  # fmt: skip
    made = await ok(sales.post(f"{T}/repeats", json=plan))
    await refused(sales.post(f"{T}/repeats", json=plan | {"first_on": day(-1)}), "in the past")
    async with maker() as s:
        assert (await run_repeats(s))["made"] == 1
        assert (await run_repeats(s))["made"] == 0
        await s.execute(update(RepeatingTask).values(
            first_on=today() - timedelta(days=9), next_on=today() - timedelta(days=9)))  # fmt: skip
        await s.commit()
        await run_repeats(s)
        await s.commit()
    assert await titles(sales) == [plan["title"]]
    url = f"{T}/repeats/{made['id']}"
    await refused(other.patch(url, json={"is_active": False}), "Only the person")
    assert (await ok(other.get(f"{T}/repeats")))["items"] == []
    assert not (await ok(sales.patch(url, json={"is_active": False})))["is_active"]
    await ok(sales.delete(url))


async def test_workload_is_shown_to_who_leads(company):
    founder, lead, a = (
        await company("founder"), await company("sales", "lead"), await company("sales", "a")
    )  # fmt: skip
    await team_of(founder, a, lead=lead)
    await task(lead, assignee_id=await user_id(a), estimate_hours="200", due_at=day(5))

    async def names(client):
        return {p["full_name"]: p for p in (await ok(client.get(f"{T}/workload")))["items"]}

    assert len(await names(founder)) == 3 and len(await names(a)) == 1
    seen = await names(lead)
    assert len(seen) == 2 and seen["sales.a@example.com"]["hours_there"] > 0
    assert seen["sales.a@example.com"]["is_over"]
    await refused(a.post(f"{T}/away", json={
        "user_id": await user_id(lead), "starts_on": TODAY, "ends_on": TODAY}), "people you lead")  # fmt: skip


async def test_lists_can_be_narrowed(company):
    sales = await company("sales")
    await task(sales, "Late 100% sure", due_at=day(-3), labels=["Fair"])
    await task(sales, "Later", due_at=day(9))
    assert await titles(sales, late=True) == ["Late 100% sure"]
    assert await titles(sales, label="fair") == ["Late 100% sure"]
    assert await titles(sales, q="100%") == ["Late 100% sure"]
    assert await titles(sales, due_from=day(1), due_until=day(9)) == ["Later"]
    assert len(await titles(sales, unassigned=True)) == 2


# -- projects --------------------------------------------------------------------


async def test_a_milestone_waits_for_its_tasks(company):
    manager, member = await company("project_manager"), await company("sales")
    plan = await project(manager, kind="event")
    step = await milestone(manager, plan["id"])
    item = await task(manager, "Book the stand", milestone_id=step["id"])
    assert item["project_id"] == plan["id"]
    assert (await member.get(f"{T}/{item['id']}")).status_code == 404
    await ok(manager.put(f"/api/projects/{plan['id']}/members",
                         json={"members": [await user_id(member)]}))  # fmt: skip
    await ok(member.get(f"{T}/{item['id']}"))
    await ok(manager.post(at(step, "/proofs"), json={"title": "Mail", "location": "Drive, 7"}))
    hand_in = {"evidence": "Booked", "completed_on": TODAY}
    await refused(manager.post(at(step, "/submit"), json=hand_in), "Tasks still open")
    await move(manager, item, "completed")
    await ok(manager.post(at(step, "/submit"), json=hand_in))
    shown = await ok(manager.get(f"/api/projects/{plan['id']}"))
    assert shown["work"][str(step["id"])] == {"done": 1, "all": 1} and len(shown["members"]) == 1


async def test_a_ready_plan_brings_its_tasks_and_cancelling_closes_them(company):
    manager = await company("project_manager")
    plan = await project(manager, kind="fundraising")
    url = f"/api/projects/{plan['id']}"
    await ok(manager.post(f"{url}/plan", json={"template": "fundraise", "starts_on": TODAY}))
    line = await ok(manager.get(f"{url}/timeline"))
    assert len(line["milestones"]) == 6 and line["from"] <= line["today"] <= line["until"]
    assert all(m["tasks"] for m in line["milestones"])
    assert line["milestones"][0]["starts_on"] <= line["milestones"][0]["due_on"]
    await refused(
        manager.post(f"{url}/state", json={"state": "finished", "reason": "Done"}), "open"
    )
    await ok(manager.post(f"{url}/state", json={"state": "cancelled", "reason": "Not now"}))
    assert await titles(manager, project_id=plan["id"]) == []


async def test_the_work_plan_respects_hours_order_and_days_away(company):
    manager, one = await company("project_manager"), await company("engineering")
    plan = await project(manager)
    who = await user_id(one)
    url = f"/api/projects/{plan['id']}/work-plan"
    big = {"project_id": plan["id"], "assignee_id": who, "estimate_hours": "16"}
    first = await task(manager, "First", **big)
    then = await task(manager, "Then", priority="critical", **big)
    await ok(manager.put(f"{T}/{then['id']}/waits-for", json={"waits_for": [first["id"]]}))
    ahead = {i["title"]: i for i in (await ok(manager.get(url)))["items"]}
    assert ahead["First"]["due_on"] < ahead["Then"]["starts_on"]
    assert date.fromisoformat(ahead["Then"]["due_on"]).weekday() < 5
    seen = [{"id": i["id"], "due_on": i["due_on"]} for i in ahead.values()]
    await ok(one.post(f"{T}/away", json={
        "user_id": who, "starts_on": TODAY, "ends_on": day(14)}))  # fmt: skip
    await refused(manager.post(url, json={"dates": seen}), "changed meanwhile")
    ahead = (await ok(manager.get(url)))["items"]
    assert all(i["starts_on"] > day(14) for i in ahead)
    seen = [{"id": i["id"], "due_on": i["due_on"]} for i in ahead]
    assert (await ok(manager.post(url, json={"dates": seen})))["moved"] == 2
    assert (await ok(manager.get(f"{T}/{first['id']}")))["starts_on"] > day(14)
