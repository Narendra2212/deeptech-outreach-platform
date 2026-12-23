"""A grant from the funder's page to its spent budget. The programme is invented."""

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from src.dashboard.backend.main import settings
from src.database.models import Opportunity
from src.grants.applications import requirements_in, save_discovered
from src.grants.extraction import parse_grant_page
from tests.integration.conftest import requires_db
from tests.integration.helpers import TODAY, approve, ok, refused

pytestmark = [pytest.mark.integration, requires_db]

API = "/api/grants"
CLOSES = date.today() + timedelta(days=40)
PAGE = f"""Test Robotics Challenge
Funding support of up to Rs. 50 lakh for robotics and drones.
Eligibility: 1. The applicant must be incorporated in India. 2. The applicant must be recognised
as a startup.
Technology readiness level: TRL 4 to TRL 7.
Application deadline: {CLOSES:%d %B %Y}
"""


async def found(client):
    body = {
        "name": "Test Robotics Challenge",
        "source_url": "https://funder.example/challenge",
        "text": PAGE,
        "country": "India",
    }
    return await ok(client.post(f"{API}/found", json=body))


async def ready(client):
    """An application with nothing left to do."""
    grant = await found(client)
    item = await ok(client.post(f"{API}/applications", json={"opportunity_id": grant["id"]}))
    url = f"{API}/applications/{item['id']}"
    for condition in item["checklist"]:
        body = {"evidence": "Certificate in the document store"}
        await ok(client.put(f"{url}/requirements/{condition['id']}", json=body))
    lines = [{"category": "Prototype", "amount": "3000000.00"},
             {"category": "Testing", "amount": "1000000.00"}]  # fmt: skip
    await ok(client.put(f"{url}/budget", json={"lines": lines}))
    body = {
        "funder": "Test Funder",
        "amount_requested": "4000000.00",
        "last_verified_on": TODAY,
        "draft": "What we will build, and how success is measured.",
    }
    return url, await ok(client.patch(url, json=body))


async def awarded(company):
    team, founder = await company("fundraising"), await company("founder")
    url, _ = await ready(team)
    await approve(founder, await ok(team.post(f"{url}/request-approval")))
    proof = {"submitted_on": TODAY, "reference": "TRC-1", "acknowledgement": "Portal receipt 1"}
    await ok(team.post(f"{url}/submission", json=proof))
    outcome = {
        "outcome": "awarded",
        "note": "Award letter",
        "amount_awarded": "4000000.00",
        "agreement": "Agreements folder, TRC-1",
    }
    return team, url, await ok(team.post(f"{url}/outcome", json=outcome))


async def test_a_page_is_read_and_its_amount_understood(company):
    team = await company("fundraising")
    grant = await found(team)
    assert float(grant["funding_max"]) == 5_000_000
    assert grant["currency"] == "INR"
    assert grant["deadline"] == str(CLOSES)
    assert (grant["trl_min"], grant["trl_max"]) == (4, 7)
    assert grant["is_verified"] is False
    assert grant["assessment"]["score"] is not None
    listed = await ok(team.get(f"{API}/found"))
    assert [g["id"] for g in listed["items"]] == [grant["id"]]
    # Read again, it is the same grant.
    assert (await found(team))["id"] == grant["id"]


async def test_from_checklist_to_spent_budget(company):
    team, url, item = await awarded(company)
    assert item["state"] == "awarded"
    assert len(item["checklist"]) == 3

    milestone = {"title": "First prototype", "due_on": str(CLOSES), "amount": "2500000.00"}
    item = await ok(team.post(f"{url}/milestones", json=milestone))
    step = f"{url}/milestones/{item['milestones'][0]['id']}"
    received = {"amount": "2500000.00", "received_on": TODAY, "bank_reference": "REF 1"}
    await ok(team.post(f"{step}/received", json=received))
    lines = {b["category"]: b["id"] for b in item["budget"]}
    cost = {
        "budget_line_id": lines["Prototype"],
        "amount": "1000000.00",
        "spent_on": TODAY,
        "document": "PINV-0001",
    }
    item = await ok(team.post(f"{url}/expenses", json=cost))
    use = item["utilisation"]
    assert (use["received"], use["spent"]) == ("2500000.00", "1000000.00")
    assert use["unspent_of_received"] == "1500000.00"
    assert {x["category"]: x["left"] for x in use["lines"]}["Prototype"] == "2000000.00"

    # One bill is charged once, and a line cannot be overspent.
    await refused(team.post(f"{url}/expenses", json=cost), "already charged")
    over = {**cost, "amount": "2000000.01", "document": "PINV-0002"}
    await refused(team.post(f"{url}/expenses", json=over), "2000000.00 left")

    await refused(team.post(f"{url}/close", json={"note": "Accepted"}), "Still to complete")
    done = {"evidence": "Test report 7", "completed_on": TODAY}
    await ok(team.post(f"{step}/complete", json=done))
    assert (await ok(team.post(f"{url}/close", json={"note": "Accepted"})))["state"] == "closed"
    states = (await ok(team.get(f"{API}/summary")))["states"]
    assert states == [
        {
            "state": "closed",
            "currency": "INR",
            "count": 1,
            "requested": "4000000.00",
            "awarded": "4000000.00",
        }
    ]


