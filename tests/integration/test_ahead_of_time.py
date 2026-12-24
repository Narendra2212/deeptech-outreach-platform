"""Work done ahead of time: papers, notices, forecasts and forms filled in."""

import io
from datetime import UTC, date, datetime, timedelta

import pytest
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import update

from src.config.settings import get_settings
from src.core.models import ApprovalRequest
from src.crm.watch import morning_brief, watch
from src.database.models import InvestorMeeting
from src.database.types import utcnow
from src.prepared.service import last_month, prepare
from src.prepared.writers import KINDS
from tests.integration.conftest import requires_db
from tests.integration.helpers import ok, refused
from tests.integration.test_compliance import user_id
from tests.integration.test_grants import awarded
from tests.integration.test_projects import finish, milestone, project
from tests.integration.test_sales import make_opportunity
from tests.integration.test_spending import bill, budget

pytestmark = [pytest.mark.integration, requires_db]

P = "/api/papers"
ON = date.today()


def pdf(*lines):
    out = io.BytesIO()
    canvas = Canvas(out)
    for n, line in enumerate(lines):
        canvas.drawString(40, 800 - 16 * n, line)
    canvas.save()
    return out.getvalue()


async def run(maker, what, **values):
    async with maker() as s:
        counts = await what(s, get_settings(), **values)
        await s.commit()
        return counts


async def notices(client):
    return [n["message"] for n in (await ok(client.get("/api/notifications")))["items"]]


# -- papers --------------------------------------------------------------------------


async def test_papers_are_written_once_and_an_edited_one_is_left_alone(company, maker):
    team, _, _ = await awarded(company)
    counts = await run(maker, prepare)
    assert counts["new"] >= 5
    again = await run(maker, prepare)
    assert again["new"] == 0 and again["refreshed"] == counts["new"]

    listed = (await ok(team.get(P)))["items"]
    # Fundraising may read finances and projects, and no sales or marketing.
    assert {"grant_use", "finance_pack", "project_review"} <= {p["kind"] for p in listed}
    assert not {"sales_review", "marketing_review"} & {p["kind"] for p in listed}
    grant = next(p for p in listed if p["kind"] == "grant_use")
    full = await ok(team.get(f"{P}/{grant['id']}"))
    assert "| Sanctioned | INR 4,000,000.00 |" in full["body"]
    assert any("own format" in g for g in full["gaps"])

    body = full["body"] + "\nOne more line"
    edited = await ok(team.patch(f"{P}/{grant['id']}", json={"body": body}))
    assert edited["state"] == "edited"
    assert (await run(maker, prepare))["kept"] == 1
    assert (await ok(team.get(f"{P}/{grant['id']}")))["body"] == body

    # Reading the finances is not writing about them.
    pack = next(p for p in listed if p["kind"] == "finance_pack")
    assert (await team.patch(f"{P}/{pack['id']}", json={"body": "x"})).status_code == 403
    sales = await company("sales")
    assert (await sales.get(f"{P}/{pack['id']}")).status_code == 404
    assert (await sales.post(f"{P}/prepare/finance_pack")).status_code == 404


async def test_the_investor_update_says_only_what_was_cleared(company, maker):
    team, checker = await company("project_manager"), await company("founder")
    money = await company("fundraising")
    round_ = {"name": "Seed", "stage": "seed", "currency": "INR", "target_amount": "100.00"}
    await ok(money.post("/api/fundraising/rounds", json=round_))
    at = "/api/fundraising/rounds"
    (made,) = (await ok(money.get(at)))["items"]
    await ok(money.post(f"{at}/{made['id']}/status", json={"status": "active"}))
    plan = await project(team)
    done = [await milestone(team, plan["id"], title=t) for t in ("Cleared one", "Private one")]
    for item in done:
        await finish(team, checker, item)
    end = last_month(ON).end
    async with maker() as s:
        from src.projects.models import Milestone

        await s.execute(update(Milestone).values(completed_on=end))
        await s.commit()
    note = {"note": "It hovered for eleven minutes"}
    await ok(checker.put(f"/api/projects/milestones/{done[0]['id']}/investor-note", json=note))
    await run(maker, prepare, only="investor_update")
    (paper,) = (await ok(money.get(P, params={"kind": "investor_update"})))["items"]
    text = (await ok(money.get(f"{P}/{paper['id']}")))["body"]
    assert "It hovered for eleven minutes" in text and "Private one" not in text
    url = f"{P}/{paper['id']}"
    await refused(money.patch(url, json={"state": "used"}), "[Write")
    whole = {"body": "# Update\nAll written.", "state": "used"}
    assert (await ok(money.patch(url, json=whole)))["state"] == "used"
    await refused(money.patch(url, json={"body": "Later"}), "already used")


