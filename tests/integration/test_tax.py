"""GST and TDS: from a confirmed rate to an approved monthly paper."""

from datetime import date, timedelta

import pytest

from src.config.settings import get_settings
from src.tax import rules
from src.tax.service import daily
from tests.integration.conftest import requires_db
from tests.integration.helpers import approve, ok, refused
from tests.integration.test_banking import account, csv, lines, payable, read
from tests.integration.test_spending import pay
from tests.unit.test_tax_rules import OURS, THEIRS, invoice, portal

pytestmark = [pytest.mark.integration, requires_db]

API = "/api/tax"
#: A day in the month before this one, which is over.
LAST = date.today().replace(day=1) - timedelta(days=10)
MONTH = rules.period_of(LAST)
GST = {"supply": "taxed", "vendor_gstin": THEIRS, "place": "27", "hsn_sac": "8501",
       "taxable": "50000.00", "igst": "9000.00", "credit": "eligible"}  # fmt: skip


async def set_up(finance, **values):
    body = {"legal_name": "Aerora Dynamics Private Limited", "gstin": OURS, "tan": "MUMA12345B"}
    return await ok(finance.put(f"{API}/profile", json=body | values))


async def rate(finance, accountant, code="393(1)-6", percent="10", **values):
    body = {"kind": "tds", "code": code, "description": "Professional fees", "percent": percent,
            "starts_on": "2026-04-01", "source_url": "https://www.incometaxindia.gov.in/"}  # fmt: skip
    item = await ok(finance.post(f"{API}/rates", json=body | values))
    await ok(accountant.post(f"{API}/rates/{item['id']}/confirm"))
    return item


async def owed(finance, founder, number="B-1", **values):
    return await payable(finance, founder, number=number, billed_on=str(LAST),
                         amount="59000.00", tax="9000.00", **values)  # fmt: skip


def details(client, item, **values):
    return client.put(f"{API}/bills/{item['id']}", json=GST | values)


async def paper(client, kind="gst"):
    return await ok(client.post(f"{API}/papers", json={"kind": kind, "period": MONTH}))


def statement(*invoices, **values):
    return portal(*invoices, period=f"{LAST:%m%Y}", **values)


def on_portal(number="B-1", **values):
    return invoice(number, 59000, 9000, f"{LAST:%d-%m-%Y}", **values)


async def test_a_rate_needs_a_source_and_a_second_person(company):
    finance, accountant, founder = (
        await company("finance"), await company("accountant"), await company("founder"),
    )  # fmt: skip
    await set_up(finance)
    item = await owed(finance, founder)
    body = {"kind": "tds", "code": "X", "description": "Fees", "percent": "10",
            "starts_on": "2026-04-01"}  # fmt: skip
    assert (await finance.post(f"{API}/rates", json=body)).status_code == 422
    made = await ok(finance.post(f"{API}/rates", json=body | {"source_url": "https://x.gov.in"}))
    deduct = {"tds": "deduct", "tds_rate_id": made["id"]}
    await refused(details(finance, item, **deduct), "not confirmed yet")
    assert (await finance.post(f"{API}/rates/{made['id']}/confirm")).status_code == 403
    own = await ok(
        founder.post(f"{API}/rates", json=body | {"code": "Y", "source_url": "https://x.gov.in"})
    )
    await refused(founder.post(f"{API}/rates/{own['id']}/confirm"), "second person")
    await ok(accountant.post(f"{API}/rates/{made['id']}/confirm"))
    done = await ok(details(finance, item, **deduct))
    # Worked out on the value without GST.
    assert done["details"]["tds_amount"] == "5000.00"
    assert (await accountant.put(f"{API}/bills/{item['id']}", json=GST)).status_code == 403
    await refused(accountant.post(f"{API}/rates", json=body), "tax.write", 403)


async def test_amounts_that_contradict_are_refused(company):
    finance, founder = await company("finance"), await company("founder")
    await set_up(finance)
    item = await owed(finance, founder)
    for values, why in (
        ({"igst": "0", "cgst": "4500.00", "sgst": "4500.00"}, "Between states"),
        ({"vendor_gstin": THEIRS[:-1] + "9"}, "typing mistake"),
        ({"igst": "8000.00"}, "entered with INR 9,000.00"),
        ({"taxable": "60000.00"}, "more than the bill"),
        ({"credit": "blocked"}, "why the credit is blocked"),
        ({"supply": "not_taxed"}, "no GST amounts"),
        ({"tds": "not_needed"}, "Say why no TDS"),
    ):
        await refused(details(finance, item, **values), why)