async def test_it_says_what_is_missing_before_approval(company):
    team = await company("fundraising")
    grant = await found(team)
    item = await ok(team.post(f"{API}/applications", json={"opportunity_id": grant["id"]}))
    url = f"{API}/applications/{item['id']}"
    assert any("3 mandatory conditions" in g for g in item["gaps"])
    await refused(team.post(f"{url}/request-approval"), "Not ready")
    drafted = await ok(team.post(f"{url}/draft"))
    assert "[Not yet shown]" in drafted["draft"]
    assert any("square brackets" in g for g in drafted["gaps"])
    again = {"opportunity_id": grant["id"]}
    await refused(team.post(f"{API}/applications", json=again), "already being made")


async def test_submission_needs_approval_of_what_was_submitted(company):
    team, founder = await company("fundraising"), await company("founder")
    url, _ = await ready(team)
    proof = {"submitted_on": TODAY, "reference": "TRC-1", "acknowledgement": "Portal receipt"}
    await refused(team.post(f"{url}/submission", json=proof), "approved first")
    request = await ok(team.post(f"{url}/request-approval"))
    await refused(team.post(f"{url}/submission", json=proof), "approv")
    await refused(team.patch(url, json={"draft": "Changed"}), "pending approval")
    await approve(founder, request)
    await ok(team.post(f"{url}/reopen"))
    await ok(team.patch(url, json={"draft": "Changed after approval"}))
    await ok(team.post(f"{url}/request-approval"))
    await refused(team.post(f"{url}/submission", json=proof), "approv")


async def test_questions_from_the_funder(company):
    team, founder = await company("fundraising"), await company("founder")
    url, _ = await ready(team)
    await approve(founder, await ok(team.post(f"{url}/request-approval")))
    proof = {"submitted_on": TODAY, "reference": "TRC-1", "acknowledgement": "Portal receipt"}
    await ok(team.post(f"{url}/submission", json=proof))
    asked = await ok(team.post(f"{url}/questions", json={"question": "Which site?"}))
    assert asked["state"] == "clarification"
    assert "Which site?" in str(await ok(team.get("/api/tasks?scope=all")))
    answered = await ok(team.post(f"{url}/answers", json={"answer": "The one in Pune"}))
    assert answered["state"] == "submitted"


async def test_a_verified_record_is_not_overwritten_by_a_crawl(company, maker):
    team = await company("fundraising")
    grant = await found(team)
    async with maker() as s:
        row = await s.scalar(select(Opportunity).where(Opportunity.id == grant["id"]))
        row.is_verified, row.name = True, "Checked name"
        await s.commit()
        again = parse_grant_page(
            name="Crawled name", source_url="https://funder.example/challenge", text=PAGE,
            country="India", known_sectors=[],
        )  # fmt: skip
        assert (await save_discovered(s, [again], settings))["kept"] == 1
        await s.refresh(row)
        assert row.name == "Checked name"


async def test_sales_cannot_see_grants(company):
    sales = await company("sales")
    assert (await sales.get(f"{API}/applications")).status_code == 403


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(a) Must be registered in India\n(b) Must have two years of accounts",
         ["Must be registered in India", "Must have two years of accounts"]),
        ("", []),
        (None, []),
    ],
)  # fmt: skip
def test_conditions_are_split_in_the_funders_words(text, expected):
    assert requirements_in(text) == expected
