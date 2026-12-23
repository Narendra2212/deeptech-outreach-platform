"""Sending modes, campaigns that add people, message purposes and what follows a reply."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from src.dashboard.backend.main import settings
from src.database.models import InvestorTarget, SendLedger
from src.outreach.replies import SUGGESTED
from src.sales.enums import ReplyClass
from tests.integration.conftest import requires_db
from tests.integration.helpers import (
    Mailbox,
    approve,
    back_date,
    ok,
    read_mail,
    refused,
    worker_run,
)
from tests.integration.test_campaigns import make_campaign, people
from tests.integration.test_fundraising import (
    API,
    make_message,
    make_person,
    make_round,
    make_target,
)
from tests.integration.test_sales import make_contact, make_lead

pytestmark = [pytest.mark.integration, requires_db]

AUTO = {
    "auto_enrol": True,
    "enrol_stages": ["qualified"],
    "enrol_limit": 3,
    "enrol_until": str(date.today() + timedelta(days=60)),
}
MODES = "/api/sending-modes"


async def set_mode(client, mode, area="sales", **values):
    body = {"mode": mode, "reason": "A test", **values}
    return await ok(client.post(f"{MODES}/{area}", json=body))


async def controlled(sales, manager, a_day=5):
    asked = await set_mode(sales, "controlled", new_people_a_day=a_day)
    await approve(manager, asked["approval"])
    return await ok(sales.post(f"{MODES}/sales/enact", json={"new_people_a_day": a_day}))


async def standing_campaign(sales, manager, **values):
    campaign = await make_campaign(sales, [], **{**AUTO, **values})
    url = f"/api/campaigns/{campaign['id']}"
    request = await ok(sales.post(f"{url}/submit"))
    await approve(manager, request)
    await ok(sales.post(f"{url}/start"))
    return url, request


async def test_approval_of_every_message_is_the_default(company):
    sales = await company("sales")
    shown = (await ok(sales.get(MODES)))["items"]
    assert [(m["area"], m["mode"]) for m in shown] == [("sales", "approval")]
    await refused(
        sales.post(f"{MODES}/fundraising", json={"mode": "approval", "reason": "Not mine"}),
        "fundraising.write",
        403,
    )


async def test_controlled_sending_needs_someone_else(company):
    sales, manager = await company("sales"), await company("sales_manager")
    asked = await set_mode(manager, "controlled")
    assert asked["mode"] == "approval"
    await refused(
        manager.post(f"/api/approvals/{asked['approval']['id']}/decision", json={"approve": True}),
        "",
        409,
    )
    enact = {"new_people_a_day": 5}
    await refused(sales.post(f"{MODES}/sales/enact", json=enact), "")
    second = await company("sales_manager", "second")
    await approve(second, asked["approval"])
    # The approval was for five a day, not twenty.
    await refused(sales.post(f"{MODES}/sales/enact", json={"new_people_a_day": 20}), "")
    assert (await ok(sales.post(f"{MODES}/sales/enact", json=enact)))["mode"] == "controlled"
    # Anyone on the team can stop it at once.
    assert (await set_mode(sales, "approval"))["mode"] == "approval"
    await refused(sales.post(f"{MODES}/sales/enact", json=enact), "")


async def test_a_campaign_adds_people_only_in_controlled_mode(company, maker):
    sales, manager = await company("sales"), await company("sales_manager")
    campaign = await make_campaign(sales, [], **AUTO)
    await refused(sales.post(f"/api/campaigns/{campaign['id']}/submit"), "not turned on")

    await controlled(sales, manager)
    url, request = await standing_campaign(sales, manager)
    assert "ADD PEOPLE BY ITSELF" in request["summary"]
    chosen = await people(sales, 5)
    # The first has opted out, and the second has no basis for being written to.
    body = {"scope": "email", "value": "buyer0@plant0.example", "reason": "Asked"}
    await ok(sales.post("/api/suppressions", json=body))
    contact = f"/api/sales/contacts/{chosen[1]['person_id']}"
    await ok(sales.patch(contact, json={"lawful_basis": "none"}))

    mailbox = Mailbox()
    assert await worker_run(maker, mailbox, settings) == {"added": 3, "queued": 3}
    assert {m.recipient for m in mailbox.sent} == {f"buyer{n}@plant{n}.example" for n in (2, 3, 4)}
    # Running again, as a retried job would, writes to nobody twice.
    assert await worker_run(maker, mailbox, settings) == {"waiting": 3}
    assert len(mailbox.sent) == 3
    shown = await ok(sales.get(url))
    assert all(p["is_automatic"] for p in shown["people"])


async def test_turning_control_off_holds_what_was_queued(company, maker):
    sales, manager = await company("sales"), await company("sales_manager")
    await controlled(sales, manager)
    await standing_campaign(sales, manager)
    await people(sales, 1)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    await back_date(maker, timedelta(days=30))
    await set_mode(sales, "approval")
    assert await worker_run(maker, mailbox, settings) == {"held": 1}
    assert len(mailbox.sent) == 1


async def test_the_daily_allowance_for_new_people(company, maker):
    sales, manager = await company("sales"), await company("sales_manager")
    await controlled(sales, manager, a_day=1)
    await standing_campaign(sales, manager)
    await people(sales, 3)
    assert (await worker_run(maker, Mailbox(), settings))["added"] == 1


async def test_a_campaign_that_adds_people_says_whom_and_until_when(company):
    sales = await company("sales")
    for change, words in (
        ({"enrol_limit": None}, "how many"),
        ({"enrol_stages": ["imaginary"]}, "stages"),
        ({"steps": [{"subject": "Hello", "body": "{{note}}"}]}, "written by a person"),
    ):
        body = {
            "name": "A",
            "audience": "customers",
            "sender_name": "A",
            "steps": [{"subject": "Hello", "body": "Hello"}],
            **AUTO,
            **change,
        }
        await refused(sales.post("/api/campaigns", json=body), words)


async def test_draft_only_sends_nothing(company, maker, monkeypatch):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    person = await make_person(team, firm)
    message = await make_message(team, person, target)
    url = f"{API}/messages/{message['id']}"
    await ok(founder.post(f"{url}/approve"))
    await ok(founder.post(f"{url}/reserve-send"))

    # Already queued when the mode changed: it is held, then goes once allowed.
    await set_mode(team, "draft_only", "fundraising")
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert mailbox.sent == []
    refusal = team.post(f"{MODES}/fundraising", json={"mode": "approval", "reason": "Go on"})
    await refused(refusal, "fundraising.approve", 403)

    other = await make_person(team, firm, full_name="Second", work_email="second@fund.example")
    second = f"{API}/messages/{(await make_message(team, other, target))['id']}"
    await ok(founder.post(f"{second}/approve"))
    await refused(founder.post(f"{second}/reserve-send"), "draft only")
    monkeypatch.setattr("src.dashboard.backend.routers.fundraising.mailbox", lambda: mailbox)
    await ok(founder.post(f"{second}/gmail-draft"))
    assert len(mailbox.drafts) == 1

    await set_mode(founder, "approval", "fundraising")
    await worker_run(maker, mailbox, settings)
    assert [m.recipient for m in mailbox.sent] == ["partner@fund.example"]


@pytest.mark.parametrize(
    ("text", "kind", "stage"),
    [
        ("Interested, tell me more", "positive", "engaged"),
        ("Happy to talk. Are you free on Tuesday?", "meeting_requested", "engaged"),
        ("Could you send me your pitch deck?", "deck_requested", "engaged"),
        ("Please share more information", "question", "engaged"),
        ("We are not currently investing", "not_now", "nurture"),
        ("Not interested, thank you", "negative", "passed"),
        ("Please contact my colleague Asha", "referred", "engaged"),
        ("I have left the firm", "wrong_person", "contacted"),
        ("Noted.", "unclear", "contacted"),
    ],
)
async def test_what_follows_each_kind_of_reply(company, maker, text, kind, stage):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    person = await make_person(team, firm)
    message = await make_message(team, person, target)
    await ok(founder.post(f"{API}/messages/{message['id']}/approve"))
    await ok(founder.post(f"{API}/messages/{message['id']}/reserve-send"))
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    mailbox.reply("t1", text, "partner@fund.example")
    assert await read_mail(maker, mailbox, settings) == {"recorded": 1}

    brief = await ok(team.get(f"{API}/targets/{target['id']}"))
    assert brief["target"]["stage"] == stage
    reply = next(a for a in brief["timeline"] if a["kind"] == "email_reply")
    assert reply["reply_class"] == kind
    tasks = (await ok(team.get("/api/tasks?scope=all")))["items"]
    task = next(t for t in tasks if t["kind"] == "reply")
    assert ("Suggested answer" in task["description"]) == (kind != "unclear")

    answer = team.post(f"{API}/replies/{reply['id']}/answer")
    if kind == "unclear":
        await refused(answer, "nothing to answer")
        # A person can say what it meant, and the rest follows.
        fix = {"reply_class": "meeting_requested"}
        await ok(team.post(f"{API}/replies/{reply['id']}/meaning", json=fix))
        brief = await ok(team.get(f"{API}/targets/{target['id']}"))
        assert brief["target"]["stage"] == "engaged"
        return
    drafted = await ok(answer)
    assert (drafted["state"], drafted["is_reply"]) == ("draft", True)
    assert drafted["subject"].startswith("Re: ")
    if "[" in SUGGESTED[ReplyClass(kind)]:
        await refused(founder.post(f"{API}/messages/{drafted['id']}/approve"), "square brackets")
        body = {"body_text": "Dear Test Partner,\n\nThank you. Tuesday at 11:00 works."}
        await ok(team.patch(f"{API}/messages/{drafted['id']}", json=body))
    # An answer need not wait for days, but it does need approval.
    await refused(founder.post(f"{API}/messages/{drafted['id']}/reserve-send"), "approv")
    await ok(founder.post(f"{API}/messages/{drafted['id']}/approve"))
    await ok(founder.post(f"{API}/messages/{drafted['id']}/reserve-send"))
    await worker_run(maker, mailbox, settings)
    assert mailbox.sent[1].extras["thread_id"] == "t1"


async def test_asking_for_an_introduction_does_not_touch_the_investor(company, maker):
    team, founder = await company("fundraising"), await company("founder")
    round_, _, target = await make_target(team)
    body = {"name": "A Friend", "website": "friend.example", "source_url": "https://x.example"}
    friends = await ok(team.post(f"{API}/investors", json=body))
    friend = await make_person(team, friends, full_name="A Friend", work_email="a@friend.example")
    message = await make_message(team, friend, target, "warm_intro_request")
    assert "Test Ventures" in message["subject"]
    await ok(founder.post(f"{API}/messages/{message['id']}/approve"))
    await ok(founder.post(f"{API}/messages/{message['id']}/reserve-send"))
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    mailbox.reply("t1", "Not interested", "a@friend.example")
    await read_mail(maker, mailbox, settings)
    shown = await ok(team.get(f"{API}/targets/{target['id']}"))
    assert shown["target"]["stage"] == target["stage"]
    assert round_["id"] == target["round_id"]


async def test_the_twelve_purposes_offer_a_choice(company):
    team = await company("fundraising")
    _, firm, target = await make_target(team)
    person = await make_person(team, firm, linkedin_url="https://www.linkedin.com/in/example")
    who = f"person_id={person['id']}&target_id={target['id']}"
    from src.investors.outreach import Purpose

    assert len(Purpose) == 12
    for purpose in Purpose:
        choice = await ok(team.get(f"{API}/message-options?{who}&purpose={purpose.value}"))
        assert len(choice["subjects"]) >= 2 and len(choice["openings"]) >= 2
        assert "{" not in str(choice["subjects"] + choice["openings"])
    body = {"person_id": person["id"], "target_id": target["id"]}
    chosen = {**body, "purpose": "introduction", "subject_choice": 1, "opening_choice": 1}
    message = await ok(team.post(f"{API}/messages", json=chosen))
    assert message["subject"].startswith("Industrial painting drones")
    # There is no conversation to answer yet.
    await ok(team.patch(f"{API}/messages/{message['id']}", json={"subject": "Hello"}))
    other = await make_person(team, firm, full_name="Other", work_email="other@fund.example")
    for purpose in ("negotiation", "diligence_response", "clarification", "post_meeting"):
        wrong = {"person_id": other["id"], "target_id": target["id"], "purpose": purpose}
        await refused(team.post(f"{API}/messages", json=wrong), "has not written to us")
    # LinkedIn is a task with the link and a text, done by hand.
    await ok(team.post(f"{API}/linkedin", json=body))
    task = (await ok(team.get("/api/tasks?scope=all")))["items"][0]
    assert task["kind"] == "linkedin" and "linkedin.com/in/example" in task["description"]


async def test_only_cleared_files_are_attached_and_sent(company, maker):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    message = await make_message(team, await make_person(team, firm), target)
    url = f"{API}/messages/{message['id']}"
    upload = f"{API}/files?title=Deck&category=pitch&filename=deck.pdf"
    file = await ok(team.post(upload, content=b"%PDF-1.4 a deck"))
    attach = {"file_ids": [file["id"]]}
    await refused(team.put(f"{url}/attachments", json=attach), "not cleared")
    await ok(founder.post(f"{API}/files/{file['id']}/access", json={"access": "investors"}))

    await ok(founder.post(f"{url}/approve"))
    changed = await ok(team.put(f"{url}/attachments", json=attach))
    assert changed["state"] == "draft"
    await ok(founder.post(f"{url}/approve"))
    await ok(founder.post(f"{url}/reserve-send"))
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert mailbox.sent[0].extras["attachments"] == [("deck.pdf", b"%PDF-1.4 a deck")]


async def test_a_withdrawn_file_stops_the_message(company, maker):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    message = await make_message(team, await make_person(team, firm), target)
    url = f"{API}/messages/{message['id']}"
    file = await ok(
        team.post(f"{API}/files?title=Deck&category=pitch&filename=d.pdf", content=b"%PDF")
    )
    await ok(founder.post(f"{API}/files/{file['id']}/access", json={"access": "investors"}))
    await ok(team.put(f"{url}/attachments", json={"file_ids": [file["id"]]}))
    await ok(founder.post(f"{url}/approve"))
    await ok(founder.post(f"{url}/reserve-send"))
    await ok(founder.post(f"{API}/files/{file['id']}/withdraw", json={"reason": "Out of date"}))
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert mailbox.sent == []
    async with maker() as s:
        assert "no longer cleared" in (await s.scalar(select(SendLedger))).error_detail


async def test_a_sequence_on_days_0_4_9_and_16_then_nurture(company, maker):
    team, founder = await company("fundraising"), await company("founder")
    round_ = await make_round(team)
    _, firm, target = await make_target(team, round_=round_)
    person = await make_person(team, firm)
    presets = (await ok(team.get("/api/campaigns/templates")))["investors"]["templates"]
    assert len(presets) == 6
    preset = next(p for p in presets if p["name"] == "Grant and programme enquiries")
    assert [s.get("wait_days", 0) for s in preset["steps"]] == [0, 4, 5, 7]
    body = {
        "name": "Programmes",
        "audience": "investors",
        "round_id": round_["id"],
        "sender_name": "A Sender",
        "steps": preset["steps"],
        "then_nurture": True,
    }
    campaign = await ok(team.post("/api/campaigns", json=body))
    url = f"/api/campaigns/{campaign['id']}"
    chosen = [{"person_id": person["id"], "about_id": target["id"]}]
    await ok(team.post(f"{url}/people", json={"people": chosen}))
    await approve(founder, await ok(team.post(f"{url}/submit")))
    await ok(team.post(f"{url}/start"))
    mailbox = Mailbox()
    for sent in range(1, 5):
        await worker_run(maker, mailbox, settings)
        assert len(mailbox.sent) == sent
        if sent < 4:
            await back_date(maker, timedelta(days=30))
    # They get a week to answer the last one.
    soon = datetime.now(UTC).replace(hour=6, minute=0) + timedelta(days=1)
    while soon.weekday() > 4:
        soon += timedelta(days=1)
    assert await worker_run(maker, mailbox, settings, now=soon) == {"waiting": 1}
    await back_date(maker, timedelta(days=30))
    await worker_run(maker, mailbox, settings, now=soon)
    async with maker() as s:
        assert (await s.get(InvestorTarget, target["id"])).stage == "nurture"


async def test_an_unwanted_draft_can_be_withdrawn_but_a_sent_message_cannot(company, maker):
    sales, manager = await company("sales"), await company("sales_manager")
    account, lead = await make_lead(sales)
    contact = await make_contact(sales, account)
    draft = {"contact_id": contact["id"], "lead_id": lead["id"], "purpose": "introduction"}
    url = "/api/sales/messages"
    first = await ok(sales.post(url, json=draft))
    await refused(sales.post(url, json=draft), "has not gone out yet")
    reason = {"reason": "Wrong tone"}
    shown = await ok(sales.post(f"{url}/{first['id']}/withdraw", json=reason))
    assert shown["state"] == "cancelled"
    await refused(sales.post(f"{url}/{first['id']}/withdraw", json=reason), "cannot be withdrawn")
    # Queued, it can still be stopped, and the worker then leaves it alone.
    second = await ok(sales.post(url, json=draft))
    for step in ("approve", "reserve-send"):
        await ok(manager.post(f"{url}/{second['id']}/{step}"))
    await ok(sales.post(f"{url}/{second['id']}/withdraw", json=reason))
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert mailbox.sent == []
    third = await ok(sales.post(url, json=draft))
    for step in ("approve", "reserve-send"):
        await ok(manager.post(f"{url}/{third['id']}/{step}"))
    await worker_run(maker, mailbox, settings)
    assert len(mailbox.sent) == 1
    await refused(sales.post(f"{url}/{third['id']}/withdraw", json=reason), "cannot be withdrawn")
