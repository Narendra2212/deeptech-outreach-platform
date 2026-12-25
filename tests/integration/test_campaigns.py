"""Email campaigns to customers and investors, with a stand-in mailbox."""

from datetime import timedelta

import pytest

from src.config.constants import DispatchStatus
from src.dashboard.backend.main import settings
from src.database.models import SendLedger
from tests.integration.conftest import requires_db
from tests.integration.helpers import (
    SOURCE,
    TODAY,
    WORKDAY,
    Mailbox,
    approve,
    back_date,
    ok,
    read_mail,
    refused,
    worker_run,
)
from tests.integration.test_sales import make_contact, make_lead, qualify

pytestmark = [pytest.mark.integration, requires_db]

STEPS = [
    {"subject": "{{topic}} at {{organisation}}", "body": "I am writing about {{topic}}."},
    {"wait_days": 5, "body": "Is {{topic}} relevant to you?"},
]


async def people(client, count=1):
    """Qualified leads, each at its own company with one contact."""
    made = []
    for n in range(count):
        account, lead = await make_lead(client, name=f"Example Plant {n}")
        await qualify(client, lead)
        contact = await make_contact(
            client, account, full_name=f"Person {n}", email=f"buyer{n}@plant{n}.example"
        )
        made.append({"person_id": contact["id"], "about_id": lead["id"]})
    return made


async def make_campaign(client, chosen, **values):
    body = {
        "name": "Cement plants",
        "audience": "customers",
        "sender_name": "A Sender",
        "steps": STEPS,
        **values,
    }
    campaign = await ok(client.post("/api/campaigns", json=body))
    if chosen:
        await ok(client.post(f"/api/campaigns/{campaign['id']}/people", json={"people": chosen}))
    return campaign


async def running(company, count=1, **values):
    """A started campaign, the person who made it and the one who approved it."""
    sales, manager = await company("sales"), await company("sales_manager")
    campaign = await make_campaign(sales, await people(sales, count), **values)
    url = f"/api/campaigns/{campaign['id']}"
    await approve(manager, await ok(sales.post(f"{url}/submit")))
    await ok(sales.post(f"{url}/start"))
    return sales, manager, url


async def test_a_campaign_from_draft_to_reply(company, maker):
    sales, _, url = await running(company)
    mailbox = Mailbox()

    assert await worker_run(maker, mailbox, settings) == {"queued": 1}
    first = mailbox.sent[0]
    assert (first.recipient, first.subject) == (
        "buyer0@plant0.example",
        "Silo coating at Example Plant 0",
    )
    assert "Dear Person 0," in first.body
    assert "reply STOP" in first.body

    # Not yet due, then due once the days have passed, in the same conversation.
    assert await worker_run(maker, mailbox, settings) == {"waiting": 1}
    await back_date(maker, timedelta(days=30))
    await worker_run(maker, mailbox, settings)
    assert mailbox.sent[1].subject == "Re: Silo coating at Example Plant 0"
    assert mailbox.sent[1].extras["thread_id"] == "t1"
    assert mailbox.sent[1].extras["references"] == "<m1@example.com>"

    mailbox.reply("t1", "Interested. Can we talk?", "buyer0@plant0.example")
    assert await read_mail(maker, mailbox, settings) == {"recorded": 1}
    assert await read_mail(maker, mailbox, settings) == {"known": 1}

    shown = await ok(sales.get(url))
    assert shown["people"][0]["state"] == "replied"
    assert (shown["results"]["sent"], shown["results"]["replied"]) == (2, 1)
    assert shown["results"]["interested"] == 1
    leads = await ok(sales.get("/api/sales/leads"))
    assert leads["items"][0]["stage"] == "engaged"
    assert await worker_run(maker, mailbox, settings) == {"finished": 1}


async def test_an_answer_stops_the_follow_up(company, maker):
    sales, _, url = await running(company)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    mailbox.reply("t1", "Not interested", "buyer0@plant0.example")
    await read_mail(maker, mailbox, settings)
    await back_date(maker, timedelta(days=30))
    await worker_run(maker, mailbox, settings)
    assert len(mailbox.sent) == 1
    assert (await ok(sales.get(url)))["state"] == "finished"


async def test_an_automatic_answer_does_not(company, maker):
    await running(company)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    mailbox.reply("t1", "I am travelling", "buyer0@plant0.example", is_automatic=True)
    await read_mail(maker, mailbox, settings)
    await back_date(maker, timedelta(days=30))
    await worker_run(maker, mailbox, settings)
    assert len(mailbox.sent) == 2