async def test_tds_is_kept_back_and_paid_to_the_tax_office(company):
    finance, accountant, founder = (
        await company("finance"), await company("accountant"), await company("founder"),
    )  # fmt: skip
    await set_up(finance)
    used = await rate(finance, accountant)
    item = await owed(finance, founder)
    await ok(details(finance, item, tds="deduct", tds_rate_id=used["id"]))
    await refused(pay(finance, item, "59000.00"), "is TDS and goes to the tax office")
    await ok(pay(finance, item, "54000.00", on=str(LAST)))
    challan = {"period": MONTH, "paid_on": str(date.today()), "tax": "5000.00", "extra": "50.00",
               "challan": "00123", "bsr_code": "0510308", "bank_reference": "TAX998877"}  # fmt: skip
    await refused(
        finance.post(f"{API}/deposits", json=challan | {"tax": "1.00"}), "add up to INR 5,000.00"
    )
    made = await ok(finance.post(f"{API}/deposits", json=challan))
    url = f"/api/spending/bills/{item['id']}"
    done = await ok(finance.get(url))
    assert done["state"] == "paid" and len(done["payments"]) == 2
    tds = next(p for p in done["payments"] if p["paid_to"])
    await refused(
        finance.post(f"{url}/payments/{tds['id']}/undo", json={"reason": "oops"}),
        "Undo its challan",
    )

    # At the bank it is one line, with the late fee.
    bank = await account(finance)
    today = f"{date.today():%d/%m/%Y}"
    kept = await ok(read(finance, bank, csv((today, "CBDT TAX998877", "", 5050, "", 1))))
    assert kept["matched"] == 1
    sheet = (await finance.get(f"{API}/tds-export", params={"on": str(LAST)})).text
    assert "AAGCB7383J" in sheet and "00123" in sheet
    await ok(finance.post(f"{API}/deposits/{made['id']}/undo", json={"reason": "Wrong month"}))
    assert (await ok(finance.get(url)))["state"] == "approved"
    assert len(await lines(finance, state="open")) == 1


async def test_the_portal_fills_in_a_bill_and_finds_what_differs(company):
    finance, founder = await company("finance"), await company("founder")
    await refused(finance.post(f"{API}/portal", content=statement(on_portal())), "GSTIN")
    await set_up(finance)
    item = await owed(finance, founder, number="INV/001")
    file = statement(on_portal("INV-1"), on_portal("INV-2"))
    await refused(finance.post(f"{API}/portal", content=portal(own=THEIRS)), "not to the company")
    report = await ok(finance.post(f"{API}/portal", content=file))
    assert (report["added"], report["suggested"], report["no_bill"]) == (2, 1, 1)
    got = await ok(finance.get(f"{API}/bills/{item['id']}"))
    assert got["details"]["igst"] == "9000.00" and not got["details"]["is_confirmed"]
    assert "portal" in got["details"]["basis"]
    await ok(details(finance, item))
    assert (await ok(finance.post(f"{API}/portal", content=file)))["matched"] == 1

    # The vendor reported another amount since.
    wrong = statement(on_portal("INV-1", items=[{"txval": 50000, "igst": 900}]))
    report = await ok(finance.post(f"{API}/portal", content=wrong))
    assert (report["differs"], report["removed"]) == (1, 1)
    (entry,) = (await ok(finance.get(f"{API}/portal", params={"state": "differs"})))["items"]
    assert "GST is 900.00 on the portal and 9,000.00 here" in entry["note"]


async def test_the_months_gst_paper(company, maker):
    finance, accountant, founder = (
        await company("finance"), await company("accountant"), await company("founder"),
    )  # fmt: skip
    duty = {"requirement": "GST return", "category": "tax", "jurisdiction": "India"}
    duty = await ok(founder.post("/api/compliance/items", json=duty))
    due = {"due_on": str(date.today() + timedelta(days=9)), "period": MONTH}
    await ok(founder.post(f"/api/compliance/items/{duty['id']}/filings", json=due))
    await set_up(finance, gst_obligation_id=duty["id"])
    first, second = await owed(finance, founder), await owed(finance, founder, number="B-2")
    third = await owed(finance, founder, number="B-3")
    for item in (first, second):
        await ok(details(finance, item))
    sale = {"number": "AD-1", "issued_on": str(LAST), "customer": "Acme Steel", "place": "27",
            "taxable": "100000.00", "cgst": "9000.00", "sgst": "9000.00"}  # fmt: skip
    await refused(finance.post(f"{API}/invoices", json=sale | {"place": "29"}), "Between states")
    made = await ok(finance.post(f"{API}/invoices", json=sale))
    await ok(finance.post(f"{API}/portal", content=statement(on_portal())))

    item = await paper(finance)
    held = item["content"]
    assert held["charged"]["cgst"] == "9000.00" and held["credit"]["igst"] == "9000.00"
    assert [b["bill_id"] for b in held["not_reported_yet"]] == [second["id"]]
    assert held["questions"] == ["abc motors pvt ltd, B-3: its tax details are not confirmed"]
    url = f"{API}/papers/{item['id']}"
    request = await ok(finance.post(f"{url}/request-approval"))
    assert "1 open question" in request["summary"]
    await refused(finance.post(f"{url}/close"), "not been approved")
    await approve(accountant, request)
    # Something changed after the approval, so it is asked again.
    await ok(details(finance, third, credit="blocked", credit_reason="Private use"))
    await refused(finance.post(f"{url}/close"), "approved")
    await approve(accountant, await ok(finance.post(f"{url}/request-approval")))
    async with maker() as s:
        counts = await daily(s, get_settings())
        await s.commit()
    assert counts["closed"] == 1
    done = await ok(finance.get(url))
    assert done["state"] == "final" and done["closed_by"].startswith("accountant")
    held = await ok(founder.get(f"/api/compliance/items/{duty['id']}"))
    assert held["evidence"][0]["filename"] == f"gst-{MONTH}.csv"

    # The month is closed now.
    await refused(details(finance, first, credit="undecided"), "is final")
    await refused(finance.post(f"{API}/invoices", json=sale | {"number": "AD-2"}), "is final")
    cancel = finance.post(f"{API}/invoices/{made['id']}/cancel", json={"reason": "Typed wrong"})
    await refused(cancel, "is final")
    assert (await finance.post(f"{url}/reopen", json={"reason": "Late bill"})).status_code == 403
    await ok(accountant.post(f"{url}/reopen", json={"reason": "Late bill"}))
    await ok(details(finance, first, credit="undecided"))


