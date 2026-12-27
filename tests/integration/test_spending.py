"""From a budget to a paid bill, and what that does to the runway."""

import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from src.compliance.service import date_of
from src.config.constants import CommitmentStatus
from src.database.models import Commitment, FundraisingRound
from src.spending.service import _arrived
from tests.integration.conftest import requires_db
from tests.integration.helpers import TODAY, approve, ok, refused
from tests.integration.test_grants import awarded
from tests.integration.test_projects import SOON, milestone, project

pytestmark = [pytest.mark.integration, requires_db]

API = "/api/spending"


async def budget(client, founder, lines=(("Motors", "100000.00"),), **values):
    body = {"name": "Prototype 1", "lines": [{"category": c, "amount": a} for c, a in lines]}
    item = await ok(client.post(f"{API}/budgets", json=body | values))
    assert item["state"] == "draft" and item["lines"] == []
    await settle(founder)
    return await ok(client.post(f"{API}/budgets/{item['id']}/proposal/apply"))


async def settle(founder):
    for request in (await ok(founder.get("/api/approvals")))["items"]:
        await approve(founder, request)


def order(line_id, price="30000.00", **values):
    return {
        "title": "Motors", "reason": "For the first frame", "vendor": "ABC Motors Pvt. Ltd.",
        "budget_line_id": line_id, "extra_charges": "0",
        "lines": [{"description": "Motor", "quantity": "2", "unit_price": price}],
    } | values  # fmt: skip


async def ordered(client, founder, body):
    item = await ok(client.post(f"{API}/purchases", json=body))
    url = f"{API}/purchases/{item['id']}"
    await approve(founder, await ok(client.post(f"{url}/request-approval")))
    placed = {"ordered_on": TODAY, "reference": f"PO-{item['id']}"}
    return await ok(client.post(f"{url}/ordered", json=placed))


async def bill(client, number="B-1", amount="60000.00", scan=True, **values):
    body = {"vendor": "abc motors pvt ltd", "number": number, "billed_on": TODAY, "amount": amount}
    item = await ok(client.post(f"{API}/bills", json=body | values))
    if scan:
        await ok(attach(client, item, f"scan of {number}"))
    return item


def attach(client, item, text):
    return client.post(
        f"{API}/bills/{item['id']}/files", params={"filename": "bill.pdf"}, content=text.encode()
    )


def pay(client, item, amount="60000.00", reference="UTR1", on=TODAY):
    body = {"amount": amount, "paid_on": on, "bank_reference": reference}
    return client.post(f"{API}/bills/{item['id']}/payments", json=body)


async def line_of(client, budget_id):
    return (await ok(client.get(f"{API}/budgets/{budget_id}")))["lines"][0]


async def test_from_budget_to_paid_bill(company):
    team, finance, founder = (
        await company("engineering"), await company("finance"), await company("founder"),
    )  # fmt: skip
    plan = await project(team)
    step = await milestone(team, plan["id"], planned_cost="80000.00")
    item = await budget(team, founder, project_id=plan["id"])
    line = item["lines"][0]["id"]
    body = order(line, milestone_id=step["id"])
    made = await ok(team.post(f"{API}/purchases", json=body))
    url = f"{API}/purchases/{made['id']}"
    assert (await ok(team.get(url)))["total"] == "60000.00"
    placed = {"ordered_on": TODAY, "reference": "PO-1"}
    await refused(team.post(f"{url}/ordered", json=placed), "Ask for approval first")
    request = await ok(team.post(f"{url}/request-approval"))
    await refused(team.post(f"{url}/ordered", json=placed), "not been approved")
    await refused(team.patch(url, json={"vendor": "Another"}), "Only a draft")
    await approve(finance, request)
    await ok(team.post(f"{url}/ordered", json=placed))
    held = await line_of(team, item["id"])
    assert (held["committed"], held["billed"], held["left"]) == ("60000.00", "0", "40000.00")

    # The bill is spent on what the order was approved for, whoever types it.
    owed = await bill(team, purchase_id=made["id"], scan=False)
    assert owed["charged_to"]["milestone"]["id"] == step["id"]
    ask = f"{API}/bills/{owed['id']}/request-approval"
    await refused(team.post(ask), "Attach the bill")
    await ok(attach(team, owed, "scan"))
    # The approved order covers it, so nobody has to approve the same money twice.
    assert (await ok(team.post(ask)))["approval"] is None
    held = await line_of(team, item["id"])
    assert (held["committed"], held["billed"], held["paid"]) == ("0.00", "60000.00", "0")

    await refused(pay(team, owed), "finance.write", 403)
    await refused(pay(finance, owed, "60000.01"), "still owed")
    await refused(pay(finance, owed, on=str(date.today() + timedelta(days=3))), "in the future")
    part = await ok(pay(finance, owed, "50000.00"))
    assert (part["state"], part["owed"]) == ("approved", "10000.00")
    await refused(pay(finance, owed, "10000.00"), "already recorded")
    assert (await ok(pay(finance, owed, "10000.00", "UTR2")))["state"] == "paid"
    await refused(pay(finance, owed, "1.00", "UTR3"), "is paid")
    cost = (await ok(team.get(f"/api/projects/milestones/{step['id']}")))["cost"]
    assert (cost["billed"], cost["paid"], cost["over"]) == ("60000.00", "60000.00", False)


