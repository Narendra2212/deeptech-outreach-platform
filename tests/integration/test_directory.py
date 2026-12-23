"""The directory over both sides: tags, own fields, lists, export, duplicates, next actions."""

import pytest
from sqlalchemy import select

from src.config.constants import DispatchStatus
from src.core.models import AuditEvent, WorkItem
from src.dashboard.backend.main import settings
from src.database.models import InvestorTarget, OutreachMessage, SendLedger
from src.sales.models import SalesContact
from tests.integration.conftest import requires_db
from tests.integration.helpers import SOURCE, Mailbox, ok, refused, worker_run
from tests.integration.test_fundraising import make_message, make_person, make_target
from tests.integration.test_sales import make_contact, make_lead

pytestmark = [pytest.mark.integration, requires_db]

D = "/api/directory"


async def test_tags_and_saved_lists(company):
    sales, team = await company("sales"), await company("fundraising")
    account, _ = await make_lead(sales)
    url = f"{D}/company/{account['id']}/tags"
    shown = await ok(sales.put(url, json={"tags": ["Cement ", "cement", "West  India"]}))
    assert shown["tags"] == ["cement", "west india"]
    assert (await ok(sales.get(f"{D}/company", params={"tag": "cement"})))["total"] == 1
    assert (await ok(sales.get(f"{D}/company", params={"tag": ["cement", "x"]})))["total"] == 0
    saved = {"kind": "company", "name": "Cement plants", "tags": ["cement"]}
    await ok(sales.post(f"{D}/lists", json=saved))
    await refused(sales.post(f"{D}/lists", json=saved), "conflicts")
    kinds = await ok(sales.get(f"{D}/kinds"))
    assert {k["kind"] for k in kinds["items"]} == {"company", "contact"}
    assert kinds["lists"][0]["name"] == "Cement plants"
    # The other side sees none of it.
    await refused(team.put(url, json={"tags": []}), "sales.write", 403)
    await refused(team.get(f"{D}/company"), "sales.read", 403)
    assert (await ok(team.get(f"{D}/kinds")))["lists"] == []


async def test_own_fields_are_checked(company):
    sales = await company("sales")
    account, _ = await make_lead(sales)
    field = {"kind": "company", "label": "Silos", "type": "number"}
    silos = await ok(sales.post(f"{D}/fields", json=field))
    choice = {"kind": "company", "label": "Tier", "type": "choice"}
    await refused(sales.post(f"{D}/fields", json=choice), "options")
    tier = await ok(sales.post(f"{D}/fields", json={**choice, "options": ["A", "B"]}))
    url = f"{D}/company/{account['id']}/fields"
    a, b = str(silos["id"]), str(tier["id"])
    await refused(sales.put(url, json={"values": {a: "many"}}), "must be a number")
    await refused(sales.put(url, json={"values": {b: "C"}}), "one of: A, B")
    await ok(sales.put(url, json={"values": {a: "1,200", b: "A"}}))
    [row] = (await ok(sales.get(f"{D}/company")))["items"]
    assert row["values"] == {a: "1200", b: "A"}
    await ok(sales.put(url, json={"values": {a: None}}))
    [row] = (await ok(sales.get(f"{D}/company")))["items"]
    assert row["values"] == {b: "A"}


async def test_an_export_cannot_run_a_formula_and_is_recorded(company, maker):
    sales = await company("sales")
    await make_lead(sales, name='=HYPERLINK("https://evil.example")')
    reply = await sales.post(f"{D}/company/export")
    assert reply.status_code == 200 and "'=HYPERLINK" in reply.text
    async with maker() as s:
        assert await s.scalar(select(AuditEvent).where(AuditEvent.action == "directory.exported"))


