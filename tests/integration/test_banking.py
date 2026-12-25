"""From a bank statement to matched payments, receipts and a current cash balance."""

import json
from datetime import timedelta
from decimal import Decimal

import pytest

from src.banking.models import BankAccount
from src.banking.service import run
from src.banking.statements import Line
from src.compliance.service import today
from src.config.settings import get_settings
from tests.integration.conftest import requires_db
from tests.integration.helpers import TODAY, ok, refused
from tests.integration.test_grants import awarded
from tests.integration.test_spending import bill, pay, settle

pytestmark = [pytest.mark.integration, requires_db]

API = "/api/banking"
ON = today()


def day(back):
    return ON - timedelta(days=back)


def csv(*rows):
    head = "Date,Narration,Ref No,Debit,Credit,Balance\n"
    return (head + "".join(",".join(map(str, r)) + "\n" for r in rows)).encode()


def row(back, text, amount, balance, ref=""):
    out, came = (-amount, "") if amount < 0 else ("", amount)
    return (f"{day(back):%d/%m/%Y}", text, ref, out, came, balance)


async def account(client, **values):
    body = {"name": "Current account", "bank": "HDFC Bank", "last_digits": "1234"} | values
    return await ok(client.post(f"{API}/accounts", json=body))


def read(client, item, content, keep=True):
    return client.post(
        f"{API}/accounts/{item['id']}/statements",
        params={"filename": "s.csv", "keep": str(keep).lower()}, content=content,
    )  # fmt: skip


async def lines(client, **params):
    return (await ok(client.get(f"{API}/lines", params=params)))["items"]


async def payable(client, founder, **values):
    """A bill that is approved and not paid."""
    item = await bill(client, **values)
    await ok(client.post(f"/api/spending/bills/{item['id']}/request-approval"))
    await settle(founder)
    return item


async def test_a_statement_is_read_matched_and_becomes_the_cash_balance(company):
    finance, founder = await company("finance"), await company("founder")
    paid = await payable(finance, founder, number="B-1")
    await ok(pay(finance, paid, reference="N5200123", on=str(day(3))))
    item = await account(finance)
    first = csv(
        row(4, "Opening transfer", 500000, 500000),
        row(3, "NEFT DR N5200123 ABC", -60000, 440000),
        row(2, "Bank charge GST", -118, 439882),
    )
    seen = await ok(read(finance, item, first, keep=False))
    assert (seen["added"], seen["known"], seen["money_out"]) == (3, 0, "60118.00")
    assert await lines(finance) == []

    kept = await ok(read(finance, item, first))
    assert (kept["matched"], kept["open"], kept["cash_recorded"]) == (1, 2, "439882.00")
    (cash,) = (await ok(finance.get("/api/spending/outlook")))["currencies"]
    assert cash["cash"] == "439882.00" and cash["balance"]["source"] == "Bank statements"
    (match,) = await lines(finance, state="matched")
    assert match["record_kind"] == "bill_payment" and match["amount"] == "-60000.00"

    # The next statement repeats some lines. They are not taken twice.
    more = first + b",".join(str(x).encode() for x in row(1, "Card", -882, 439000)) + b"\n"
    again = await ok(read(finance, item, more))
    assert (again["added"], again["known"], again["problem"]) == (1, 3, None)
    gap = await ok(read(finance, item, csv(row(0, "Later", -1, 100)), keep=False))
    assert "missing" in gap["problem"]


async def test_a_balance_a_person_typed_is_kept(company):
    finance = await company("finance")
    typed = {
        "on": str(day(1)),
        "currency": "INR",
        "amount": "900.00",
        "source": "All banks and cash",
    }
    await ok(finance.post("/api/spending/balances", json=typed))
    item = await account(finance)
    kept = await ok(read(finance, item, csv(row(1, "In", 800, 800))))
    assert kept["cash_recorded"] is None


async def test_two_accounts_make_one_balance(company):
    finance = await company("finance")
    one, two = await account(finance), await account(finance, name="Savings", last_digits="9999")
    first = await ok(read(finance, one, csv(row(3, "In", 100, 100), row(1, "In", 50, 150))))
    assert first["cash_recorded"] is None
    second = await ok(read(finance, two, csv(row(2, "In", 1000, 1000))))
    # Both are known up to two days ago. Later lines count when both statements reach them.
    assert second["cash_recorded"] == "1100.00"