async def test_budget_holds_and_changes_only_by_approval(company):
    team, founder = await company("engineering"), await company("founder")
    item = await budget(team, founder)
    url, line = f"{API}/budgets/{item['id']}", item["lines"][0]["id"]
    await ordered(team, founder, order(line))
    more = await ok(team.post(f"{API}/purchases", json=order(line, "20000.01")))
    ask = f"{API}/purchases/{more['id']}/request-approval"
    await refused(team.post(ask), "40,000.00 left")

    lines = [{"category": "Motors", "amount": "50000.00"}]
    await refused(team.post(f"{url}/proposal", json={"lines": lines, "reason": "Cut"}), "already")
    lines = [{"category": "motors", "amount": "150000.00"}, {"category": "Frames", "amount": "5"}]
    await refused(team.post(f"{url}/proposal", json={"lines": lines}), "Say why")
    request = await ok(team.post(f"{url}/proposal", json={"lines": lines, "reason": "Prices rose"}))
    await refused(team.post(f"{url}/proposal/apply"), "not been approved")
    # Until then the agreed amounts hold.
    await refused(team.post(ask), "40,000.00 left")
    await approve(founder, request)
    changed = await ok(team.post(f"{url}/proposal/apply"))
    assert [x["planned"] for x in changed["lines"]] == ["150000.00", "5.00"]
    assert changed["lines"][0]["id"] == line
    await ok(team.post(ask))


async def test_two_orders_cannot_take_the_last_of_a_budget(company):
    team, founder = await company("engineering"), await company("founder")
    line = (await budget(team, founder))["lines"][0]["id"]
    urls = []
    for _ in range(2):
        item = await ok(team.post(f"{API}/purchases", json=order(line)))
        urls.append(f"{API}/purchases/{item['id']}")
        await approve(founder, await ok(team.post(f"{urls[-1]}/request-approval")))
    placed = {"ordered_on": TODAY, "reference": "PO"}
    replies = await asyncio.gather(*(team.post(f"{u}/ordered", json=placed) for u in urls))
    assert sorted(r.status_code for r in replies) == [200, 409]


async def test_a_bill_outside_its_order_needs_approval_and_cannot_repeat(company):
    team, finance, founder = (
        await company("procurement"), await company("finance"), await company("founder"),
    )  # fmt: skip
    line = (await budget(team, founder))["lines"][0]["id"]
    made = await ordered(team, founder, order(line))
    over = await bill(team, amount="60000.01", purchase_id=made["id"])
    request = (await ok(team.post(f"{API}/bills/{over['id']}/request-approval")))["approval"]
    assert "more than its order allows" in request["summary"]
    await refused(pay(finance, over, "60000.01"), "not been approved")

    again = {"vendor": "ABC MOTORS PVT LTD", "number": "b-1", "billed_on": TODAY, "amount": "5"}
    await refused(team.post(f"{API}/bills", json=again), "already recorded")
    other = await bill(team, "B-2", "5.00", scan=False, budget_line_id=line)
    await refused(attach(team, other, "scan of B-1"), "same bill twice")
    wrong = again | {"vendor": "Someone else", "purchase_id": made["id"]}
    await refused(team.post(f"{API}/bills", json=wrong), "The purchase is from")

    # Changing the amount after approval takes the approval away.
    await approve(founder, request)
    await ok(team.patch(f"{API}/bills/{over['id']}", json={"amount": "60000.02"}))
    await refused(pay(finance, over, "60000.02"), "not been approved")
    await ok(team.post(f"{API}/bills/{over['id']}/void", json={"reason": "Wrong bill"}))
    assert (await line_of(team, 1))["committed"] == "60000.00"
    await ok(team.post(f"{API}/bills", json=again))


