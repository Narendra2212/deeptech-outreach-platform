"""The five workflows release 1 must do, from end to end.

Everything is invented. The web, the search engine and the mailbox are stand-ins,
and nothing here can reach a real service.
"""

import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from src.config.constants import DispatchStatus, MessageState
from src.core.models import WorkItem
from src.dashboard.backend.main import settings
from src.database.models import OutreachMessage, SendLedger
from src.integrations.gmail import OutreachDispatcher
from src.investors.desk import InvestorDesk
from src.sales.leadgen import LeadFinder
from tests.integration.conftest import requires_db
from tests.integration.helpers import (
    SOURCE,
    TODAY,
    Mailbox,
    approve,
    back_date,
    ok,
    read_mail,
    refused,
    site,
    worker_run,
)

pytestmark = [pytest.mark.integration, requires_db]

F, S, G, C = "/api/fundraising", "/api/sales", "/api/grants", "/api/campaigns"
STEPS = [
    {"subject": "For {{organisation}}", "body": "I am writing to {{organisation}}."},
    {"wait_days": 4, "body": "Is this of interest?"},
]


@pytest.fixture
def web(monkeypatch):
    """A search engine and websites of our own."""

    def use(hits, **pages):
        class Search:
            async def search(self, query, num_results):
                return [SimpleNamespace(**h) for h in hits]

        monkeypatch.setattr("src.search_engines.manager.licensed_search", lambda: Search())
        for method in (InvestorDesk.research, LeadFinder.research):
            monkeypatch.setitem(method.__kwdefaults__, "read", site(**pages))

    return use


async def agent(client, key, **inputs):
    done = await ok(client.post(f"/api/agents/registry/{key}/run", json={"inputs": inputs}))
    assert done["state"] == "succeeded"
    return done["result"]


async def tiles(client):
    return {t["label"]: t["value"] for t in (await ok(client.get("/api/overview")))["tiles"]}


async def started(author, approver, audience, name, people, **values):
    body = {"name": name, "audience": audience, "sender_name": "A Sender", "steps": STEPS,
            **values}  # fmt: skip
    campaign = await ok(author.post(C, json=body))
    url = f"{C}/{campaign['id']}"
    added = await ok(author.post(f"{url}/people", json={"people": people}))
    await approve(approver, await ok(author.post(f"{url}/submit")))
    await ok(author.post(f"{url}/start"))
    return url, added