async def test_opting_out_suppresses_everywhere(company, maker):
    sales, manager, url = await running(company)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    mailbox.reply("t1", "Please remove me", "buyer0@plant0.example")
    await read_mail(maker, mailbox, settings)
    listed = (await ok(sales.get("/api/suppressions")))["items"]
    assert listed[0]["normalized_value"] == "buyer0@plant0.example"
    assert (await ok(sales.get(url)))["results"]["opted_out"] == 1
    # Nobody here can undo their own request on their behalf.
    lift = manager.post(f"/api/suppressions/{listed[0]['id']}/lift", json={"reason": "Oops"})
    await refused(lift, "asked not to be contacted")


async def test_the_daily_limit_holds_across_runs(company, maker):
    await running(company, count=3, daily_limit=2)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert len(mailbox.sent) == 2
    async with maker() as s:
        for n in (1, 2):
            entry = await s.get(SendLedger, n)
            entry.reserved_at = WORKDAY.replace(tzinfo=None)
        await s.commit()
    await worker_run(maker, mailbox, settings)
    assert len(mailbox.sent) == 2
    await worker_run(maker, mailbox, settings, now=WORKDAY + timedelta(days=1))
    assert len(mailbox.sent) == 3


async def test_the_company_wide_limit_holds(company, maker, monkeypatch):
    monkeypatch.setattr(settings, "outreach_daily_limit", 1)
    await running(company, count=2)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert len(mailbox.sent) == 1


@pytest.mark.parametrize("away", [timedelta(hours=12), timedelta(days=3)])
async def test_nothing_goes_out_at_night_or_at_weekends(company, maker, away):
    await running(company)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings, now=WORKDAY + away)
    assert mailbox.sent == []


async def test_pausing_holds_even_what_is_queued(company, maker):
    from src.outreach.campaigns import run_due

    sales, manager, url = await running(company)
    async with maker() as s:
        await run_due(s, settings, now=WORKDAY)
        await s.commit()
    await ok(sales.post(f"{url}/pause", json={"reason": "Wrong attachment"}))
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert mailbox.sent == []
    await refused(sales.post(f"{url}/resume"), "sales.approve", 403)
    await ok(manager.post(f"{url}/resume"))
    await worker_run(maker, mailbox, settings)
    assert len(mailbox.sent) == 1


async def test_cancelling_withdraws_what_has_not_gone(company, maker):
    sales, _, url = await running(company, count=2)
    await ok(sales.post(f"{url}/cancel", json={"reason": "Changed our minds"}))
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert mailbox.sent == []
    shown = await ok(sales.get(url))
    assert {m["state"] for p in shown["people"] for m in p["messages"]} == {"cancelled"}


async def test_many_bounces_pause_it(company, maker):
    sales, _, url = await running(company, count=4)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    for n in range(1, 4):
        mailbox.reply(f"t{n}", "Address not found", "mailer-daemon@googlemail.com")
    await read_mail(maker, mailbox, settings)
    assert await worker_run(maker, mailbox, settings) == {"paused": 1}
    shown = await ok(sales.get(url))
    assert "3 of 4 addresses bounced" in shown["paused_reason"]


async def test_an_unclear_send_is_never_repeated(company, maker):
    sales, _, url = await running(company)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    async with maker() as s:
        entry = await s.get(SendLedger, 1)
        entry.dispatch_status = DispatchStatus.AMBIGUOUS
        await s.commit()
    await back_date(maker, timedelta(days=30))
    assert await worker_run(maker, mailbox, settings) == {"unclear": 1}
    assert len(mailbox.sent) == 1
    tasks = await ok(sales.get("/api/tasks?scope=all"))
    assert "Did our message reach" in str(tasks)
    # A person looks in the Sent folder and says that it did go.
    message = (await ok(sales.get("/api/sales/messages")))["items"][-1]
    settle = {"sent": True, "note": "It is in the Sent folder"}
    await ok(sales.post(f"/api/sales/messages/{message['id']}/settle", json=settle))
    assert (await ok(sales.get(url)))["results"]["sent"] == 1


# -- approval ------------------------------------------------------------------------


async def test_it_cannot_start_unapproved_or_be_approved_by_its_author(company):
    manager = await company("sales_manager")
    campaign = await make_campaign(manager, await people(manager))
    url = f"/api/campaigns/{campaign['id']}"
    await refused(manager.post(f"{url}/start"), "Send it for approval first")
    request = await ok(manager.post(f"{url}/submit"))
    await refused(manager.post(f"{url}/start"), "approv")
    decision = manager.post(f"/api/approvals/{request['id']}/decision", json={"approve": True})
    assert (await decision).status_code in (403, 409)


