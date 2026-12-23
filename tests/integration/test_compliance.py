"""The compliance register through the real app."""

import asyncio
import io
import zipfile
from datetime import timedelta

import pytest
from sqlalchemy import select

from src.compliance import service
from src.compliance.service import add_months, sweep, today
from src.core.models import WorkItem
from src.core.permissions import ROLES
from src.core.work import sweep_deadlines
from tests.integration.conftest import requires_db
from tests.integration.test_sales import ok, refused

pytestmark = [pytest.mark.integration, requires_db]

API = "/api/compliance"


def day(offset):
    return str(today() + timedelta(days=offset))


async def user_id(client):
    return (await ok(client.get("/api/auth/me")))["user_id"]


async def cast(company):
    """A responsible person and an outside reviewer."""
    return await company("compliance"), await company("professional")


async def add(client, reviewer=None, applies=True, **values):
    body = {
        "requirement": "Monthly return",
        "category": "tax",
        "rule": "Section as given by the adviser",
        "source_url": "https://www.gst.gov.in",
        "last_verified_on": day(0),
        "owner_id": await user_id(client),
        **values,
    }
    if reviewer:
        body["reviewer_id"] = await user_id(reviewer)
    item = await ok(client.post(f"{API}/items", json=body))
    if applies:
        body = {"applicability": "applies", "reason": "We are registered"}
        item = await ok(client.post(f"{API}/items/{item['id']}/applicability", json=body))
    return item


async def due(client, item, offset=10, **values):
    body = {"due_on": day(offset), **values}
    item = await ok(client.post(f"{API}/items/{item['id']}/filings", json=body))
    return next(f for f in item["filings"] if f["due_on"] == day(offset))


async def upload(client, item, filing=None, kind="supporting", content=b"figures", name="a.pdf"):
    params = {"title": "Working papers", "filename": name, "kind": kind}
    if filing:
        params["filing_id"] = filing["id"]
    return await ok(client.post(f"{API}/items/{item['id']}/files", params=params, content=content))


def step(client, filing, name, **body):
    return client.post(f"{API}/filings/{filing['id']}/{name}", json=body)


async def tasks(client):
    return (await ok(client.get("/api/tasks")))["items"]


async def test_an_obligation_from_assessment_to_acknowledgement(company):
    owner, adviser = await cast(company)
    item = await add(owner, adviser, recurs_every_months=1)
    assert "applicability_not_reviewed" in item["attention"]
    path = f"{API}/items/{item['id']}"
    await ok(adviser.post(f"{path}/applicability/review", json={"agree": True, "note": "Agreed"}))
    filing = await due(owner, item, period="This month")

    # The owner has a task straight away, and it follows the register.
    [task] = await tasks(owner)
    assert task["title"] == f"Monthly return, due {day(10)}"
    await refused(
        owner.patch(f"/api/tasks/{task['id']}", json={"state": "completed"}), "compliance register"
    )

    await upload(owner, item, filing)
    submitted = {"submitted_on": day(0), "reference": "ARN-1"}
    await refused(step(owner, filing, "complete", **submitted), "not been reviewed")
    await refused(step(adviser, filing, "review", agree=True, note="Fine"), "not been handed over")
    await ok(step(owner, filing, "prepare", note="Please check"))
    assert (await ok(adviser.get("/api/notifications")))["items"][0]["message"].startswith("Ready")
    await ok(step(adviser, filing, "review", agree=True, note="Correct"))

    await refused(step(owner, filing, "complete", **submitted), "Attach the acknowledgement")
    await upload(owner, item, filing, kind="acknowledgement", content=b"receipt")
    late = {"submitted_on": day(1), "reference": "ARN-1"}
    await refused(step(owner, filing, "complete", **late), "in the future")
    done = await ok(step(owner, filing, "complete", **submitted))
    assert await tasks(owner) == []
    await refused(step(owner, filing, "complete", **submitted), "already finished")

    # The next one is proposed, and nobody can act on the date until it is confirmed.
    following = done["next_filing"]
    assert following["due_on"] == str(add_months(today() + timedelta(days=10), 1))
    assert "date_to_confirm" in done["attention"]
    await refused(step(owner, following, "prepare", note="Early"), "confirm the due date")
    body = {"due_on": following["due_on"], "reason": "Checked on the portal"}
    item = await ok(step(owner, following, "date", **body))
    assert item["next_filing"]["due_confirmed"] is True