async def test_a_paid_bill_reaches_the_grant_once(company):
    fundraising, url, grant = await awarded(company)
    team, finance, founder = (
        await company("engineering"), await company("finance"), await company("founder"),
    )  # fmt: skip
    line = next(b["id"] for b in grant["budget"] if b["category"] == "Prototype")
    body = order(None, "1600000.00", grant_line_id=line)
    big = await ok(team.post(f"{API}/purchases", json=body))
    await refused(team.post(f"{API}/purchases/{big['id']}/request-approval"), "on the grant has")
    made = await ordered(team, founder, order(None, grant_line_id=line))
    owed = await bill(team, purchase_id=made["id"])
    await ok(team.post(f"{API}/bills/{owed['id']}/request-approval"))
    assert (await ok(fundraising.get(url)))["expenses"] == []
    done = await ok(pay(finance, owed))
    assert done["grant_expense_id"] and done["grant_problem"] is None
    charged = (await ok(fundraising.get(url)))["expenses"]
    assert [e["amount"] for e in charged] == ["60000.00"]
    await refused(finance.post(f"{API}/bills/{owed['id']}/charge-to-grant"), "already")
    undo = f"{API}/bills/{owed['id']}/payments/{done['payments'][0]['id']}/undo"
    await refused(finance.post(undo, json={"reason": "Mistake"}), "payments stand")
    shown = (await ok(team.get(f"{API}/budgets")))["grants"][0]["lines"]
    assert next(x for x in shown if x["id"] == line)["left"] == "2940000.00"

    # The grant's own rules still hold; a payment that was made stays recorded.
    rest = {"budget_line_id": line, "amount": "2940000.00", "spent_on": TODAY, "document": "X-1"}
    await ok(fundraising.post(f"{url}/expenses", json=rest))
    late = await bill(team, "B-9", "10.00", grant_line_id=line)
    request = (await ok(team.post(f"{API}/bills/{late['id']}/request-approval")))["approval"]
    await approve(founder, request)
    stuck = await ok(pay(finance, late, "10.00"))
    assert stuck["state"] == "paid" and "left" in stuck["grant_problem"]


async def test_an_early_morning_payment_belongs_to_the_company_day(maker):
    """22:00 UTC is already the next morning in India, so the balance does not hold it yet."""
    async with maker() as s:
        round_ = FundraisingRound(name="Seed", stage="seed")
        s.add(round_)
        await s.flush()
        for hour, amount in ((17, "100.00"), (22, "7.00")):
            s.add(
                Commitment(
                    round_id=round_.id, investor_name="Fund", amount=Decimal(amount),
                    status=CommitmentStatus.WIRED, wired_at=datetime(2026, 5, 4, hour),
                )
            )  # fmt: skip
        await s.commit()
        assert await _arrived(s, "INR", date(2026, 5, 4)) == Decimal("7.00")
        assert await _arrived(s, "INR", date(2026, 5, 5)) == 0
    assert [str(date_of(datetime(2026, 5, 4, h))) for h in (17, 22)] == ["2026-05-04", "2026-05-05"]


