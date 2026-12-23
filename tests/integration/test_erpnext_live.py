"""Order to cash and purchase to pay, against a running ERPNext.

Opt-in, because ERPNext is a separate service: start it with
``docker/docker-compose.erp.yml``, prepare it with ``scripts/setup_erpnext.py``
and set ERP_TEST_URL, ERP_TEST_KEY and ERP_TEST_SECRET. Use a throwaway site;
these tests submit documents and do not clean up after themselves.
"""

import asyncio
import os
import uuid
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from src.dashboard.backend.main import settings as app_settings
from src.erp.client import ErpClient, ErpUnavailableError
from src.reports.models import WeeklyReport
from tests.integration.conftest import requires_db
from tests.integration.test_sales import approve, make_opportunity, make_quote, ok, refused

URL = os.environ.get("ERP_TEST_URL")
COMPANY = "Aerora Dynamics Private Limited"

pytestmark = [
    pytest.mark.integration,
    requires_db,
    pytest.mark.skipif(not URL, reason="Set ERP_TEST_URL, _KEY and _SECRET to test ERPNext"),
]

TODAY = str(date.today())
SOON = str(date.today() + timedelta(days=20))


@pytest.fixture
async def erp(monkeypatch):
    monkeypatch.setattr(app_settings, "erp_base_url", URL)
    monkeypatch.setattr(app_settings, "erp_api_key", os.environ["ERP_TEST_KEY"])
    monkeypatch.setattr(app_settings, "erp_api_secret", os.environ["ERP_TEST_SECRET"])
    async with ErpClient.from_settings(app_settings) as client:
        yield client


async def confirmed_order(company, tag, **product):
    """An accepted quotation with its purchase order, confirmed."""
    sales, manager = await company("sales"), await company("sales_manager")
    _, deal = await make_opportunity(sales)
    _, quote = await make_quote(sales, manager, deal, sku=f"DR-{tag}", **product)
    url = f"/api/sales/documents/{quote['id']}"
    await approve(manager, await ok(sales.post(f"{url}/request-issue")))
    await ok(sales.post(f"{url}/issue"))
    await ok(sales.post(f"{url}/answer", json={"accepted": True, "evidence": "Email"}))
    body = {
        "po_number": f"PO-{tag}", "po_date": TODAY, "po_evidence": "po.pdf",
        "amount": quote["grand_total"], "deliver_by": SOON,
    }  # fmt: skip
    order = await ok(sales.post(f"{url}/order", json=body))
    await ok(manager.post(f"/api/sales/orders/{order['id']}/state", json={"state": "confirmed"}))
    return order


@pytest.fixture
async def tag(maker, erp):
    """Make record ids unique across runs, since ERPNext remembers references."""
    from sqlalchemy import text

    start = int(uuid.uuid4().int % 1_900_000_000) + 1_000
    async with maker() as s:
        for table in ("sales_accounts", "sales_products", "customer_orders"):
            await s.execute(text(f"ALTER SEQUENCE {table}_id_seq RESTART WITH {start}"))
        await s.commit()
    return uuid.uuid4().hex[:8].upper()


async def submit(company, doctype, name, amount=None):
    """Ask, approve as someone else, submit."""
    one, two = await company("founder"), await company("founder", "two")
    url = f"/api/erp/documents/{doctype}/{name}"
    await refused(one.post(f"{url}/submit"), "not been approved")
    request = await ok(one.post(f"{url}/request-submit"))
    if amount is not None:
        assert request["amount"] == amount
    await approve(two, request)
    return await ok(one.post(f"{url}/submit"))


async def stored(maker, section):
    """Every item of a section, also those beyond what one screen shows."""
    async with maker() as s:
        report = await s.scalar(select(WeeklyReport))
        return next(p for p in report.sections if p["key"] == section)["items"]