async def test_reopening_makes_the_old_approval_useless(company, maker):
    sales, manager = await company("sales"), await company("sales_manager")
    campaign = await make_campaign(sales, await people(sales))
    url = f"/api/campaigns/{campaign['id']}"
    await approve(manager, await ok(sales.post(f"{url}/submit")))
    await ok(sales.post(f"{url}/reopen"))
    changed = [{"subject": "Something else", "body": "New words"}]
    await ok(sales.patch(url, json={"steps": changed}))
    await ok(sales.post(f"{url}/submit"))
    await refused(sales.post(f"{url}/start"), "approv")


async def test_single_messages_of_a_campaign_cannot_be_approved_or_edited(company):
    sales, manager = await company("sales"), await company("sales_manager")
    campaign = await make_campaign(sales, await people(sales))
    await ok(sales.post(f"/api/campaigns/{campaign['id']}/submit"))
    message = (await ok(sales.get("/api/sales/messages")))["items"][0]
    url = f"/api/sales/messages/{message['id']}"
    await refused(manager.post(f"{url}/approve"), "approved as a whole")
    await refused(sales.patch(url, json={"subject": "x"}), "campaign's text")


# -- who and what --------------------------------------------------------------------


async def test_people_who_may_not_be_written_to_are_listed_with_the_reason(company):
    sales = await company("sales")
    account, lead = await make_lead(sales)
    await qualify(sales, lead)
    await make_contact(sales, account, full_name="No basis", email="a@x.example",
                       lawful_basis="none")  # fmt: skip
    await make_contact(sales, account, full_name="No address", email=None)
    blocked = await make_contact(sales, account, full_name="Blocked", email="b@x.example")
    stop = {"scope": "email", "value": "B@x.example", "reason": "Asked by phone"}
    await ok(sales.post("/api/suppressions", json=stop))
    campaign = await make_campaign(sales, [])
    url = f"/api/campaigns/{campaign['id']}"
    found = {c["name"]: c["problem"] for c in (await ok(sales.get(f"{url}/candidates")))["items"]}
    assert "lawful basis" in found["No basis"]
    assert "no email address" in found["No address"]
    assert "Asked by phone" in found["Blocked"]
    chosen = {"people": [{"person_id": blocked["id"], "about_id": lead["id"]}]}
    await refused(sales.post(f"{url}/people", json=chosen), "Do not contact")


async def test_a_gap_in_the_records_is_never_sent_as_a_blank(company):
    sales = await company("sales")
    chosen = await people(sales)
    steps = [{"subject": "Hello", "body": "{{note}} {{proof}}"}]
    campaign = await make_campaign(sales, chosen, steps=steps)
    url = f"/api/campaigns/{campaign['id']}"
    await refused(sales.post(f"{url}/submit"), "Nothing recorded for: note, proof")


@pytest.mark.parametrize(
    ("steps", "words"),
    [
        ([{"subject": "Hi", "body": "{{salary}}"}], "is not a field"),
        ([{"body": "No subject"}], "needs a subject"),
        ([STEPS[0], {"wait_days": 1, "body": "Again"}], "Leave at least"),
    ],
)
async def test_unusable_text_is_refused(company, steps, words):
    sales = await company("sales")
    body = {"name": "n", "audience": "customers", "sender_name": "S", "steps": steps}
    await refused(sales.post("/api/campaigns", json=body), words)


async def test_commitments_in_the_text_are_pointed_out_to_the_approver(company):
    sales = await company("sales")
    steps = [{"subject": "Hello", "body": "We guarantee certified results."}]
    campaign = await make_campaign(sales, await people(sales), steps=steps)
    request = await ok(sales.post(f"/api/campaigns/{campaign['id']}/submit"))
    assert "check these commitments" in request["summary"]


async def test_each_side_sees_only_its_own_campaigns(company):
    sales, fundraising = await company("sales"), await company("fundraising")
    campaign = await make_campaign(sales, [])
    assert (await ok(fundraising.get("/api/campaigns")))["items"] == []
    assert (await fundraising.get(f"/api/campaigns/{campaign['id']}")).status_code == 404
    body = {"name": "n", "audience": "customers", "sender_name": "S", "steps": STEPS}
    assert (await fundraising.post("/api/campaigns", json=body)).status_code == 403
    outsider = await company("compliance")
    assert (await outsider.get("/api/suppressions")).status_code == 403