async def test_a_line_pays_an_approved_bill_or_a_bill_is_proposed(company):
    finance, founder = await company("finance"), await company("founder")
    item = await account(finance)
    owed = await payable(finance, founder, number="B-7")
    await ok(read(finance, item, csv(row(1, "UPI ABC MOTORS", -60000, 1000))))
    (line,) = await lines(finance, state="open")
    (idea,) = line["suggestions"]
    assert idea["kind"] == "bill" and idea["likely"] and not idea["recorded"]
    wrong = {"kind": "bill", "id": 999}
    await refused(finance.post(f"{API}/lines/{line['id']}/match", json=wrong), "does not fit")
    done = await ok(
        finance.post(f"{API}/lines/{line['id']}/match", json={"kind": "bill", "id": owed["id"]})
    )
    assert done["state"] == "matched"
    after = await ok(finance.get(f"/api/spending/bills/{owed['id']}"))
    assert after["state"] == "paid" and after["payments"][0]["paid_on"] == str(day(1))
    # Undoing the payment opens the line again.
    url = f"/api/spending/bills/{owed['id']}/payments/{after['payments'][0]['id']}/undo"
    await ok(finance.post(url, json={"reason": "Wrong bill"}))
    assert [x["id"] for x in await lines(finance, state="open")] == [line["id"]]

    # With the account's permission, the certain ones are recorded by themselves.
    await ok(finance.patch(f"{API}/accounts/{item['id']}", json={"records_payments": True}))
    kept = await ok(read(finance, item, csv(row(0, "Coffee", -10, 990))))
    assert (kept["paid"], kept["open"]) == (1, 1)
    assert (await ok(finance.get(f"/api/spending/bills/{owed['id']}")))["state"] == "paid"


async def test_a_bill_that_is_not_approved_is_never_paid(company):
    finance = await company("finance")
    item = await account(finance, records_payments=True)
    owed = await bill(finance)
    kept = await ok(read(finance, item, csv(row(1, "ABC MOTORS", -60000, 1))))
    assert kept["paid"] == 0
    assert (await lines(finance))[0]["suggestions"] == []
    assert (await ok(finance.get(f"/api/spending/bills/{owed['id']}")))["state"] == "recorded"


async def test_money_received_needs_a_person_with_the_right(company):
    finance, founder = await company("finance"), await company("founder")
    _, grant, _ = await awarded(company)
    step = {"title": "First instalment", "due_on": TODAY, "amount": "250000.00"}
    await ok(founder.post(f"{grant}/milestones", json=step))
    item = await account(finance, records_payments=True)
    await ok(read(finance, item, csv(row(1, "NEFT CR DST", 250000, 250000))))
    (line,) = await lines(finance)
    idea = line["suggestions"][0]
    assert line["state"] == "open" and idea["kind"] == "grant_milestone"
    body = {"kind": idea["kind"], "id": idea["id"]}
    await refused(finance.post(f"{API}/lines/{line['id']}/match", json=body), "fundraising", 403)
    done = await ok(founder.post(f"{API}/lines/{line['id']}/match", json=body))
    assert done["record_kind"] == "grant_instalment"
    after = await ok(founder.get(grant))
    assert any(m["received_amount"] == "250000.00" for m in after["milestones"])


async def test_a_rule_explains_lines_from_now_on(company):
    finance = await company("finance")
    item = await account(finance)
    await ok(read(finance, item, csv(row(2, "SMS charges Q3", -20, 980), row(1, "Other", -5, 975))))
    rule = {"contains": "sms charge", "direction": "out", "meaning": "bank_charge"}
    made = await ok(finance.post(f"{API}/rules", json=rule))
    assert made["explained"] == 1
    await refused(finance.post(f"{API}/rules", json=rule), "already")
    await refused(finance.post(f"{API}/rules", json=rule | {"contains": "a b"}), "at least four")
    kept = await ok(read(finance, item, csv(row(0, "SMS CHARGES Q4", -20, 955))))
    assert kept["explained"] == 1
    (line,) = await lines(finance, state="open")
    url = f"{API}/lines/{line['id']}"
    await ok(finance.post(f"{url}/explain", json={"meaning": "refund", "note": "Taxi"}))
    await ok(finance.post(f"{url}/reopen", json={"reason": "Not a refund"}))
    waiting = await ok(finance.get("/api/tasks/next"))
    assert any(a["kind"] == "bank" for a in waiting["items"])


async def test_the_feed_fills_its_account_and_reads_a_line_once(company, maker):
    finance = await company("finance")
    item = await account(finance, is_fed=True)
    await refused(
        finance.post(
            f"{API}/accounts",
            json={"name": "B", "bank": "B", "last_digits": "1111", "is_fed": True},
        ),
        "one account",
    )

    class Feed:
        asked = []

        async def lines(self, since, until):
            self.asked.append((since, until))
            return [Line(ON, Decimal("5000.00"), "In", "UTR900100", Decimal("5000.00"), "txn_1")]

    for added in (1, 0):
        async with maker() as s:
            counts = await run(s, get_settings(), Feed())
        assert counts["added"] == added
    async with maker() as s:
        assert (await s.get(BankAccount, item["id"])).covered_to == ON
    await refused(read(finance, item, csv(row(0, "In", 5000, 5000))), "already covers")
    (cash,) = (await ok(finance.get("/api/spending/outlook")))["currencies"]
    assert cash["cash"] == "5000.00"


async def test_who_may_see_the_bank(company):
    finance, team, accountant = (
        await company("finance"), await company("engineering"), await company("accountant"),
    )  # fmt: skip
    item = await account(finance)
    assert (await team.get(f"{API}/lines")).status_code == 403
    assert (await accountant.get(f"{API}/lines")).status_code == 200
    assert (await read(accountant, item, csv())).status_code == 403
    long = {"name": "X", "bank": "Y", "last_digits": "123456789012"}
    assert (await finance.post(f"{API}/accounts", json=long)).status_code == 422
    assert "password" not in json.dumps(await ok(finance.get(f"{API}/accounts")))