async def test_a_investor_fundraising(company, maker, web):
    team, founder = await company("fundraising"), await company("founder")
    home = """<title>Orchid Ventures</title><p>We are a venture fund. We invest in robotics at seed.
    Write to <a href="mailto:hello@orchid.example">us</a></p>"""
    hit = {"url": "https://orchid.example/", "title": "Orchid Ventures", "snippet": "A fund"}
    web([hit], home=home)
    body = {"name": "Seed", "stage": "seed", "target_amount": "50000000.00",
            "sectors": ["robotics"], "country": "India"}  # fmt: skip
    round_ = await ok(team.post(f"{F}/rounds", json=body))
    await ok(team.post(f"{F}/rounds/{round_['id']}/status", json={"status": "active"}))

    # Discover, which adds it to the round. Research. Score.
    found = await agent(team, "investor-discovery", round_id=round_["id"])
    assert [line["text"] for line in found["lines"]] == ["Orchid Ventures"]
    [firm] = (await ok(team.get(f"{F}/investors")))["items"]
    read = await agent(team, "investor-research", firm_id=firm["id"])
    assert read["saved"]["facts"] == 2
    shown = await ok(team.get(f"{F}/investors/{firm['id']}"))
    target = shown["targets"][0]
    for fact in shown["facts"]:
        await ok(team.post(f"{F}/facts/{fact['id']}/judge", json={"verified": True}))
    scored = await agent(team, "investor-scoring", target_id=target["id"])
    assert "of 100" in scored["summary"] and len(scored["lines"]) > 3

    # Write to a recorded person. Nothing leaves before a person approves.
    person = {"full_name": "Asha Test", "work_email": "asha@orchid.example",
              "lawful_basis": "published_business_contact", "last_verified_on": TODAY,
              "source_url": "https://orchid.example/team"}  # fmt: skip
    person = await ok(team.post(f"{F}/investors/{firm['id']}/people", json=person))
    given = {"target_id": target["id"], "person_id": person["id"]}
    draft = await agent(team, "investor-writer", purpose="introduction", **given)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert mailbox.sent == [], "an unapproved draft stays here"
    await ok(
        team.post(f"{F}/messages/{draft['message_id']}/withdraw", json={"reason": "By campaign"})
    )
    chosen = [{"person_id": person["id"], "about_id": target["id"]}]
    url, _ = await started(
        team, founder, "investors", "Seed investors", chosen, round_id=round_["id"]
    )
    await worker_run(maker, mailbox, settings)
    assert [m.recipient for m in mailbox.sent] == ["asha@orchid.example"]

    # A reply stops the sequence, raises a task and moves the investor on.
    mailbox.reply("t1", "Thanks. Can we schedule a call next week?", "asha@orchid.example")
    await read_mail(maker, mailbox, settings)
    await back_date(maker, timedelta(days=20))
    await worker_run(maker, mailbox, settings)
    assert len(mailbox.sent) == 1
    assert (await ok(team.get(url)))["people"][0]["state"] == "replied"
    brief = await ok(team.get(f"{F}/targets/{target['id']}"))
    [reply] = [a for a in brief["timeline"] if a["reply_class"]]
    assert reply["reply_class"] == "meeting_requested"
    assert brief["target"]["stage"] == "engaged"
    assert (await agent(team, "investor-replies", reply_id=reply["id"]))["lines"]
    async with maker() as s:
        about = WorkItem.subject_id == str(target["id"])
        tasks = list(await s.scalars(select(WorkItem.title).where(about)))
    assert tasks, "someone has to arrange the meeting"

    # The meeting, and the figures that follow from the records.
    times = {"starts_at": "2027-02-01T05:00:00+00:00", "ends_at": "2027-02-01T05:30:00+00:00"}
    meeting = {"target_id": target["id"], "title": "First call", "agenda": "Us", **times}
    meeting = await ok(team.post("/api/meetings", json=meeting))
    await agent(team, "investor-meeting", meeting_id=meeting["id"])
    stands = (await ok(team.get(f"{F}/rounds/{round_['id']}/progress")))["analytics"]
    assert (stands["written_to"], stands["answered"]) == (1, 1)
    front = await tiles(founder)
    assert front["Investor outreach sent"] == 1 and front["Investor replies"] == 1
    assert front["Investor meetings scheduled"] == 1
    assert front["Seed: received"] == "INR 0", "interest is not money"


async def test_b_grant_application(company):
    team, founder = await company("fundraising"), await company("founder")
    closes = date.today() + timedelta(days=40)
    page = f"""Test Automation Grant. Funding of up to Rs. 1.5 crore for robotics and drones.
    Eligibility: 1. The applicant must be incorporated in India. 2. The applicant must be recognised
    as a startup by DPIIT. Application deadline: {closes:%d %B %Y}"""
    body = {"name": "Test Automation Grant", "source_url": "https://funder.example/g",
            "text": page, "country": "India"}  # fmt: skip
    grant = await ok(team.post(f"{G}/found", json=body))
    assert float(grant["funding_max"]) == 15_000_000 and grant["deadline"] == str(closes)

    # Not eligible until the rules are confirmed and the facts are evidenced.
    before = await agent(team, "grant-eligibility", opportunity_id=grant["id"])
    assert "insufficient information" in before["summary"]
    url = f"{G}/found/{grant['id']}"
    for key, value in (("country", "India"), ("dpiit_recognised", True)):
        fact = {"value": value, "status": "verified", "evidence": "Certificate"}
        await ok(founder.put(f"/api/company/profile/{key}", json=fact))
    for rule in (await ok(team.get(url)))["rules"]:
        await ok(team.post(f"{url}/rules/{rule['id']}/confirm", json={}))
    after = await agent(team, "grant-eligibility", opportunity_id=grant["id"])
    assert ": eligible." in after["summary"]
    assert (await tiles(founder))["Qualified grants"] == 1

    # Checklist and a draft that marks what it does not know.
    item = await ok(team.post(f"{G}/applications", json={"opportunity_id": grant["id"]}))
    assert item["checklist"]
    drafted = await agent(team, "grant-application", application_id=item["id"])
    assert "[Describe the team.]" in drafted["text"] and drafted["lines"]
    at = f"{G}/applications/{item['id']}"
    await refused(team.post(f"{at}/request-approval"), "")
    for condition in item["checklist"]:
        await ok(team.put(f"{at}/requirements/{condition['id']}", json={"evidence": "Certificate"}))
    lines = [{"category": "Prototype", "amount": "10000000.00"}]
    await ok(team.put(f"{at}/budget", json={"lines": lines}))
    final = {"funder": "Test Funder", "amount_requested": "10000000.00", "last_verified_on": TODAY,
             "draft": "What we will build, and how success is measured."}  # fmt: skip
    await ok(team.patch(at, json=final))

    # Reviewed by someone else, submitted by a person, and tracked to its end.
    proof = {"submitted_on": TODAY, "reference": "TAG-1", "acknowledgement": "Receipt 1"}
    request = await ok(team.post(f"{at}/request-approval"))
    await refused(team.post(f"{at}/submission", json=proof), "")
    await approve(founder, request)
    assert (await ok(team.post(f"{at}/submission", json=proof)))["state"] == "submitted"
    assert (await tiles(founder))["Grant applications in progress"] == 1
    outcome = {"outcome": "rejected", "note": "Letter of today"}
    assert (await ok(team.post(f"{at}/outcome", json=outcome)))["state"] == "rejected"
    assert (await tiles(founder))["Grant applications in progress"] == 0