class Model:
    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    async def complete(self, prompt, *, system):
        self.prompts.append(prompt)
        return self.answer


async def test_a_suggested_sentence_may_not_add_facts(company, monkeypatch):
    sales, manager = await company("sales"), await company("sales_manager")
    steps = [{"subject": "Hello", "body": "{{note}}"}]
    campaign = await make_campaign(sales, await people(sales), steps=steps)
    url = f"/api/campaigns/{campaign['id']}"
    person = (await ok(sales.get(url)))["people"][0]["id"]
    ask = f"{url}/people/{person}/suggest-note"
    where = "src.dashboard.backend.routers.campaigns.get_outreach_model"

    def says(text):
        async def model():
            return Model(text)

        monkeypatch.setattr(where, model)

    says("You saved 40% last year.")
    await refused(sales.post(ask), "not in our records")
    says("NONE")
    await refused(sales.post(ask), "Not enough is recorded")
    says("Your silo coating work is why I am writing.")
    assert (await ok(sales.post(ask)))["note_by"] == "ai"
    request = await ok(sales.post(f"{url}/submit"))
    assert "suggested by AI" in request["summary"]
    assert manager


async def test_a_draft_left_in_gmail_is_not_sent_by_the_worker(company, maker, monkeypatch):
    sales, manager = await company("sales"), await company("sales_manager")
    account, lead = await make_lead(sales)
    contact = await make_contact(sales, account)
    body = {"contact_id": contact["id"], "lead_id": lead["id"], "purpose": "introduction"}
    message = await ok(sales.post("/api/sales/messages", json=body))
    url = f"/api/sales/messages/{message['id']}"
    mailbox = Mailbox()
    monkeypatch.setattr("src.dashboard.backend.routers.sales.mailbox", lambda: mailbox)
    await refused(manager.post(f"{url}/gmail-draft"), "no live approval")
    await ok(manager.post(f"{url}/approve"))
    await ok(manager.post(f"{url}/gmail-draft"))
    await worker_run(maker, mailbox, settings)
    assert (len(mailbox.drafts), len(mailbox.sent)) == (1, 0)
    await ok(sales.post(f"{url}/settle", json={"sent": True, "note": "Sent by hand"}))
    shown = await ok(sales.get(f"/api/sales/accounts/{account['id']}"))
    assert "email_sent" in [a["kind"] for a in shown["activities"]]


# -- investors -------------------------------------------------------------------------


async def test_an_investor_campaign_moves_its_round(company, maker):
    team, founder = await company("fundraising"), await company("founder")
    round_ = await ok(
        team.post(
            "/api/fundraising/rounds",
            json={"name": "Seed", "stage": "seed", "sectors": ["robotics"]},
        )
    )
    firm = await ok(team.post("/api/fundraising/investors", json={"name": "Test Fund", **SOURCE}))
    person = await ok(
        team.post(
            f"/api/fundraising/investors/{firm['id']}/people",
            json={
                "full_name": "Test Partner",
                "work_email": "partner@fund.example",
                "lawful_basis": "published_business_contact",
                "last_verified_on": TODAY,
                **SOURCE,
            },
        )
    )
    target = await ok(
        team.post(f"/api/fundraising/rounds/{round_['id']}/targets", json={"firm_id": firm["id"]})
    )
    steps = [{"subject": "{{company}}: {{round}} round", "body": "Is this relevant?"}]
    campaign = await make_campaign(
        team,
        [{"person_id": person["id"], "about_id": target["id"]}],
        audience="investors",
        round_id=round_["id"],
        steps=steps,
    )
    url = f"/api/campaigns/{campaign['id']}"
    await approve(founder, await ok(team.post(f"{url}/submit")))
    await ok(team.post(f"{url}/start"))
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert mailbox.sent[0].recipient == "partner@fund.example"
    brief = await ok(team.get(f"/api/fundraising/targets/{target['id']}"))
    assert brief["target"]["stage"] == "contacted"
    assert brief["timeline"][0]["kind"] == "email_sent"
    mailbox.reply("t1", "Happy to talk", "partner@fund.example")
    await read_mail(maker, mailbox, settings)
    assert (await ok(team.get(url)))["results"]["interested"] == 1
    progress = await ok(team.get(f"/api/fundraising/rounds/{round_['id']}/progress"))
    assert (progress["analytics"]["written_to"], progress["analytics"]["answered"]) == (1, 1)