async def test_order_to_cash_and_purchase_to_pay(company, erp, tag, maker):
    founder = await company("founder")
    order = await confirmed_order(company, tag)
    path = f"/api/erp/orders/{order['id']}"

    # Three clicks at once still make one of everything.
    replies = await asyncio.gather(*(founder.post(f"{path}/handoff") for _ in range(3)))
    assert any(r.status_code == 200 for r in replies), [r.text for r in replies]
    links = await ok(founder.post(f"{path}/handoff"))
    for doctype in ("Customer", "Sales Order", "Project"):
        field = "sales_account" if doctype == "Customer" else "customer_order"
        ref = f"{field}:{order['account_id'] if doctype == 'Customer' else order['id']}"
        rows = await erp.list(doctype, fields=["name"], filters=[["aerora_ref", "=", ref]])
        assert [r["name"] for r in rows] == [links[doctype]]

    # The order equals the quotation to the paisa.
    so = links["Sales Order"]
    doc = await erp.get("Sales Order", so)
    assert Decimal(str(doc["grand_total"])) == Decimal(order["amount"]) == Decimal("318600")
    await refused(founder.post(f"{path}/plan-supply"), "has not been submitted")
    assert (await submit(company, "Sales Order", so, "318600.00"))["docstatus"] == 1

    # Nothing in stock, so all three are requested.
    plan = await ok(founder.post(f"{path}/plan-supply"))
    item = f"DR-{tag}"
    assert plan["to_buy"] == [{"item_code": item, "qty": "3.0", "bom": None}]
    assert (await ok(founder.post(f"{path}/plan-supply")))["material_request"] == (
        plan["material_request"]
    )

    # The weekly report shows the shortage and the request, and no gap.
    report = await ok(founder.post("/api/reports/weekly/prepare"))
    parts = {s["key"]: s for s in report["sections"]}
    gaps = {k: s["gaps"] for k, s in parts.items() if s["gaps"]}
    assert set(gaps) == {"cash"} and "No month of accounts" in gaps["cash"][0], gaps
    short = next(i for i in await stored(maker, "inventory") if i["text"] == item)
    assert short["detail"].startswith("Short by 3 in")
    assert any(plan["material_request"] in i["text"] for i in await stored(maker, "procurement"))
    assert any(f["label"] == "In the ledger: Cash - ADPL" for f in parts["cash"]["figures"])

    # Buy them: order, receipt, bill, payment.
    supplier = await erp.insert(
        "Supplier", {"supplier_name": f"Supplier {tag}", "supplier_group": "Hardware"}
    )
    po = await erp.insert(
        "Purchase Order",
        {
            "company": COMPANY,
            "supplier": supplier["name"],
            "schedule_date": SOON,
            "items": [
                {
                    "item_code": item, "qty": 3, "rate": 60000, "schedule_date": SOON,
                    "warehouse": "Stores - ADPL",
                }
            ],
        },
    )  # fmt: skip
    await submit(company, "Purchase Order", po["name"], "180000.00")

    async def follow_on(method, source, doctype, **changes):
        draft = await erp.method(method, source_name=source)
        return (await erp.insert(doctype, draft | changes))["name"]

    receipt = await follow_on(
        "erpnext.buying.doctype.purchase_order.purchase_order.make_purchase_receipt",
        po["name"],
        "Purchase Receipt",
    )
    await submit(company, "Purchase Receipt", receipt)
    stock = await erp.list("Bin", fields=["actual_qty"], filters=[["item_code", "=", item]])
    assert sum(b["actual_qty"] for b in stock) == 3

    bill = await follow_on(
        "erpnext.stock.doctype.purchase_receipt.purchase_receipt.make_purchase_invoice",
        receipt,
        "Purchase Invoice",
        bill_no=f"B-{tag}",
        bill_date=TODAY,
    )
    await submit(company, "Purchase Invoice", bill, "180000.00")
    draft = await erp.method(
        "erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry",
        dt="Purchase Invoice",
        dn=bill,
        bank_account="Cash - ADPL",
    )
    payment = await erp.insert(
        "Payment Entry", draft | {"reference_no": tag, "reference_date": TODAY}
    )
    assert (await submit(company, "Payment Entry", payment["name"], "180000.00"))["docstatus"] == 1
    assert (await erp.get("Purchase Invoice", bill))["outstanding_amount"] == 0

    # Deliver, then try to invoice before the GST has been classified.
    note = await follow_on(
        "erpnext.selling.doctype.sales_order.sales_order.make_delivery_note", so, "Delivery Note"
    )
    await submit(company, "Delivery Note", note)
    invoice = await follow_on(
        "erpnext.stock.doctype.delivery_note.delivery_note.make_sales_invoice",
        note,
        "Sales Invoice",
    )
    await refused(
        founder.post(f"/api/erp/documents/Sales Invoice/{invoice}/request-submit"),
        "has not been classified",
    )

    # The books balance.
    report = await ok(founder.get("/api/erp/reports/Trial Balance"))
    total = next(r for r in report["rows"] if "Total" in str(r.get("account")))
    assert total["debit"] == total["credit"] > 0


async def test_a_reused_id_does_not_adopt_another_companys_record(company, erp, tag):
    """As after restoring an old backup: the reference exists, for someone else."""
    order = await confirmed_order(company, tag)
    other = await erp.insert(
        "Customer",
        {
            "customer_name": f"Someone Else {tag}",
            "customer_group": "Commercial",
            "territory": "All Territories",
            "aerora_ref": f"sales_account:{order['account_id']}",
        },
    )
    founder = await company("founder")
    reply = founder.post(f"/api/erp/orders/{order['id']}/handoff")
    await refused(reply, "restored from a backup")
    orders = await erp.list(
        "Sales Order", fields=["name"], filters=[["customer", "=", other["name"]]]
    )
    assert orders == []


async def test_a_draft_changed_after_approval_is_not_submitted(company, erp, tag):
    one, two = await company("founder"), await company("founder", "two")
    entry = await erp.insert(
        "Journal Entry",
        {
            "company": COMPANY,
            "posting_date": TODAY,
            "accounts": [
                {"account": "Cash - ADPL", "debit_in_account_currency": 500},
                {"account": "Capital Stock - ADPL", "credit_in_account_currency": 500},
            ],
        },
    )
    url = f"/api/erp/documents/Journal Entry/{entry['name']}"
    await approve(two, await ok(one.post(f"{url}/request-submit")))
    rows = entry["accounts"]
    rows[0]["debit_in_account_currency"] = rows[0]["debit"] = 900
    rows[1]["credit_in_account_currency"] = rows[1]["credit"] = 900
    await erp.update("Journal Entry", entry["name"], {"accounts": rows})
    await refused(one.post(f"{url}/submit"), "changed after it was approved")
    assert (await erp.get("Journal Entry", entry["name"]))["docstatus"] == 0