async def test_every_paper_can_be_written_with_nothing_recorded(company, maker):
    founder = await company("founder")
    await run(maker, prepare)
    kinds = {p["kind"] for p in (await ok(founder.get(P)))["items"]}
    assert kinds == {"finance_pack", "sales_review", "marketing_review", "project_review"}
    for kind in KINDS:
        await ok(founder.post(f"{P}/prepare/{kind}"))


# -- notices -------------------------------------------------------------------------


async def test_a_budget_nearly_used_is_told_once(company, maker):
    finance, founder = await company("finance"), await company("founder")
    plan = await budget(finance, founder)
    private = await budget(finance, founder, name="Salaries", confidential=True)
    buyer = await company("procurement")
    for n, item in enumerate((plan, private)):
        await bill(finance, number=f"N-{n}", amount="85000.00",
                   budget_line_id=item["lines"][0]["id"])  # fmt: skip
    counts = await run(maker, watch)
    assert counts["budgets"] >= 3
    assert (await run(maker, watch)).get("budgets", 0) == 0
    seen = await notices(buyer)
    assert any("Prototype 1: Motors has used 85%" in m for m in seen)
    assert not any("Salaries" in m for m in seen)


async def test_a_missing_monthly_bill_is_asked_about(company, maker):
    finance = await company("finance")
    cost = {"name": "Rent", "amount": "20000.00", "starts_on": str(last_month(ON).start)}
    await ok(finance.post("/api/spending/monthly-costs", json=cost))
    early = datetime.combine(ON.replace(day=3), datetime.min.time()) + timedelta(hours=6)
    assert "missing_bills" not in await run(maker, watch, now=early)
    late = early.replace(day=8)
    assert (await run(maker, watch, now=late))["missing_bills"] == 1
    assert any("No bill for Rent" in m for m in await notices(finance))


async def test_a_waiting_decision_is_said_again(company, maker):
    finance, founder = await company("finance"), await company("founder")
    body = {"name": "Prototype 1", "lines": [{"category": "Motors", "amount": "100.00"}]}
    await ok(finance.post("/api/spending/budgets", json=body))
    assert "approvals" not in await run(maker, watch)
    async with maker() as s:
        await s.execute(update(ApprovalRequest).values(created_at=utcnow() - timedelta(days=6)))
        await s.commit()
    counts = await run(maker, watch)
    assert counts["approvals"] >= 1 and counts["askers"] == 1
    assert any("Still waiting for a decision after 6 days" in m for m in await notices(founder))
    assert any("No decision yet after 6 days" in m for m in await notices(finance))
    assert (await run(maker, watch))["approvals"] == 0
    # The brief counts it for the one who can decide, not for the one who asked.
    await run(maker, morning_brief)
    assert "Today: 1 decision waiting" in await notices(founder)
    assert not any(m.startswith("Today") for m in await notices(finance))