async def test_nobody_reviews_their_own_work(company):
    founder, second = await company("founder"), await company("founder", "two")
    item = await add(founder, founder)
    filing = await due(founder, item)
    await ok(step(founder, filing, "prepare", note="Done"))
    await refused(step(founder, filing, "review", agree=True, note="Fine"), "Someone other")
    # Another person with authority must say whose professional opinion it is.
    await refused(step(second, filing, "review", agree=True, note="Fine"), "membership number")
    body = {"agree": True, "note": "Letter of today", "professional": "A. Example, ACS 00000"}
    item = await ok(step(second, filing, "review", **body))
    assert item["next_filing"]["reviewed_by"].startswith("A. Example, ACS 00000 (recorded by")


async def test_the_shared_key_can_neither_review_nor_complete(company):
    founder = await company("founder")
    shared = await company.anonymous(**{"X-API-Key": "shared-test-key"})
    item = await add(founder, needs_review=False)
    filing = await due(founder, item)
    await ok(step(founder, filing, "prepare", note="Done"))
    body = {"agree": True, "note": "Fine", "professional": "A. Example, ACS 00000"}
    await refused(step(shared, filing, "review", **body), "Sign in")
    body = {"submitted_on": day(0), "reference": "x"}
    await refused(step(shared, filing, "complete", **body), "Sign in")


async def test_a_change_after_the_review_withdraws_it(company):
    owner, adviser = await cast(company)
    item = await add(owner, adviser)
    path = f"{API}/items/{item['id']}"
    filing = await due(owner, item)

    async def reviewed():
        await ok(step(owner, filing, "prepare", note="Ready"))
        item = await ok(step(adviser, filing, "review", agree=True, note="Fine"))
        assert item["next_filing"]["state"] == "reviewed"
        return item

    async def state():
        return (await ok(owner.get(path)))["next_filing"]["state"]

    await reviewed()
    item = await upload(owner, item, filing)
    assert await state() == "open"

    await reviewed()
    entry = item["evidence"][-1]["id"]
    body = {"reason": "Wrong file"}
    await ok(owner.post(f"{API}/evidence/{entry}/withdraw", json=body))
    assert await state() == "open"

    item = await reviewed()
    await ok(owner.patch(path, json={"version": item["version"], "rule": "Another section"}))
    assert await state() == "open"

    await reviewed()
    await ok(step(owner, filing, "date", due_on=day(12), reason="Extended by notice"))
    assert await state() == "open"

    # An acknowledgement arrives after the review and does not disturb it.
    await reviewed()
    await upload(owner, item, filing, kind="acknowledgement")
    assert await state() == "reviewed"


async def test_a_reviewer_can_send_it_back(company):
    owner, adviser = await cast(company)
    item = await add(owner, adviser)
    filing = await due(owner, item)
    await ok(step(owner, filing, "prepare", note="Ready"))
    item = await ok(step(adviser, filing, "review", agree=False, note="Annexure missing"))
    assert (item["next_filing"]["state"], item["next_filing"]["review_note"]) == (
        "open",
        "Annexure missing",
    )
    path = f"{API}/items/{item['id']}/applicability/review"
    item = await ok(adviser.post(path, json={"agree": False, "note": "Below the threshold"}))
    assert item["applicability"] == "undetermined"
    await refused(step(owner, filing, "prepare", note="Ready"), "First record that this applies")


async def test_a_professional_sees_only_what_they_review(company):
    owner, adviser = await cast(company)
    mine = await add(owner, adviser, requirement="Theirs")
    other = await add(owner, requirement="Not theirs")
    filing = await due(owner, other)
    stored = await upload(owner, other, filing)
    evidence = stored["evidence"][0]["id"]
    await ok(owner.post("/api/tasks", json={"title": "Unassigned"}))

    listed = (await ok(adviser.get(f"{API}/items")))["items"]
    assert [i["id"] for i in listed] == [mine["id"]]
    for path in (f"items/{other['id']}", f"items/{other['id']}/handoff", f"evidence/{evidence}/file", f"filings/{filing['id']}/handoff"):  # fmt: skip
        assert (await adviser.get(f"{API}/{path}")).status_code == 404
    body = {"agree": True, "note": "Fine", "professional": "A. Example, ACS 00000"}
    assert (await step(adviser, filing, "review", **body)).status_code == 404
    assert (await adviser.post(f"{API}/items", json={})).status_code == 403
    assert (await ok(adviser.get(f"{API}/calendar")))["items"] == []
    assert (await ok(adviser.get(f"{API}/people"))) == {"owners": [], "reviewers": []}
    assert (await ok(adviser.get("/api/search", params={"q": "theirs"})))["items"] == []
    assert await tasks(adviser) == []
    assert (await (await company("sales")).get(f"{API}/items")).status_code == 403