async def test_a_lost_reply_is_settled_by_asking(company, erp, tag, monkeypatch):
    """The submit works but its answer never arrives."""
    one, two = await company("founder"), await company("founder", "two")
    entry = await erp.insert(
        "Journal Entry",
        {
            "company": COMPANY,
            "posting_date": TODAY,
            "accounts": [
                {"account": "Cash - ADPL", "debit_in_account_currency": 5},
                {"account": "Capital Stock - ADPL", "credit_in_account_currency": 5},
            ],
        },
    )
    url = f"/api/erp/documents/Journal Entry/{entry['name']}"
    await approve(two, await ok(one.post(f"{url}/request-submit")))
    real = ErpClient.submit

    async def dropped(self, doc):
        await real(self, doc)
        raise ErpUnavailableError("connection dropped")

    monkeypatch.setattr(ErpClient, "submit", dropped)
    assert (await ok(one.post(f"{url}/submit")))["docstatus"] == 1
    await refused(one.post(f"{url}/submit"), "already submitted")


async def test_making_something_consumes_its_parts(company, erp, tag):
    part = await erp.insert(
        "Item",
        {"item_code": f"PART-{tag}", "item_group": "All Item Groups", "stock_uom": "Nos"},
    )
    made = await erp.insert(
        "Item",
        {"item_code": f"MADE-{tag}", "item_group": "All Item Groups", "stock_uom": "Nos"},
    )
    entry = await erp.insert(
        "Stock Entry",
        {
            "company": COMPANY,
            "stock_entry_type": "Material Receipt",
            "items": [
                {
                    "item_code": part["name"], "qty": 10, "basic_rate": 100,
                    "t_warehouse": "Stores - ADPL",
                }
            ],
        },
    )  # fmt: skip
    await submit(company, "Stock Entry", entry["name"])
    bom = await erp.insert(
        "BOM",
        {
            "item": made["name"],
            "company": COMPANY,
            "quantity": 1,
            "items": [{"item_code": part["name"], "qty": 4, "rate": 100}],
        },
    )
    await submit(company, "BOM", bom["name"])
    order = await erp.insert(
        "Work Order",
        {
            "company": COMPANY,
            "production_item": made["name"],
            "bom_no": bom["name"],
            "qty": 2,
            "wip_warehouse": "Work In Progress - ADPL",
            "fg_warehouse": "Finished Goods - ADPL",
            "source_warehouse": "Stores - ADPL",
            "skip_transfer": 1,
        },
    )
    await submit(company, "Work Order", order["name"])
    draft = await erp.method(
        "erpnext.manufacturing.doctype.work_order.work_order.make_stock_entry",
        work_order_id=order["name"],
        purpose="Manufacture",
        qty=2,
    )
    await submit(company, "Stock Entry", (await erp.insert("Stock Entry", draft))["name"])
    for code, expected in ((part["name"], 2), (made["name"], 2)):
        bins = await erp.list("Bin", fields=["actual_qty"], filters=[["item_code", "=", code]])
        assert sum(b["actual_qty"] for b in bins) == expected
    assert (await erp.get("Work Order", order["name"]))["status"] == "Completed"


async def test_people_see_only_their_part_of_the_erp(company, erp, tag):
    sales, buyer = await company("sales"), await company("procurement")
    assert (await sales.get("/api/erp/reports/Balance Sheet")).status_code == 403
    assert (await sales.get("/api/erp/documents/Payment Entry")).status_code == 403
    assert (await buyer.get("/api/erp/documents/Purchase Order")).status_code == 200
    url = "/api/erp/documents/Payment Entry/x/submit"
    assert (await buyer.post(url)).status_code == 403
    assert (await buyer.get("/api/erp/documents/User")).status_code == 404
    seen = (await ok(sales.get("/api/erp/status")))["doctypes"]
    assert "Sales Order" in seen and "Journal Entry" not in seen


async def test_a_wrong_key_is_reported_and_not_hidden(company, erp, monkeypatch):
    founder = await company("founder")
    monkeypatch.setattr(app_settings, "erp_api_secret", "wrong")
    assert (await ok(founder.get("/api/erp/status")))["connected"] is False
    assert (await founder.get("/api/erp/documents/Item")).status_code == 409


def test_the_service_account_is_not_an_administrator():
    auth = f"token {os.environ['ERP_TEST_KEY']}:{os.environ['ERP_TEST_SECRET']}"
    body = {"email": "intruder@example.com", "first_name": "x"}
    reply = httpx.post(f"{URL}/api/resource/User", headers={"Authorization": auth}, json=body)
    assert reply.status_code == 403
