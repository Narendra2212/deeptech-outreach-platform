"""Company papers: who may know of them, what is kept, and when to act."""

from datetime import date, timedelta

import pytest
from sqlalchemy import select, update

from src.core.models import AuditEvent, User, WorkItem
from src.documents.models import CompanyDocument
from src.documents.service import sweep
from tests.integration.conftest import requires_db
from tests.integration.helpers import TODAY, approve, ok, refused
from tests.integration.test_weekly_report import part, prepare

pytestmark = [pytest.mark.integration, requires_db]

API = "/api/documents"
SOON, FAR = str(date.today() + timedelta(days=10)), str(date.today() + timedelta(days=400))


async def document(client, title="Falcon NDA", **values):
    return await ok(client.post(API, json={"title": title, "kind": "nda"} | values))


def add(client, item, text="First text", note="First"):
    return client.post(
        f"{API}/{item['id']}/versions", params={"filename": "nda.pdf", "note": note},
        content=text.encode(),
    )  # fmt: skip


async def user_id(maker, email):
    async with maker() as s:
        return await s.scalar(select(User.id).where(User.email == email))


async def test_a_confidential_paper_does_not_exist_for_others(company, maker):
    owner, other = await company("finance"), await company("procurement")
    founder, administrator = await company("founder"), await company("administrator")
    item = await document(owner, party="Falcon Works", expires_on=SOON, in_force=True)
    url = f"{API}/{item['id']}"
    assert item["access"] == "confidential"
    for client in (
        other,
        administrator,
        await company.anonymous(**{"X-API-Key": "shared-test-key"}),
    ):
        await refused(client.get(url), "No document", 404)
        assert (await ok(client.get(API)))["total"] == 0
        assert (await ok(client.get("/api/search", params={"q": "Falcon"})))["items"] == []
    assert (await ok(founder.get(url)))["title"] == "Falcon NDA"
    # Neither the log nor the reminder tells its name.
    assert "Falcon" not in (await administrator.get("/api/admin/audit")).text
    async with maker() as s:
        task = await s.scalar(select(WorkItem).where(WorkItem.kind == "document"))
        assert "Falcon" not in task.title
    report = await prepare(founder)
    assert "Falcon" not in str(report["sections"])

    reader = await user_id(maker, "procurement.one@example.com")
    await ok(owner.put(f"{url}/readers", json={"readers": [{"user_id": reader}]}))
    seen = await ok(other.get(url))
    assert seen["title"] == "Falcon NDA" and seen["can_change"] is False
    await refused(other.patch(url, json={"title": "Mine"}), "not change it")
    await refused(other.get(f"{url}/history"), "Only its owner")
    await refused(
        owner.put(
            f"{url}/readers", json={"readers": [{"user_id": await user_id(maker, "x") or 0}]}
        ),
        "active account",
    )
    await ok(owner.put(f"{url}/readers", json={"readers": []}))
    await refused(other.get(url), "No document", 404)

    await ok(owner.patch(url, json={"access": "company"}))
    assert (await ok(other.get(url)))["can_change"] is True
    await refused(other.patch(url, json={"access": "confidential"}), "Only its owner")
    assert "Falcon NDA" in str(part(await prepare(founder), "documents")["items"])


async def test_versions_are_kept_and_readings_recorded(company):
    owner, founder = await company("finance"), await company("founder")
    item = await document(owner)
    url = f"{API}/{item['id']}"
    await ok(add(owner, item))
    await refused(add(owner, item), "same file")
    shown = await ok(add(owner, item, "Second text", "Their comments"))
    assert [v["number"] for v in shown["versions"]] == [2, 1]
    assert (await owner.get(f"{url}/versions/1")).content == b"First text"
    opened = [e for e in (await ok(owner.get(f"{url}/history")))["items"]
              if e["action"] == "document.opened"]  # fmt: skip
    assert opened[0]["changes"] == {"version": {"to": 1}}

    wrong = {"reason": "Filed by mistake"}
    await refused(owner.post(f"{url}/versions/1/remove", json=wrong), "Only a founder")
    await ok(founder.post(f"{url}/versions/1/remove", json=wrong))
    await refused(owner.get(f"{url}/versions/1"), "was removed")
    assert (await owner.get(f"{url}/versions/2")).content == b"Second text"


