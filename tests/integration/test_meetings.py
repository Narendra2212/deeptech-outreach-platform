"""Arranging, preparing for and recording meetings, and assessing a site."""

from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from src.integrations.calendar import GoogleCalendar
from src.integrations.gmail import GmailClient, GmailCredentials
from tests.integration.conftest import requires_db
from tests.integration.helpers import TODAY, ok, refused
from tests.integration.test_fundraising import make_person, make_target
from tests.integration.test_sales import make_contact, make_lead, qualify

pytestmark = [pytest.mark.integration, requires_db]

M = "/api/meetings"
ROUTER = "src.dashboard.backend.routers.meetings.calendar"
START = datetime.now(UTC).replace(microsecond=0) + timedelta(days=3)


class Calendar:
    """Keeps events by id, as Google does."""

    def __init__(self, busy=()):
        self.events, self.calls, self.taken = {}, 0, list(busy)

    async def put(self, *, id, **event):
        self.calls += 1
        self.events[id] = event
        return {"id": id, "htmlLink": "https://calendar.google.com/event?eid=1"}

    async def busy(self, start, end):
        return self.taken

    async def cancel(self, id, *, tell_guests):
        self.events[id]["cancelled"] = tell_guests


def times(at=START, minutes=30):
    ends = at + timedelta(minutes=minutes)
    return {"starts_at": at.isoformat(), "ends_at": ends.isoformat()}


async def make_opportunity(client):
    account, lead = await make_lead(client)
    await qualify(client, lead)
    for stage in ("contacted", "engaged"):
        await ok(client.post(f"/api/sales/leads/{lead['id']}/stage", json={"stage": stage}))
    return account, await ok(client.post(f"/api/sales/leads/{lead['id']}/convert"))


async def test_a_meeting_is_put_in_the_calendar_only_when_asked(company, monkeypatch):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    person = await make_person(team, firm)
    calendar = Calendar()
    monkeypatch.setattr(ROUTER, lambda: calendar)
    body = {"target_id": target["id"], "title": "First call", "agenda": "Introductions", **times()}
    meeting = await ok(team.post(M, json=body))
    url = f"{M}/{meeting['id']}"
    assert calendar.events == {} and meeting["external_calendar_id"] is None

    # In our own calendar, and twice makes no second event.
    await ok(team.post(f"{url}/calendar", json={}))
    await ok(team.post(f"{url}/calendar", json={}))
    assert (len(calendar.events), calendar.calls) == (1, 2)
    assert next(iter(calendar.events.values()))["guests"] == []

    # An invitation is a message to someone outside.
    invite = {"invite": [person["id"]]}
    await refused(team.post(f"{url}/calendar", json=invite), "fundraising.approve", 403)
    shown = await ok(founder.post(f"{url}/calendar", json=invite))
    assert shown["invited"] == ["partner@fund.example"]
    await refused(team.post(f"{url}/calendar", json={}), "fundraising.approve", 403)

    body = {"held": False, "outcome": "They asked to move it"}
    await ok(founder.post(f"{url}/outcome", json=body))
    assert next(iter(calendar.events.values()))["cancelled"] is True


async def test_nobody_who_opted_out_is_invited(company, monkeypatch):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    person = await make_person(team, firm)
    calendar = Calendar()
    monkeypatch.setattr(ROUTER, lambda: calendar)
    meeting = await ok(team.post(M, json={"target_id": target["id"], "title": "Call", **times()}))
    stop = {"scope": "email", "value": "partner@fund.example", "reason": "Asked us to stop"}
    await ok(team.post("/api/suppressions", json=stop))
    invite = founder.post(f"{M}/{meeting['id']}/calendar", json={"invite": [person["id"]]})
    await refused(invite, "Do not contact")
    assert calendar.events == {}


async def test_the_preparation_sheet_says_what_is_checked(company):
    team = await company("fundraising")
    _, firm, target = await make_target(team)
    await make_person(team, firm)
    fact = {"value": "prototype", "status": "unverified", "evidence": "Founder"}
    await ok((await company("founder")).put("/api/company/profile/stage", json=fact))
    meeting = await ok(team.post(M, json={"target_id": target["id"], "title": "Call", **times()}))
    sheet = (await ok(team.get(f"{M}/{meeting['id']}")))["sheet"]
    assert sheet["who"] == ["Test Partner, role not recorded"]
    assert "What size of investment do you usually make?" in sheet["ask"]
    assert not any("Stage" in line for line in sheet["we_can_say"])
    assert any(line.startswith("Stage: recorded as") for line in sheet["do_not_claim"])


async def test_each_side_sees_only_its_own_meetings(company):
    team, sales = await company("fundraising"), await company("sales")
    _, _, target = await make_target(team)
    account, opportunity = await make_opportunity(sales)
    contact = await make_contact(sales, account, email="buyer@plant.example")
    theirs = await ok(team.post(M, json={"target_id": target["id"], "title": "A", **times()}))
    body = {"opportunity_id": opportunity["id"], "contact_ids": [contact["id"]], "title": "B"}
    ours = await ok(sales.post(M, json={**body, **times()}))
    assert [m["title"] for m in (await ok(sales.get(M)))["items"]] == ["B"]
    assert [m["title"] for m in (await ok(team.get(M)))["items"]] == ["A"]
    await refused(sales.get(f"{M}/{theirs['id']}"), "No meeting", 404)
    await refused(team.get(f"{M}/{ours['id']}"), "No meeting", 404)
    outcome = {"held": True, "outcome": "Good"}
    path = f"/api/fundraising/meetings/{ours['id']}/outcome"
    await refused(team.post(path, json=outcome), "No meeting", 404)
    sheet = (await ok(sales.get(f"{M}/{ours['id']}")))["sheet"]
    assert "Is there a budget for this, and in which year?" in sheet["ask"]