async def test_c_b2b_acquisition(company, maker, web):
    sales, manager = await company("sales"), await company("sales_manager")
    home = """<title>Marigold Cement</title><p>Tenders and vendors: write to
    <a href="mailto:purchase@marigold.example">purchase@marigold.example</a></p>
    <a href="/tenders">Tenders</a>"""
    hit = {"url": "https://marigold.example/", "title": "Marigold Cement", "snippet": "Cement"}
    web([hit], home=home)
    segment = {"name": "Cement", "application": "Silo coating", "search_terms": ["cement plants"],
               "geographies": ["Gujarat"]}  # fmt: skip
    segment = await ok(sales.post(f"{S}/segments", json=segment))
    found = await agent(sales, "lead-discovery", segment_id=segment["id"])
    assert found["saved"]["companies"] == 1
    [account] = (await ok(sales.get(f"{S}/accounts")))["items"]
    await agent(sales, "company-research", account_id=account["id"])
    known = await agent(sales, "contact-research", account_id=account["id"])
    assert any("purchase@marigold.example" in line["text"] for line in known["lines"])

    # Qualified on evidence.
    leads = (await ok(sales.get(f"{S}/leads")))["items"]
    if leads:
        lead = leads[0]
    else:
        body = {"account_id": account["id"], "title": "Silo coating", **SOURCE}
        lead = await ok(sales.post(f"{S}/leads", json=body))
    for criterion in ("industry", "application", "use_case", "geography", "procurement_readiness",
                      "technical_feasibility", "decision_maker_access"):  # fmt: skip
        body = {"criterion": criterion, "rating": 4, "basis": "Visit notes"}
        await ok(sales.post(f"{S}/leads/{lead['id']}/assessments", json=body))
    await ok(sales.post(f"{S}/leads/{lead['id']}/stage", json={"stage": "qualified"}))
    assert "of 100" in (await agent(sales, "lead-qualification", lead_id=lead["id"]))["summary"]

    contact = {"full_name": "Purchase Office", "email": "purchase@marigold.example",
               "lawful_basis": "published_business_contact", "last_verified_on": TODAY,
               "source_url": "https://marigold.example/"}  # fmt: skip
    contact = await ok(sales.post(f"{S}/accounts/{account['id']}/contacts", json=contact))
    chosen = [{"person_id": contact["id"], "about_id": lead["id"]}]
    url, _ = await started(sales, manager, "customers", "Cement", chosen)
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert "Marigold Cement" in mailbox.sent[0].subject
    mailbox.reply("t1", "Interested. Please send a quote.", "purchase@marigold.example")
    await read_mail(maker, mailbox, settings)
    await back_date(maker, timedelta(days=30))
    await worker_run(maker, mailbox, settings)
    assert len(mailbox.sent) == 1, "the follow-up stopped"
    assert (await ok(sales.get(url)))["results"]["interested"] == 1

    # A deal, a meeting, a scope from what was recorded, and a proposal.
    deal = await ok(sales.post(f"{S}/leads/{lead['id']}/convert"))
    times = {"starts_at": "2027-02-01T05:00:00+00:00", "ends_at": "2027-02-01T05:30:00+00:00"}
    meeting = {"opportunity_id": deal["id"], "title": "Visit", "agenda": "Silos", **times}
    await ok(sales.post("/api/meetings", json=meeting))
    need = {"description": "Coat four silos", "source": "Reply", "opportunity_id": deal["id"]}
    await ok(sales.post(f"{S}/needs", json=need))
    scope = await agent(sales, "proposal", opportunity_id=deal["id"])
    assert "Coat four silos" in scope["text"]
    assert "No site assessment is finished" in scope["warnings"]
    product = {"sku": "SVC-1", "name": "Coating", "unit": "Nos", "list_price": "100000.00",
               "tax_rate": "18"}  # fmt: skip
    reply = await manager.post(f"{S}/products", json=product)
    assert reply.status_code == 201, reply.text
    paper = {"kind": "commercial_proposal", "title": "Silo coating", "scope": scope["text"],
             "valid_until": str(date.today() + timedelta(days=30)),
             "lines": [{"product_id": reply.json()["id"], "quantity": "4"}]}  # fmt: skip
    paper = await ok(sales.post(f"{S}/opportunities/{deal['id']}/documents", json=paper))
    assert paper["net_total"] == "400000.00" and paper["state"] == "draft"
    patch = {"expected_value": "400000.00", "version": deal.get("version")}
    patch = {k: v for k, v in patch.items() if v is not None}
    await ok(sales.patch(f"{S}/opportunities/{deal['id']}", json=patch))
    front = await tiles(sales)
    assert front["Sales pipeline value"] == "INR 400,000"
    assert front["Client replies"] == 1 and front["Client meetings scheduled"] == 1