async def test_one_person_twice_is_merged_and_nothing_is_lost(company, maker):
    sales, manager = await company("sales"), await company("sales_manager")
    one, lead = await make_lead(sales)
    two, _ = await make_lead(sales, name="Example Cement Works")
    keep = await make_contact(sales, one)
    gone = await make_contact(sales, two, phone="+91 98765 43210")
    message = {"contact_id": gone["id"], "lead_id": lead["id"], "purpose": "introduction"}
    await ok(sales.put(f"{D}/contact/{gone['id']}/tags", json={"tags": ["engineer"]}))
    [pair] = (await ok(sales.get(f"{D}/contact/duplicates")))["items"]
    assert pair["reason"] == "The same address"
    body = {"keep_id": keep["id"], "other_id": gone["id"], "reason": "Same address"}
    await refused(sales.post(f"{D}/contact/merge", json=body), "sales.approve", 403)
    shown = await ok(manager.post(f"{D}/contact/merge", json=body))
    assert shown["id"] == keep["id"] and shown["phone"] == "+91 98765 43210"
    assert (await ok(sales.get(f"{D}/contact/duplicates")))["items"] == []
    [row] = (await ok(sales.get(f"{D}/contact")))["items"]
    assert row["tags"] == ["engineer"]
    async with maker() as s:
        assert await s.get(SalesContact, gone["id"]) is None
        event = await s.scalar(
            select(AuditEvent).where(AuditEvent.action == "sales_contact.merged")
        )
        assert event.changes["removed"]["from"]["full_name"] == "Test Person"
    assert message


async def test_a_shared_name_does_not_make_one_person(company):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, _ = await make_target(team)
    one = await make_person(team, firm)
    two = await make_person(team, firm, work_email="other@fund.example")
    [pair] = (await ok(team.get(f"{D}/investor_person/duplicates")))["items"]
    assert "same name" in pair["reason"].lower()
    body = {"keep_id": one["id"], "other_id": two["id"]}
    merge = founder.post(f"{D}/investor_person/merge", json={**body, "reason": "Same name"})
    await refused(merge, "different addresses")
    await ok(team.post(f"{D}/investor_person/separate", json=body))
    assert (await ok(team.get(f"{D}/investor_person/duplicates")))["items"] == []


async def test_a_merge_that_would_lose_something_is_refused(company, maker):
    team, founder = await company("fundraising"), await company("founder")
    round_, one, _ = await make_target(team)
    body = {"name": "Test Ventures", "allow_similar": True, **SOURCE}
    two = await ok(team.post("/api/fundraising/investors", json=body))
    merge = {"keep_id": one["id"], "other_id": two["id"], "reason": "One firm"}
    person = await make_person(team, two)
    added = await ok(
        team.post(f"/api/fundraising/rounds/{round_['id']}/targets", json={"firm_id": two["id"]})
    )
    # Twice in one round is two histories, and would count one investor twice.
    await refused(founder.post(f"{D}/investor/merge", json=merge), "Both are in the round")
    async with maker() as s:
        await s.delete(await s.get(InvestorTarget, added["id"]))
        await s.commit()
    await ok(founder.post(f"{D}/investor/merge", json=merge))
    shown = await ok(team.get(f"/api/fundraising/investors/{one['id']}"))
    assert person["id"] in {p["id"] for p in shown["people"]}


async def test_the_same_address_on_both_sides_is_pointed_out(company):
    founder, sales = await company("founder"), await company("sales")
    _, firm, _ = await make_target(founder)
    await make_person(founder, firm, work_email="both@example.com")
    account, _ = await make_lead(founder)
    await make_contact(founder, account, email="Both@example.com")
    rows = (await ok(founder.get(D)))["items"]
    assert {r["side"] for r in rows} == {"investor", "customer"}
    assert all(r["on_both_sides"] for r in rows)
    [row] = (await ok(sales.get(D)))["items"]
    assert row["side"] == "customer" and not row["on_both_sides"]