async def test_nothing_is_signed_without_a_founder(company):
    owner, founder = await company("sales_manager"), await company("founder")
    item = await document(owner)
    url = f"{API}/{item['id']}"
    await refused(owner.post(f"{url}/request-approval"), "Add the text")
    await ok(add(owner, item))
    copy = {"params": {"filename": "signed.pdf", "signed_on": TODAY}, "content": b"signed"}
    await refused(owner.post(f"{url}/signed", **copy), "not been approved")
    first = await ok(owner.post(f"{url}/request-approval"))
    await approve(founder, first)
    # A new text needs a new decision.
    await ok(add(owner, item, "Changed clause", "Changed"))
    await refused(owner.post(f"{url}/signed", **copy), "not been approved")
    await approve(founder, await ok(owner.post(f"{url}/request-approval")))
    steps = (await ok(owner.get("/api/tasks/next")))["items"]
    assert any(a["link"] == f"#/documents/{item['id']}" for a in steps)
    done = await ok(owner.post(f"{url}/signed", **copy))
    assert (done["state"], done["signed_on"]) == ("in_force", TODAY)
    assert done["versions"][0]["is_signed"] is True


async def test_reminders_until_someone_acts(company, maker):
    owner, founder = await company("compliance"), await company("founder")
    early = str(date.today() + timedelta(days=5))
    await refused(
        owner.post(API, json={"title": "Policy", "kind": "insurance", "renews_itself": True}),
        "renews on",
    )
    item = await document(owner, "Fire insurance", access="company", in_force=True,
                          expires_on=FAR, remind_days=30)  # fmt: skip
    url = f"{API}/{item['id']}"

    async def tasks():
        return [t["title"] for t in (await ok(owner.get("/api/tasks")))["items"]]

    assert await tasks() == []
    await ok(owner.patch(url, json={"expires_on": SOON, "notice_by": early}))
    names = await tasks()
    assert len(names) == 2 and "Fire insurance: last day to renew" in names[0]
    task = (await ok(owner.get("/api/tasks")))["items"][0]
    await refused(
        owner.patch(f"/api/tasks/{task['id']}", json={"state": "completed"}), "company documents"
    )
    async with maker() as s:
        assert (await sweep(s))["escalated"] == 0
        await s.execute(update(CompanyDocument).values(notice_by=date.today() - timedelta(days=3)))
        await s.commit()
        assert (await sweep(s))["escalated"] == 1
        assert (await sweep(s))["escalated"] == 0
        await s.commit()
    told = [n["message"] for n in (await ok(founder.get("/api/notifications")))["items"]]
    assert any("Fire insurance" in m for m in told)
    tiles = {t["label"]: t for t in (await ok(owner.get("/api/overview")))["tiles"]}
    assert tiles["Document dates in 60 days"]["alert"] is True

    await ok(owner.patch(url, json={"expires_on": FAR, "notice_by": None}))
    assert await tasks() == []
    await ok(owner.post(f"{url}/end", json={"reason": "Replaced"}))
    await refused(owner.patch(url, json={"title": "New"}), "has ended")


async def test_the_data_room_gets_a_copy_only_from_a_founder(company, maker):
    owner, founder = await company("fundraising"), await company("founder")
    item = await document(owner, in_force=True, signed_on=TODAY)
    await ok(add(owner, item))
    assert (await ok(owner.get("/api/fundraising/files")))["items"] == []
    copy = {"version": 1, "category": "Legal"}
    await refused(owner.post(f"{API}/{item['id']}/data-room", json=copy), "Only a founder")
    made = await ok(founder.post(f"{API}/{item['id']}/data-room", json=copy))
    assert made["access"] == "internal"
    async with maker() as s:
        actions = set(await s.scalars(select(AuditEvent.action)))
        assert {"document.copied_to_data_room", "data_room.added"} <= actions
