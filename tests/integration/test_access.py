"""Teams, extra access, and who may give it."""

from datetime import date, timedelta

import pytest
from sqlalchemy import update

from src.core.access import protect, review
from src.core.models import AccessGrant
from tests.integration.conftest import requires_db
from tests.integration.helpers import ok, refused
from tests.integration.test_compliance import user_id

pytestmark = [pytest.mark.integration, requires_db]

GRANTS = "/api/access/grants"
TOMORROW = str(date.today() + timedelta(days=1))


async def give(client, permission, **who):
    body = {"permission": permission, "reason": "Covers for a colleague"} | who
    return await ok(client.post(GRANTS, json=body))


async def test_extra_access_opens_one_thing_and_ends(company, maker):
    founder, sales = await company("founder"), await company("sales")
    assert (await sales.get("/api/tax/papers")).status_code == 403
    item = await give(founder, "tax.read", user_id=await user_id(sales), ends_on=TOMORROW)
    await ok(sales.get("/api/tax/papers"))
    assert "tax.read" in (await ok(sales.get("/api/auth/me")))["permissions"]
    await refused(founder.post(GRANTS, json={"permission": "tax.read", "reason": "again",
                                             "user_id": await user_id(sales)}), "already")  # fmt: skip
    async with maker() as s:
        assert (await review(s))["told"] == 1
        await s.execute(update(AccessGrant).values(ends_on=date.today() - timedelta(days=1)))
        await s.commit()
    assert (await sales.get("/api/tax/papers")).status_code == 403
    async with maker() as s:
        await s.execute(update(AccessGrant).values(ends_on=None))
        await s.commit()
    await ok(sales.get("/api/tax/papers"))
    await ok(founder.post(f"{GRANTS}/{item['id']}/end", json={"reason": "No longer needed"}))
    assert (await sales.get("/api/tax/papers")).status_code == 403


async def test_nobody_gives_what_they_do_not_hold_or_to_themselves(company):
    founder, admin = await company("founder"), await company("administrator")
    sales = await company("sales")
    body = {"permission": "finance.write", "reason": "Please", "user_id": await user_id(sales)}
    await refused(admin.post(GRANTS, json=body), "do not hold")
    assert (await sales.post(GRANTS, json=body)).status_code == 403
    mine = body | {"permission": "tax.read", "user_id": await user_id(admin)}
    await refused(admin.post(GRANTS, json=mine), "Somebody else")
    await refused(founder.post(GRANTS, json=body | {"permission": "all.things"}), "No such")
    shared = await company.anonymous(**{"X-API-Key": "shared-test-key"})
    assert (await shared.post(GRANTS, json=body)).status_code in (403, 409)


async def test_a_team_gives_its_members_what_it_was_given(company):
    founder, admin = await company("founder"), await company("administrator")
    sales, finance = await company("sales"), await company("finance")
    team = await ok(
        founder.post("/api/teams", json={"name": "Bids", "lead_id": await user_id(sales)})
    )
    assert [m["full_name"] for m in team["members"]] == ["sales.one@example.com"]
    await give(founder, "marketing.write", team_id=team["id"])
    assert "marketing.write" in (await ok(sales.get("/api/auth/me")))["permissions"]
    seat = f"/api/teams/{team['id']}/members/{await user_id(finance)}"
    # Joining gives the team's access, so it needs the same authority.
    await refused(admin.put(seat), "do not hold")
    await ok(founder.put(seat))
    assert "marketing.write" in (await ok(finance.get("/api/auth/me")))["permissions"]
    await ok(founder.delete(seat))
    assert "marketing.write" not in (await ok(finance.get("/api/auth/me")))["permissions"]
    await refused(
        founder.delete(f"/api/teams/{team['id']}/members/{await user_id(sales)}"), "another lead"
    )
    await ok(founder.patch(f"/api/teams/{team['id']}", json={"is_active": False}))
    assert "marketing.write" not in (await ok(sales.get("/api/auth/me")))["permissions"]
    assert (await sales.post("/api/teams", json={"name": "Mine"})).status_code == 403


async def test_asking_for_access(company):
    founder, sales = await company("founder"), await company("sales")
    could = (await ok(sales.get("/api/access/mine")))["could_ask"]
    assert "tax.read" in could and "sales.read" not in could
    ask = {"permission": "tax.read", "reason": "I prepare the tender papers"}
    item = await ok(sales.post("/api/access/requests", json=ask))
    await refused(sales.post("/api/access/requests", json=ask), "asked for this")
    assert (await sales.get("/api/tax/papers")).status_code == 403
    assert (
        await sales.post(f"{GRANTS}/{item['id']}/answer", json={"accept": True})
    ).status_code == 403
    (notice,) = (await ok(founder.get("/api/notifications")))["items"]
    assert "tax.read" in notice["message"]
    await ok(founder.post(f"{GRANTS}/{item['id']}/answer",
                          json={"accept": True, "ends_on": TOMORROW}))  # fmt: skip
    await ok(sales.get("/api/tax/papers"))
    await refused(founder.post(f"{GRANTS}/{item['id']}/answer", json={"accept": False}), "answered")


async def test_the_matrix_shows_who_can_do_what(company):
    founder, sales = await company("founder"), await company("sales")
    await give(founder, "tax.read", user_id=await user_id(sales), ends_on=TOMORROW)
    shown = await ok(founder.get("/api/access/matrix"))
    row = next(p for p in shown["people"] if p["email"].startswith("sales"))
    assert row["modules"]["sales"] == ["view", "work"] and row["modules"]["tax"] == ["view"]
    assert row["extra"] == [f"tax.read (given, until {TOMORROW})"]
    assert (await sales.get("/api/access/matrix")).status_code == 403


async def test_open_work_is_handed_over(company):
    founder, sales, other = (
        await company("founder"), await company("sales"), await company("sales", "two")
    )  # fmt: skip
    me, them = await user_id(sales), await user_id(other)
    await ok(sales.post("/api/tasks", json={"title": "Call back", "assignee_id": me}))
    await ok(sales.post("/api/tasks", json={
        "title": "My own note", "assignee_id": me, "is_private": True}))  # fmt: skip
    url = f"/api/access/people/{me}/hand-over"
    await refused(founder.post(url, json={"to_id": me}), "somebody else")
    counts = await ok(founder.post(url, json={"to_id": them}))
    assert counts == {"moved": 1, "to_change_at_the_record": 0, "private": 1}
    (task,) = (await ok(other.get("/api/tasks", params={"mine": True})))["items"]
    assert task["title"] == "Call back"


async def test_people_with_authority_are_asked_to_protect_their_account(company, maker):
    await company("founder")
    await company("sales")
    async with maker() as s:
        assert (await protect(s))["told"] == 1
        assert (await protect(s))["told"] == 0