async def test_the_months_tds_paper_and_the_yearly_limit(company):
    finance, accountant, founder = (
        await company("finance"), await company("accountant"), await company("founder"),
    )  # fmt: skip
    await set_up(finance)
    used = await rate(finance, accountant, yearly_limit="60000.00", single_limit="55000.00")
    none = {"tds": "not_needed", "tds_rate_id": used["id"], "tds_reason": "Below the limit"}
    first, second = await owed(finance, founder), await owed(finance, founder, number="B-2")
    await ok(details(finance, first, **none))
    assert (await paper(finance, "tds"))["content"]["questions"][0].endswith("not confirmed")
    await ok(details(finance, second, **none))
    questions = (await paper(finance, "tds"))["content"]["questions"]
    assert len(questions) == 2 and "over the limit of 393(1)-6 for the year" in questions[0]
    await ok(details(finance, second, tds="deduct", tds_rate_id=used["id"]))
    held = (await paper(finance, "tds"))["content"]
    assert held["by_code"] == {"393(1)-6": {"base": "50000.00", "tax": "5000.00"}}
    assert held["deducted"] == "5000.00" and held["deposited"] == "0"


async def test_customers_pay_through_the_bank(company):
    finance = await company("finance")
    await set_up(finance)
    sale = {"number": "AD-9", "issued_on": str(LAST), "customer": "Acme Steel", "place": "29",
            "taxable": "100000.00", "igst": "18000.00"}  # fmt: skip
    item = await ok(finance.post(f"{API}/invoices", json=sale))
    url = f"{API}/invoices/{item['id']}"
    part = {"amount": "50000.00", "withheld": "2000.00", "received_on": str(LAST),
            "bank_reference": "UTR100200"}  # fmt: skip
    await ok(finance.post(f"{url}/receipts", json=part))
    too_much = part | {"amount": "66000.01", "withheld": "0"}
    await refused(finance.post(f"{url}/receipts", json=too_much), "Only INR 66,000.00")
    bank = await account(finance)
    rows = [(f"{LAST:%d/%m/%Y}", "NEFT UTR100200", "", "", 50000, 50000),
            (f"{date.today():%d/%m/%Y}", "ACME STEEL", "", "", 66000, 116000)]  # fmt: skip
    assert (await ok(read(finance, bank, csv(*rows))))["matched"] == 1
    (line,) = await lines(finance, state="open")
    idea = line["suggestions"][0]
    assert idea["kind"] == "sales_invoice" and idea["likely"]
    body = {"kind": idea["kind"], "id": idea["id"]}
    await ok(finance.post(f"/api/banking/lines/{line['id']}/match", json=body))
    assert (await ok(finance.get(f"{API}/invoices", params={"unpaid": True})))["items"] == []
    assert (await ok(finance.get(API)))["waiting"]["customers_owe"] == "0"


async def test_a_vendors_next_bill_is_suggested(company):
    finance, accountant, founder = (
        await company("finance"), await company("accountant"), await company("founder"),
    )  # fmt: skip
    await set_up(finance)
    used = await rate(finance, accountant)
    first, second = await owed(finance, founder), await owed(finance, founder, number="B-2")
    await ok(details(finance, first, tds="deduct", tds_rate_id=used["id"]))
    got = (await ok(finance.get(f"{API}/bills/{second['id']}")))["details"]
    assert (got["taxable"], got["igst"], got["tds"]) == ("50000.00", "9000.00", "deduct")
    assert not got["is_confirmed"] and got["credit"] == "undecided"
    # A suggestion keeps nothing back: only what a person confirmed does.
    await ok(pay(finance, second, "59000.00"))