async def test_a_meeting_with_no_outcome_becomes_a_task(company, maker):
    sales = await company("sales")
    _, deal = await make_opportunity(sales)
    start = datetime.now(UTC) + timedelta(days=1)
    body = {"opportunity_id": deal["id"], "title": "First call", "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(hours=1)).isoformat()}  # fmt: skip
    meeting = await ok(sales.post("/api/meetings", json=body))
    assert "meetings" not in await run(maker, watch)
    async with maker() as s:
        past = utcnow() - timedelta(hours=5)
        await s.execute(
            update(InvestorMeeting).values(starts_at=past, ends_at=past + timedelta(hours=1))
        )
        await s.commit()
    assert (await run(maker, watch))["meetings"] == 1
    assert "meetings" not in {k for k, v in (await run(maker, watch)).items() if v}

    notes = {"notes": "They want a visit.\nAction: send the site form by tomorrow"}
    url = f"/api/meetings/{meeting['id']}"
    await ok(sales.patch(url, json=notes))
    (found,) = (await ok(sales.get(f"{url}/promises")))["items"]
    assert found["what"] == "Send the site form" and found["due_on"]


# -- plans ---------------------------------------------------------------------------


async def test_a_ready_plan_and_its_forecast(company):
    team = await company("project_manager")
    item = await project(team)
    url = f"/api/projects/{item['id']}"
    plans = (await ok(team.get("/api/projects/choices")))["plans"]
    assert {"key": "prototype", "name": "Build and show a prototype"} in plans
    begun = {"template": "prototype", "starts_on": str(ON - timedelta(days=30))}
    await ok(team.post(f"{url}/plan", json=begun))
    await refused(team.post(f"{url}/plan", json=begun), "already has milestones")
    await refused(team.post(f"{url}/plan", json=begun | {"template": "x"}), "No plan", 404)

    seen = await ok(team.get(f"{url}/forecast"))
    # Begun 30 days ago and the first two steps are still open.
    assert seen["ready_on"] > seen["planned_on"]
    assert seen["deciding"][0]["title"] == "Goals and limits agreed"
    wrong = {"moves": [{"id": m["id"], "to": str(ON)} for m in seen["moves"]]}
    await refused(team.post(f"{url}/forecast", json=wrong), "plan changed")
    moves = {"moves": [{"id": m["id"], "to": m["to"]} for m in seen["moves"]]}
    await ok(team.post(f"{url}/forecast", json=moves))
    after = await ok(team.get(f"{url}/forecast"))
    assert after["moves"] == [] and after["planned_on"] == seen["ready_on"]
    assert (await (await company("sales")).post(f"{url}/forecast", json=moves)).status_code == 403


# -- forms filled in from files --------------------------------------------------------


async def test_a_bill_is_read_and_nothing_is_saved(company):
    finance = await company("finance")
    old = await bill(finance)
    scan = pdf("Tax Invoice", "ABC Motors Pvt Ltd", "Invoice No: AM/481",
               "Invoice Date: 05/12/2026", "Grand Total Rs. 35,400.00")  # fmt: skip
    seen = await ok(finance.post("/api/spending/bills/read", content=scan))
    assert seen["found"]["amount"] == {"value": "35400.00", "from": "Grand Total Rs. 35,400.00"}
    assert seen["found"]["number"]["value"] == "AM/481"
    assert seen["vendor_as_before"] == old["vendor"]
    assert (await ok(finance.get("/api/spending/bills")))["total"] == 1
    await refused(finance.post("/api/spending/bills/read", content=b"scan"), "not a PDF")


async def test_a_document_gives_its_dates(company):
    founder = await company("founder")
    paper = {"title": "Lease", "kind": "contract", "owner_id": await user_id(founder)}
    made = await ok(founder.post("/api/documents", json=paper))
    url = f"/api/documents/{made['id']}/versions"
    file = pdf("This lease is effective from 1 April 2026.", "It is valid until 31 March 2027.")
    await ok(founder.post(url, params={"filename": "l.pdf", "note": "First"}, content=file))
    found = (await ok(founder.get(f"{url}/1/dates")))["found"]
    assert found["starts_on"]["value"] == "2026-04-01"
    assert found["expires_on"]["value"] == "2027-03-31"
    assert (await ok(founder.get(f"/api/documents/{made['id']}")))["expires_on"] is None


async def test_administrators_hear_when_backups_stop(company, maker, tmp_path):
    founder = await company("founder")
    sales = await company("sales")
    status = tmp_path / "status.json"
    settings = get_settings().model_copy(
        update={"app_env": "production", "backup_status_file": str(status)}
    )

    async def told(now):
        async with maker() as session:
            counts = await watch(session, settings, now=now)
            await session.commit()
        return counts.get("backups", 0)

    now = utcnow()
    assert await told(now) == 1  # none has ever been made
    assert await told(now) == 0  # once a day
    status.write_text(f'{{"last_ok": "{now:%Y-%m-%dT%H:%M:%SZ}", "bytes": 1}}')
    assert await told(now + timedelta(hours=25)) == 0
    assert await told(now + timedelta(hours=49)) == 1
    status.write_text("not a report")
    assert await told(now + timedelta(days=5)) == 1
    for who, sees in ((founder, True), (sales, False)):
        notes = await ok(who.get("/api/notifications"))
        assert ("backup" in str(notes)) is sees