async def test_d_nobody_is_written_to_twice(company, maker):
    sales, manager = await company("sales"), await company("sales_manager")
    listing = "name,domain,contact,email\n" + "".join(
        f"Plant {n},plant{n}.example,Person {n},p{n}@plant{n}.example\n" for n in range(4)
    )
    body = {"filename": "list.csv", "content": listing, "commit": True}
    await ok(sales.post(f"{S}/imports/accounts", json=body))
    again = await ok(sales.post(f"{S}/imports/accounts", json=body))
    assert again["created"] == 0
    accounts = (await ok(sales.get(f"{S}/accounts")))["items"]
    assert len(accounts) == 4

    chosen = []
    for account in sorted(accounts, key=lambda a: a["name"]):
        n = account["name"][-1]
        shown = await ok(sales.get(f"{S}/accounts/{account['id']}"))
        email = f"p{n}@plant{n}.example"
        person = {"full_name": f"Person {n}", "email": email, "last_verified_on": TODAY,
                  "lawful_basis": "published_business_contact", **SOURCE}  # fmt: skip
        held = [c for c in shown["contacts"] if c["email"] == email]
        if held:
            await ok(sales.patch(f"{S}/contacts/{held[0]['id']}", json=person))
            contact = held[0]
        else:
            contact = await ok(sales.post(f"{S}/accounts/{account['id']}/contacts", json=person))
        reply = await sales.post(f"{S}/accounts/{account['id']}/contacts", json=person)
        assert reply.status_code == 409, "the same address twice at one company"
        lead = {"account_id": account["id"], "title": "Coating", **SOURCE}
        lead = await ok(sales.post(f"{S}/leads", json=lead))
        for criterion in ("industry", "application", "use_case", "geography",
                          "procurement_readiness", "technical_feasibility",
                          "decision_maker_access"):  # fmt: skip
            rated = {"criterion": criterion, "rating": 4, "basis": "Notes"}
            await ok(sales.post(f"{S}/leads/{lead['id']}/assessments", json=rated))
        await ok(sales.post(f"{S}/leads/{lead['id']}/stage", json={"stage": "qualified"}))
        chosen.append({"person_id": contact["id"], "about_id": lead["id"]})

    # A second campaign to the same people is refused, before and after the first has sent.
    await started(sales, manager, "customers", "One", chosen)
    second = {"name": "Two", "audience": "customers", "sender_name": "A Sender", "steps": STEPS}
    second = f"{C}/{(await ok(sales.post(C, json=second)))['id']}/people"
    await refused(sales.post(second, json={"people": chosen}), "has not gone out yet")
    # Delivered by three workers at once.
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)

    async def deliver():
        async with maker() as s:
            await OutreachDispatcher(s, mailbox).run()
            await s.commit()

    await asyncio.gather(deliver(), deliver(), deliver())
    await worker_run(maker, mailbox, settings)
    assert sorted(m.recipient for m in mailbox.sent) == [f"p{n}@plant{n}.example" for n in range(4)]

    # One bounces, one opts out, one says no. Only the fourth hears from us again.
    thread = {m.recipient: f"t{i}" for i, m in enumerate(mailbox.sent, 1)}
    mailbox.reply(thread["p0@plant0.example"], "Address not found", "mailer-daemon@googlemail.com")
    mailbox.reply(thread["p1@plant1.example"], "Please remove me", "p1@plant1.example")
    mailbox.reply(thread["p2@plant2.example"], "Not interested", "p2@plant2.example")
    await read_mail(maker, mailbox, settings)
    assert await read_mail(maker, mailbox, settings) == {"known": 3}
    before = len(mailbox.sent)
    for _ in range(3):
        await back_date(maker, timedelta(days=30))
        await worker_run(maker, mailbox, settings)
    later = {m.recipient for m in mailbox.sent[before:]}
    assert later <= {"p3@plant3.example"}, later
    texts = [(m.recipient, m.body) for m in mailbox.sent]
    assert len(texts) == len(set(texts)), "nobody got the same text twice"

    # By hand is no way round it either.
    for n in (0, 1):
        draft = {"contact_id": chosen[n]["person_id"], "lead_id": chosen[n]["about_id"],
                 "purpose": "introduction"}  # fmt: skip
        assert (await sales.post(f"{S}/messages", json=draft)).status_code == 409

    # The same cause raises one task, however often the job runs.
    async def count():
        async with maker() as s:
            return await s.scalar(select(func.count()).select_from(WorkItem))

    await agent(sales, "task-generator")
    once = await count()
    await agent(sales, "task-generator")
    assert await count() == once
    async with maker() as s:
        rows = await s.execute(
            select(SendLedger.message_id, func.count())
            .where(SendLedger.dispatch_status == DispatchStatus.SENT)
            .group_by(SendLedger.message_id)
        )
        assert all(n == 1 for _, n in rows)
        sent = select(func.count()).where(OutreachMessage.state == MessageState.SENT)
        assert await s.scalar(sent) == len(mailbox.sent)
    await refused(sales.post(second, json={"people": chosen}), "")