async def test_only_suitable_people_are_named(company):
    owner, adviser = await cast(company)
    seller = await user_id(await company("sales"))
    body = {"requirement": "x", "category": "tax"}
    await refused(owner.post(f"{API}/items", json={**body, "owner_id": seller}), "cannot be")
    reviewer = {**body, "reviewer_id": await user_id(owner)}
    await refused(owner.post(f"{API}/items", json=reviewer), "cannot review")
    await refused(owner.post(f"{API}/items", json={**body, "needs_review": False}), "switch off")
    people = await ok(owner.get(f"{API}/people"))
    assert [p["id"] for p in people["reviewers"]] == [await user_id(adviser)]
    assert ROLES["professional"] == {"compliance.read", "compliance.approve"}


async def test_files_come_back_as_they_went_in(company, monkeypatch):
    owner, _ = await cast(company)
    item = await add(owner)
    filing = await due(owner, item)
    page = b"<script>alert(1)</script>"
    stored = await upload(owner, item, filing, content=page, name="..\\..\\evil ünï.html")
    entry = stored["evidence"][0]
    assert entry["filename"] == "evil ünï.html"
    reply = await owner.get(f"{API}/evidence/{entry['id']}/file")
    assert reply.content == page
    assert reply.headers["content-disposition"].startswith("attachment;")
    assert reply.headers["content-type"] == "application/octet-stream"

    body = {"title": "Deed", "location": "Safe, folder 3"}
    await ok(owner.post(f"{API}/items/{item['id']}/evidence", json=body))
    pack = await owner.get(f"{API}/filings/{filing['id']}/handoff")
    with zipfile.ZipFile(io.BytesIO(pack.content)) as archive:
        assert archive.namelist() == [f"{entry['id']}-evil ünï.html", "README.txt"]
        summary = archive.read("README.txt").decode()
    assert entry["sha256"] in summary and "Safe, folder 3" in summary
    # Before there is a date, the question is only whether it applies.
    pack = await owner.get(f"{API}/items/{item['id']}/handoff")
    with zipfile.ZipFile(io.BytesIO(pack.content)) as archive:
        assert archive.namelist() == ["README.txt"]
        assert "Due:" not in archive.read("README.txt").decode()

    monkeypatch.setattr("src.dashboard.backend.routers.compliance.MAX_FILE", 10)
    params = {"title": "Big", "filename": "b"}
    reply = await owner.post(f"{API}/items/{item['id']}/files", params=params, content=b"x" * 11)
    assert reply.status_code == 413
    params["filename"] = "c"
    await refused(owner.post(f"{API}/items/{item['id']}/files", params=params), "empty")


async def test_finished_entries_and_their_evidence_stay(company):
    founder = await company("founder")
    item = await add(founder, needs_review=False)
    filing = await due(founder, item)
    await ok(step(founder, filing, "prepare", note="Ready"))
    item = await upload(founder, item, filing, kind="acknowledgement")
    done = {"submitted_on": day(0), "reference": "1"}
    replies = await asyncio.gather(*(step(founder, filing, "complete", **done) for _ in range(3)))
    assert sorted(r.status_code for r in replies) == [200, 409, 409]
    entry = item["evidence"][0]["id"]
    body = {"reason": "Tidying up"}
    await refused(founder.post(f"{API}/evidence/{entry}/withdraw", json=body), "stays on file")
    await refused(
        step(founder, filing, "date", due_on=day(3), reason="Moved"), "can no longer change"
    )