async def test_next_actions_put_late_things_first(company, maker):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    person = await make_person(team, firm)
    await make_message(team, person, target)
    late = {"title": "Send the deck", "due_at": "2026-01-01T00:00:00"}
    await ok(founder.post("/api/tasks", json=late))
    shown = await ok(founder.get("/api/tasks/next"))
    assert shown["late"] == 1 and shown["items"][0]["title"] == "Send the deck"
    assert "message" in {a["kind"] for a in shown["items"]}
    # Those who cannot approve are not told to.
    assert "message" not in {a["kind"] for a in (await ok(team.get("/api/tasks/next")))["items"]}
    async with maker() as s:
        assert await s.scalar(select(WorkItem)) and await s.scalar(select(OutreachMessage))


async def test_a_person_can_be_erased_and_is_never_written_to_again(company, maker):
    sales, manager = await company("sales"), await company("sales_manager")
    account, lead = await make_lead(sales)
    contact = await make_contact(sales, account)
    await ok(sales.put(f"{D}/contact/{contact['id']}/tags", json={"tags": ["met"]}))
    draft = {"contact_id": contact["id"], "lead_id": lead["id"], "purpose": "introduction"}
    message = await ok(sales.post("/api/sales/messages", json=draft))
    reply = {"text": "Please call Test Person tomorrow", "lead_id": lead["id"]}
    await ok(sales.post(f"/api/sales/contacts/{contact['id']}/replies", json=reply))
    url, why = f"{D}/contact/{contact['id']}/erase", {"reason": "They asked us to"}
    await refused(sales.post(url, json=why), "sales.approve", 403)
    await refused(manager.post(f"{D}/company/{account['id']}/erase", json=why), "Only a person")
    assert (await manager.post(url, json=why)).status_code == 204

    async with maker() as s:
        held = await s.get(SalesContact, contact["id"])
        assert (held.full_name, held.email, held.phone) == ("Erased person", None, None)
        gone = await s.get(OutreachMessage, message["id"])
        assert gone.state.value == "cancelled" and gone.body_text.startswith("Removed")
        logged = await s.scalar(select(AuditEvent).where(AuditEvent.action.like("%.erased")))
        assert logged.reason == "They asked us to" and contact["email"] not in str(logged.changes)
        tasks = list(await s.scalars(select(WorkItem).where(WorkItem.kind == "reply")))
        assert tasks and "Test Person" not in str([(t.title, t.description) for t in tasks])
    account_page = str(await ok(sales.get(f"/api/sales/accounts/{account['id']}")))
    assert "Test Person" not in account_page and contact["email"] not in account_page
    [person] = (await ok(sales.get(f"{D}/contact")))["items"]
    assert person["tags"] == []
    # Someone enters them again from an old list. The address stays blocked.
    again = await make_contact(sales, account)
    draft["contact_id"] = again["id"]
    assert (await sales.post("/api/sales/messages", json=draft)).status_code == 409


async def test_nobody_is_erased_while_a_message_to_them_is_unclear(company, maker):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    person = await make_person(team, firm)
    message = await make_message(team, target, person)
    for step in ("approve", "reserve-send"):
        await ok(founder.post(f"/api/fundraising/messages/{message['id']}/{step}"))
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert len(mailbox.sent) == 1
    async with maker() as s:
        entry = await s.scalar(select(SendLedger))
        entry.dispatch_status = DispatchStatus.AMBIGUOUS
        await s.commit()
    url, why = f"{D}/investor_person/{person['id']}/erase", {"reason": "They asked"}
    await refused(founder.post(url, json=why), "Settle it first")
    settle = {"sent": True, "note": "In the Sent folder"}
    await ok(team.post(f"/api/fundraising/messages/{message['id']}/settle", json=settle))
    assert (await founder.post(url, json=why)).status_code == 204
    async with maker() as s:
        sent = await s.get(OutreachMessage, message["id"])
        assert sent.subject.startswith("Removed") and sent.state.value == "sent"