async def test_agreed_actions_become_tasks(company):
    sales = await company("sales")
    _, opportunity = await make_opportunity(sales)
    past = datetime.now(UTC) - timedelta(hours=2)
    body = {"opportunity_id": opportunity["id"], "title": "Call", **times(past)}
    meeting = await ok(sales.post(M, json=body))
    due = str(date.today() + timedelta(days=4))
    outcome = {
        "held": True,
        "outcome": "They want a site visit",
        "actions": [{"what": "Propose dates for the visit", "due_on": due}, {"what": "Send terms"}],
    }
    url = f"{M}/{meeting['id']}/outcome"
    await ok(sales.post(url, json=outcome))
    await refused(sales.post(url, json=outcome), "already recorded")
    titles = [t["title"] for t in (await ok(sales.get("/api/tasks?scope=all")))["items"]]
    assert {"Propose dates for the visit", "Send terms"} <= set(titles)
    lead = await ok(sales.get(f"/api/sales/leads/{opportunity['lead_id']}"))
    assert lead["next_follow_up_on"] == due


async def test_free_times_leave_out_what_is_taken(company, monkeypatch):
    team = await company("fundraising")
    day = date.today() + timedelta(days=7)
    while day.weekday() != 2:
        day += timedelta(days=1)
    # 09:00 to 17:30 in India.
    at = datetime.combine(day, datetime.min.time())
    monkeypatch.setattr(
        ROUTER, lambda: Calendar([(at + timedelta(hours=3.5), at + timedelta(hours=12))])
    )
    found = (await ok(team.get(f"{M}/free-times?day={day}&days=1")))["items"]
    assert [f["starts_at"] for f in found] == [(at + timedelta(hours=12)).isoformat()]


async def test_a_site_is_judged_only_once_enough_is_known(company):
    sales = await company("sales")
    _, opportunity = await make_opportunity(sales)
    url = f"/api/sales/opportunities/{opportunity['id']}"
    site = await ok(sales.post(f"{url}/sites", json={"site_name": "Silo 4"}))
    judge = {"outcome": "suitable_with_conditions", "note": "Only on calm mornings"}
    await refused(
        sales.post(f"/api/sales/sites/{site['id']}/outcome", json=judge),
        "whether flying is allowed",
    )
    seen = {
        "assessed_on": TODAY,
        "assessor": "A Surveyor",
        "structure": "Silo",
        "height_m": "42.5",
        "access_note": "Road on two sides",
        "hazards": "Power line to the north",
        "airspace_note": "Marked green on the map",
        "airspace_source": "Official airspace map, looked up today",
    }
    seen["airspace_source"], source = "", seen["airspace_source"]
    await ok(sales.patch(f"/api/sales/sites/{site['id']}", json=seen))
    await refused(
        sales.post(f"/api/sales/sites/{site['id']}/outcome", json=judge), "the source for that"
    )
    body = {"airspace_source": source}
    await ok(sales.patch(f"/api/sales/sites/{site['id']}", json=body))
    await ok(sales.post(f"/api/sales/sites/{site['id']}/outcome", json=judge))
    shown = await ok(sales.get(url))
    assert shown["feasibility"] == "feasible_with_work"
    assert shown["site_assessments"][0]["outcome"] == "suitable_with_conditions"

    need = {"opportunity_id": opportunity["id"], "description": "Two coats", "source": "Email"}
    await refused(
        sales.post("/api/sales/needs", json={**need, "can_meet": "yes"}), "why you believe"
    )
    made = await ok(sales.post("/api/sales/needs", json=need))
    assert made["can_meet"] == "to_check"


async def test_a_lost_answer_from_google_books_once(monkeypatch):
    """The event has our id, so the second request finds the first."""
    events, seen = {}, []

    def google(request):
        seen.append(request.method)
        if request.url.host == "oauth2.googleapis.com":
            scope = "https://www.googleapis.com/auth/gmail.send "
            scope += "https://www.googleapis.com/auth/calendar.events"
            return httpx.Response(200, json={"access_token": "t", "scope": scope})
        import json

        body = json.loads(request.content)
        if request.method == "POST":
            events[body["id"]] = body
            return httpx.Response(503)
        events[request.url.path.rsplit("/", 1)[-1]].update(body)
        return httpx.Response(200, json={"htmlLink": "x"})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(google), **kw)
    )
    calendar = GoogleCalendar(GmailClient(GmailCredentials("a", "b", "c", "me@example.com")))
    await calendar.put(
        id="abc123",
        title="Call",
        starts_at=datetime(2027, 1, 6, 6),
        ends_at=datetime(2027, 1, 6, 7),
        location=None,
        description=None,
        guests=[],
    )
    assert list(events) == ["abc123"] and seen == ["POST", "POST", "PATCH"]