async def test_reminders_are_raised_once_and_escalate(company, maker, monkeypatch):
    owner, _ = await cast(company)
    item = await add(owner, notice_days=5, renews_on=day(4))
    await due(owner, item, 20)
    orphan = await add(owner, requirement="Nobody's", owner_id=None)
    await due(owner, orphan, 3)
    assert [t["title"] for t in await tasks(owner)] == [f"Nobody's, due {day(3)}"]

    async def run():
        async with maker() as s:
            counts = await sweep(s)
            await s.commit()
            await sweep_deadlines(s)
            await s.commit()
        return counts

    assert await run() == {"tasks": 0, "renewals": 1, "escalated": 1}
    assert await run() == {"tasks": 0, "renewals": 0, "escalated": 0}

    # Time passes with nobody touching the register.
    real = today()
    monkeypatch.setattr(service, "today", lambda: real + timedelta(days=16))
    assert await run() == {"tasks": 1, "renewals": 1, "escalated": 1}
    monkeypatch.setattr(service, "today", lambda: real + timedelta(days=21))
    assert (await run())["escalated"] == 1


async def test_a_suspended_owner_does_not_swallow_reminders(company, maker):
    founder = await company("founder")
    owner, _ = await cast(company)
    item = await add(owner)
    await due(owner, item, 3)
    path = f"/api/admin/users/{item['owner_id']}"
    await ok(founder.patch(path, json={"is_active": False}))
    async with maker() as s:
        assert (await sweep(s))["escalated"] == 1
        await s.commit()
        [task] = await s.scalars(select(WorkItem))
    assert task.assignee_id is None
    assert "no_owner" in (await ok(founder.get(f"{API}/items/{item['id']}")))["attention"]


async def test_doubt_keeps_a_reminder_and_a_reviewed_no_ends_it(company, maker):
    owner, adviser = await cast(company)
    item = await add(owner, adviser, applies=False)
    await due(owner, item, 3)
    path = f"{API}/items/{item['id']}/applicability"
    body = {"applicability": "does_not_apply", "reason": "We do not import"}
    await ok(owner.post(path, json=body))
    assert len(await tasks(owner)) == 1, "one person's opinion is not enough to stop"
    note = {"agree": True, "note": "Confirmed"}
    item = await ok(adviser.post(f"{path}/review", json=note))
    assert item["attention"] == [] and await tasks(owner) == []

    # Changing the question reopens it, task and all.
    body = {"version": item["version"], "rule": "New notification"}
    item = await ok(owner.patch(f"{API}/items/{item['id']}", json=body))
    assert "applicability_not_reviewed" in item["attention"]
    async with maker() as s:
        [task] = await s.scalars(select(WorkItem))
    assert task.state == "ready"


async def test_editing_an_old_copy_is_refused(company):
    owner, _ = await cast(company)
    item = await add(owner)
    path, old = f"{API}/items/{item['id']}", item["version"]
    await ok(owner.patch(path, json={"version": old, "next_action": "Call"}))
    await refused(owner.patch(path, json={"version": old, "next_action": "Write"}), "Reload")
    reply = await owner.patch(path, json={"version": old + 1, "requirement": None})
    assert reply.status_code == 422
    filing = await due(owner, item, 5)
    await refused(owner.post(f"{path}/filings", json={"due_on": filing["due_on"]}), "already")


async def test_the_starter_list_is_added_once_and_presumes_nothing(company):
    owner, _ = await cast(company)
    added = (await ok(owner.post(f"{API}/starter")))["added"]
    assert added > 20 and (await ok(owner.post(f"{API}/starter")))["added"] == 0
    items = (await ok(owner.get(f"{API}/items")))["items"]
    assert {i["applicability"] for i in items} == {"undetermined"}
    assert not any(i["rule"] or i["next_filing"] or i["last_verified_on"] for i in items)


async def test_the_calendar_and_overview_show_what_is_late(company):
    owner, adviser = await cast(company)
    item = await add(owner, adviser, renews_on=day(-1))
    filing = await due(owner, item, -5)
    await due(owner, item, 400)
    entries = (await ok(owner.get(f"{API}/calendar")))["items"]
    assert [(e["kind"], e["on"], e["state"]) for e in entries] == [
        ("due", day(-5), "open"),
        ("renewal", day(-1), "expired"),
    ]
    tiles = {t["label"]: t for t in (await ok(owner.get("/api/overview")))["tiles"]}
    assert tiles["Compliance overdue"]["value"] == 1 and tiles["Compliance overdue"]["alert"]
    await ok(step(owner, filing, "prepare", note="Late, sorry"))
    tiles = {t["label"]: t["value"] for t in (await ok(adviser.get("/api/overview")))["tiles"]}
    assert tiles["Filings to review"] == 1
