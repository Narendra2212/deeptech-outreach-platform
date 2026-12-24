"""The weekly report through the real app."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from src.config.constants import FinancialBasis, ReviewStatus
from src.core.models import AuditEvent, Notification, WorkItem
from src.dashboard.backend.main import settings
from src.database.models import FinancialPeriod
from src.erp.client import ErpClient, ErpError, ErpUnavailableError
from src.outreach.people import SYSTEM
from src.reports import service
from src.reports.models import WeeklyReport
from src.reports.sections import Week
from tests.integration.conftest import requires_db
from tests.integration.test_compliance import add as add_obligation, day
from tests.integration.test_sales import make_opportunity, ok

pytestmark = [pytest.mark.integration, requires_db]

API = "/api/reports/weekly"
INDIA = ZoneInfo("Asia/Kolkata")


class FakeErp:
    """Answers like ERPNext does. ``rows`` maps a document type to its documents."""

    def __init__(self, rows=None, trial=(), broken=()):
        self.rows, self.trial, self.broken = rows or {}, list(trial), broken
        self.asked = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def list(self, doctype, **query):
        self.asked.append((doctype, query))
        if doctype in self.broken:
            raise ErpError(f"No permission for {doctype}", 403)
        return self.rows.get(doctype, [])

    async def fiscal_year(self, day):
        return {"name": "2026-2027", "year_start_date": "2026-04-01"}

    async def report(self, name, filters):
        return {"result": self.trial}


@pytest.fixture
def erp(monkeypatch):
    def use(fake):
        monkeypatch.setattr(ErpClient, "from_settings", classmethod(lambda cls, s: fake))
        return fake

    return use


@pytest.fixture(autouse=True)
def no_erp(monkeypatch):
    monkeypatch.setattr(settings, "erp_base_url", None)
    monkeypatch.setattr(settings, "opening_cash", None)


def part(report, key):
    return next(s for s in report["sections"] if s["key"] == key)


def figure(report, key, label):
    return next(f for f in part(report, key)["figures"] if f["label"] == label)


def texts(report, key):
    return [i["text"] for i in part(report, key)["items"]]


async def refused(response, status):
    reply = await response
    assert reply.status_code == status, reply.text


async def prepare(client):
    return await ok(client.post(f"{API}/prepare"))


async def test_the_week_is_the_companys_not_the_servers():
    # Sunday 20:00 UTC is already Monday in India.
    week = Week.before(datetime(2026, 12, 20, 20, 0), INDIA)
    assert (week.start, week.end) == (date(2026, 12, 14), date(2026, 12, 20))
    assert week.since == datetime(2026, 12, 13, 18, 30)
    assert week.until - week.since == timedelta(days=7)
    sunday = Week.before(datetime(2026, 12, 20, 12, 0), INDIA)
    assert sunday.end == date(2026, 12, 13)


async def test_a_founder_gets_all_seventeen_parts(company):
    founder = await company("founder")
    report = await prepare(founder)
    assert [s["key"] for s in report["sections"]] == [
        "decisions", "fundraising", "grants", "sales", "marketing", "cash", "spending",
        "tax", "procurement", "inventory", "projects", "engineering", "production", "customers",
        "documents", "people", "compliance",
    ]  # fmt: skip


async def test_a_source_that_does_not_answer_is_missing_not_zero(company, erp):
    founder = await company("founder")
    report = await prepare(founder)
    for key in ("cash", "procurement", "inventory", "projects", "production"):
        assert "ERPNext is not connected" in part(report, key)["gaps"]
    assert part(report, "inventory")["figures"] == []

    # Refusing one kind of document hides that kind only.
    erp(FakeErp(broken=("Bin",)))
    report = await prepare(founder)
    assert part(report, "inventory")["gaps"] == ["ERPNext refused: No permission for Bin"]
    assert figure(report, "procurement", "Of those, late")["value"] == "0"
    assert part(report, "procurement")["gaps"] == []


async def test_an_unreachable_erpnext_is_asked_once(company, erp):
    class Down(FakeErp):
        async def list(self, doctype, **query):
            self.asked.append(doctype)
            raise ErpUnavailableError("ERPNext did not answer (HTTP 502)")

    fake = erp(Down())
    report = await prepare(await company("founder"))
    assert len(fake.asked) == 1
    assert part(report, "production")["gaps"] == ["ERPNext did not answer (HTTP 502)"]


async def test_operations_figures_from_erpnext(company, erp):
    today = date.fromisoformat(day(0))
    past, soon = str(today - timedelta(days=3)), str(today + timedelta(days=5))
    invoice = {"party_account_currency": "INR", "docstatus": 1}
    fake = erp(
        FakeErp(
            {
                "Account": [{"name": "Bank - A", "account_currency": "INR"}],
                "Sales Invoice": [
                    {**invoice, "name": "SI-1", "customer": "Works", "due_date": past,
                     "outstanding_amount": 100.1},
                    {**invoice, "name": "SI-2", "customer": "Works", "due_date": soon,
                     "outstanding_amount": 0.2},
                ],
                "Purchase Invoice": [
                    {**invoice, "name": "PI-1", "supplier": "Motors", "due_date": soon,
                     "outstanding_amount": 900.0},
                ],
                "Purchase Order": [
                    {"name": "PO-1", "supplier": "Motors", "schedule_date": past,
                     "per_received": 40.0, "docstatus": 1},
                    {"name": "PO-2", "supplier": "Motors", "schedule_date": past,
                     "per_received": 0.0, "docstatus": 0},
                ],
                "Bin": [{"name": "b", "item_code": "MOTOR", "warehouse": "Stores",
                         "actual_qty": 1.0, "projected_qty": -4.0}],
                "Project": [{"name": "P-1", "project_name": "Silo drone",
                             "percent_complete": 30.0, "expected_end_date": past}],
                "Issue": [{"name": "ISS-1", "subject": "Pump leaks", "status": "Open",
                           "priority": "High", "opening_date": past}],
            },
            trial=[{"account": "Bank - A", "currency": "INR", "closing_debit": 700.55,
                    "closing_credit": 200.0}, {}],
        )
    )  # fmt: skip
    report = await prepare(await company("founder"))
    assert figure(report, "cash", "In the ledger: Bank - A")["value"] == "500.55"
    assert figure(report, "cash", "Owed to us")["value"] == "100.30"
    assert figure(report, "cash", "Owed to us, past its due date")["value"] == "100.10"
    # More is due than the bank holds.
    assert figure(report, "cash", "We owe, due within 14 days")["alert"]
    assert figure(report, "procurement", "Of those, late")["value"] == "1"
    assert texts(report, "procurement") == ["Motors: PO-1"]
    assert part(report, "inventory")["items"][0]["detail"].startswith("Short by 4 in Stores")
    assert part(report, "projects")["items"][0]["detail"].endswith("(3 days late)")
    assert texts(report, "customers") == ["Pump leaks"]
    # All of them, for this company only.
    assert all(q["limit"] == 0 for _, q in fake.asked)
    assert all(
        ["company", "=", settings.company_name] in q["filters"] for d, q in fake.asked if d != "Bin"
    )


async def test_runway_uses_approved_months_and_never_guesses_the_opening_cash(
    company, maker, monkeypatch
):
    async with maker() as s:
        for month, status in (("2026-09", ReviewStatus.APPROVED), ("2026-10", ReviewStatus.DRAFT)):
            s.add(
                FinancialPeriod(
                    month=month, basis=FinancialBasis.ACTUAL, review_status=status,
                    currency="INR", saas=Decimal(0), payroll=Decimal(100), other=Decimal(0),
                )
            )  # fmt: skip
        await s.commit()
    founder = await company("founder")
    report = await prepare(founder)
    burn = figure(report, "cash", "Average monthly burn, last 3 approved months")
    assert Decimal(burn["value"]) == 100
    assert any("OPENING_CASH" in gap for gap in part(report, "cash")["gaps"])
    assert "Runway in months" not in {f["label"] for f in part(report, "cash")["figures"]}
    assert "Approve or reject the accounts for 2026-10" in texts(report, "decisions")

    monkeypatch.setattr(settings, "opening_cash", Decimal(500))
    report = await prepare(founder)
    runway = figure(report, "cash", "Runway in months")
    assert (runway["value"], runway["alert"]) == ("4.0", True)


async def test_each_role_sees_only_its_own_parts(company, maker):
    sales, founder = await company("sales"), await company("founder")
    lead, _ = await make_opportunity(sales)
    await prepare(founder)
    report = (await ok(sales.get(API)))["items"][0]
    seen = await ok(sales.get(f"{API}/{report['id']}"))
    assert {s["key"] for s in seen["sections"]} == {
        "decisions", "sales", "marketing", "inventory", "projects", "customers",
    }  # fmt: skip
    # Not even that something is waiting for somebody else.
    async with maker() as s:
        s.add(WorkItem(title="Secret trouble", state="blocked", created_by="x"))
        await s.commit()
    await prepare(founder)
    assert "Secret trouble" not in (await sales.get(f"{API}/{report['id']}")).text
    assert "Secret trouble" in (await founder.get(f"{API}/{report['id']}")).text

    # Outsiders do not get the report at all.
    for role in ("professional", "accountant", "advisor"):
        await refused((await company(role)).get(API), 403)
    await refused((await company.anonymous()).get(API), 401)


async def test_comments_stay_within_their_section(company):
    founder, sales, finance = (
        await company("founder"), await company("sales"), await company("finance"),
    )  # fmt: skip
    url = f"{API}/{(await prepare(founder))['id']}"
    await ok(founder.post(f"{url}/comments", json={"section": "cash", "text": "Too low"}))
    await ok(founder.post(f"{url}/comments", json={"text": "Good week"}))
    assert [c["text"] for c in (await ok(sales.get(url)))["comments"]] == ["Good week"]
    assert len((await ok(finance.get(url)))["comments"]) == 2
    told = [n["message"] for n in (await ok(sales.get("/api/notifications")))["items"]]
    assert len(told) == 1 and "Cash" not in told[0]
    # A section the caller cannot read does not exist for them.
    await refused(sales.post(f"{url}/comments", json={"section": "cash", "text": "?"}), 404)
    await refused(sales.post(f"{url}/comments", json={"text": "  "}), 422)

    # After the figures are read again, an old remark is marked as such.
    again = await prepare(founder)
    assert all(c["on_earlier_figures"] for c in again["comments"])


async def test_review_fixes_the_figures(company):
    founder, sales = await company("founder"), await company("sales")
    old = await prepare(founder)
    url = f"{API}/{old['id']}"
    new = await prepare(sales)
    assert new["id"] == old["id"] and new["as_of"] != old["as_of"]
    await refused(sales.post(f"{url}/review", json={"as_of": new["as_of"]}), 403)
    # The founder must have seen the figures that become final.
    await refused(founder.post(f"{url}/review", json={"as_of": old["as_of"]}), 409)
    done = await ok(founder.post(f"{url}/review", json={"as_of": new["as_of"], "note": "Hire"}))
    assert done["reviewed_by"] and done["review_note"] == "Hire" and not done["can_refresh"]
    await refused(founder.post(f"{API}/prepare"), 409)
    await refused(founder.post(f"{url}/review", json={"as_of": new["as_of"]}), 409)
    await ok(sales.post(f"{url}/comments", json={"text": "Noted"}))


async def test_the_shared_key_cannot_review(company):
    report = await prepare(await company("founder"))
    machine = await company.anonymous(**{"X-API-Key": "shared-test-key"})
    await refused(
        machine.post(f"{API}/{report['id']}/review", json={"as_of": report["as_of"]}), 409
    )


async def test_the_schedule_prepares_each_week_once(company, maker):
    await company("founder")
    monday = datetime(2026, 12, 21, tzinfo=INDIA)

    async def run(at):
        async with maker() as s:
            now = at.astimezone(UTC).replace(tzinfo=None)
            report = await service.prepare_if_due(s, SYSTEM, settings, now=now)
            await s.commit()
            return report

    assert await run(monday.replace(hour=6, minute=59)) is None
    first = await run(monday.replace(hour=7, minute=25))
    assert first.week_start == date(2026, 12, 14)
    assert await run(monday.replace(hour=8, minute=25)) is None
    # The worker was off the next Monday: it catches up.
    assert (await run(monday + timedelta(days=9))).week_start == date(2026, 12, 21)
    async with maker() as s:
        assert await s.scalar(select(func.count(Notification.id))) == 2
        assert await s.scalar(
            select(func.count(AuditEvent.id)).where(AuditEvent.action == "weekly_report.prepared")
        ) == 2  # fmt: skip


async def test_two_people_preparing_at_once_make_one_report(company, maker):
    founder, sales = await company("founder"), await company("sales")
    replies = await asyncio.gather(
        *(c.post(f"{API}/prepare") for c in (founder, sales, founder, sales))
    )
    assert {r.status_code for r in replies} <= {200, 409}
    async with maker() as s:
        assert await s.scalar(select(func.count(WeeklyReport.id))) == 1


async def test_figures_are_compared_with_the_week_before(company, maker):
    sales = await company("sales")
    await make_opportunity(sales)
    now = datetime.now(UTC).replace(tzinfo=None)
    async with maker() as s:
        await service.prepare(s, SYSTEM, settings, now=now - timedelta(days=7))
        await s.commit()
    await make_opportunity(sales, name="Second Works Limited")
    report = await prepare(await company("founder"))
    seen = figure(report, "sales", "Open opportunities")
    assert (seen["was"], seen["value"]) == ("1", "2")


async def test_compliance_and_workload(company):
    officer, founder = await company("compliance"), await company("founder")
    await add_obligation(officer, renews_on=day(-2), requirement="Insurance policy")
    me = (await ok(officer.get("/api/auth/me")))["user_id"]
    await ok(founder.post("/api/tasks", json={
        "title": "Late thing", "assignee_id": me, "due_at": "2026-01-01T00:00:00Z",
    }))  # fmt: skip
    report = await prepare(founder)
    assert figure(report, "compliance", "Overdue or expired")["value"] == "1"
    assert part(report, "compliance")["items"][0]["detail"].startswith("Renews ")
    assert "1 overdue" in part(report, "people")["items"][0]["detail"]