async def test_e_every_figure_is_its_own(company):
    team, founder = await company("fundraising"), await company("founder")
    body = {
        "name": "Seed",
        "stage": "seed",
        "target_amount": "50000000.00",
        "sectors": ["robotics"],
    }
    round_ = await ok(team.post(f"{F}/rounds", json=body))
    at = f"{F}/rounds/{round_['id']}"
    await ok(team.post(f"{at}/status", json={"status": "active"}))
    path = ["verbal", "soft_circled", "hard", "signed", "wired"]
    amounts = {}
    for n, last in enumerate(path, 1):
        firm = {"name": f"Fund {n}", **SOURCE}
        firm = await ok(team.post(f"{F}/investors", json=firm))
        target = await ok(team.post(f"{at}/targets", json={"firm_id": firm["id"]}))
        await ok(
            team.patch(f"{F}/targets/{target['id']}", json={"amount_requested": "10000000.00"})
        )
        amounts[last] = f"{n}000000.00"
        money = {"investor_name": f"Fund {n}", "amount": amounts[last], "target_id": target["id"],
                 "status": "verbal"}  # fmt: skip
        held = await ok(team.post(f"{at}/commitments", json=money))
        for status in path[1:n]:
            step = {"status": status, "evidence": "Letter"}
            await ok(team.post(f"{F}/commitments/{held['id']}/status", json=step))

    stands = await ok(team.get(f"{at}/progress"))
    assert stands["target_amount"] == "50000000.00"
    assert stands["amount_requested"] == "50000000.00"
    assert stands["amounts"] == {
        "verbal_interest": amounts["verbal"],
        "soft_circles": amounts["soft_circled"],
        "hard_commitments": amounts["hard"],
        "signed_not_received": amounts["signed"],
        "received": amounts["wired"],
    }
    # The front page and the strategy agent say the same, from the same records.
    front = await tiles(founder)
    assert front["Seed: target"] == "INR 50,000,000"
    assert front["Seed: received"] == "INR 5,000,000"
    assert front["Seed: hard commitments"] == "INR 7,000,000"
    assert front["Seed: soft circles"] == "INR 2,000,000"
    said = " ".join(x["text"] for x in (
        await agent(team, "fundraising-strategy", round_id=round_["id"]))["lines"])  # fmt: skip
    for words in ("received: INR 5,000,000.00", "not yet received: INR 7,000,000.00",
                  "not committed: INR 2,000,000.00", "aloud: INR 1,000,000.00"):  # fmt: skip
        assert words in said
    # An investor who withdraws takes the money out of every figure.
    held = (await ok(team.get(f"{at}/commitments")))["items"]
    signed = next(c for c in held if c["status"] == "signed")
    gone = {"status": "withdrawn", "evidence": "Email"}
    await ok(team.post(f"{F}/commitments/{signed['id']}/status", json=gone))
    assert (await tiles(founder))["Seed: hard commitments"] == "INR 3,000,000"