async def test_the_runway_follows_every_record(company):
    team, finance, founder = (
        await company("engineering"), await company("finance"), await company("founder"),
    )  # fmt: skip
    assert (await ok(finance.get(f"{API}/outlook")))["currencies"] == []
    yesterday = str(date.today() - timedelta(days=1))
    balance = {"on": yesterday, "amount": "300000.00", "source": "Bank statement"}
    await ok(finance.post(f"{API}/balances", json=balance))

    async def now():
        return (await ok(finance.get(f"{API}/outlook")))["currencies"][0]

    assert (await now())["runway_months"] is None
    monthly = {"name": "Salaries", "amount": "50000.00", "starts_on": TODAY[:8] + "01"}
    cost = await ok(finance.post(f"{API}/monthly-costs", json=monthly))
    before = await now()
    assert before["runs_out"] is not None

    line = (await budget(team, founder))["lines"][0]["id"]
    made = await ordered(team, founder, order(line))
    placed = await now()
    assert float(placed["runway_months"]) < float(before["runway_months"])
    owed = await bill(team, purchase_id=made["id"])
    # Billing and paying move the same money along. They do not count it again.
    assert (await now())["runway_months"] == placed["runway_months"]
    await ok(team.post(f"{API}/bills/{owed['id']}/request-approval"))
    await ok(pay(finance, owed))
    paid = await now()
    assert (paid["cash"], paid["runway_months"]) == ("240000.00", placed["runway_months"])

    # A planned milestone counts, for the part not ordered yet.
    plan = await project(team)
    await milestone(team, plan["id"], planned_cost="100000.00")
    assert float((await now())["runway_months"]) < float(paid["runway_months"])

    # Salaries are for finance alone.
    salary = await bill(finance, "SAL-1", "50000.00", recurring_id=cost["id"])
    await refused(team.get(f"{API}/bills/{salary['id']}"), "No bill", 404)
    assert "SAL-1" not in (await team.get(f"{API}/bills")).text
    assert (await ok(team.get("/api/search", params={"q": "SAL-1"})))["items"] == []
    for path in ("outlook", "balances", "monthly-costs"):
        await refused(team.get(f"{API}/{path}"), "finance.read", 403)
    tiles = {t["label"] for t in (await ok(finance.get("/api/overview")))["tiles"]}
    assert {"Money lasts", "Cash, INR", "Bills to pay in 14 days"} <= tiles


async def test_private_budgets_stay_private(company):
    team, finance, founder = (
        await company("engineering"), await company("finance"), await company("founder"),
    )  # fmt: skip
    lines = [{"category": "Salaries", "amount": "900000"}]
    body = {"name": "People", "confidential": True, "lines": lines}
    await refused(team.post(f"{API}/budgets", json=body), "finance.write", 403)
    item = await budget(finance, founder, (("Salaries", "900000"),), name="People",
                        confidential=True)  # fmt: skip
    line = item["lines"][0]["id"]
    await refused(team.get(f"{API}/budgets/{item['id']}"), "No budget", 404)
    assert (await ok(team.get(f"{API}/budgets")))["budgets"] == []
    await refused(team.post(f"{API}/purchases", json=order(line)), "category that exists")
    step = await milestone(team, (await project(team))["id"])
    await refused(
        finance.post(f"{API}/purchases", json=order(line, milestone_id=step["id"])), "confidential"
    )


async def test_the_accountant_gets_a_safe_spreadsheet(company):
    finance, accountant = await company("finance"), await company("accountant")
    await bill(finance, "=1+1", "10.00", vendor="@evil", note="x")
    period = {"start": TODAY, "end": SOON}
    reply = await accountant.get(f"{API}/bills/export", params=period)
    assert reply.status_code == 200
    assert "'@evil" in reply.text and "'=1+1" in reply.text
    await refused(accountant.post(f"{API}/bills", json={}), "spending.write", 403)


async def test_a_closed_order_frees_its_money(company):
    team, founder = await company("engineering"), await company("founder")
    item = await budget(team, founder)
    made = await ordered(team, founder, order(item["lines"][0]["id"]))
    url = f"{API}/purchases/{made['id']}"
    await refused(
        founder.post(f"{API}/budgets/{item['id']}/close", json={"reason": "Done"}), "still open"
    )
    await ok(team.post(f"{url}/received", json={"received_on": TODAY, "note": "Two motors"}))
    await refused(team.post(f"{url}/end", json={"reason": "Done"}), "Record its bill")
    await bill(team, amount="40000.00", purchase_id=made["id"])
    closed = await ok(team.post(f"{url}/end", json={"reason": "One was returned"}))
    assert closed["state"] == "closed"
    held = await line_of(team, item["id"])
    assert (held["committed"], held["left"]) == ("0", "60000.00")
    await ok(founder.post(f"{API}/budgets/{item['id']}/close", json={"reason": "Done"}))
