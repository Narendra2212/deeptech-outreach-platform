"""Raising a round, from finding an investor to money received.

Invented investors, fixture web pages and a stand-in mailbox throughout.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from src.dashboard.backend.main import settings
from src.database.models import InvestorFirm, InvestorMeeting
from src.database.types import utcnow
from tests.integration.conftest import requires_db
from tests.integration.helpers import (
    SOURCE,
    TODAY,
    Mailbox,
    approve,
    ok,
    read_mail,
    refused,
    site,
    worker_run,
)

pytestmark = [pytest.mark.integration, requires_db]

API = "/api/fundraising"
HOME = """<title>Test Ventures</title><p>We are a venture fund. We invest in robotics and
drones at seed and Series A.</p><p>Write to <a href="mailto:pitch@fund.example">us</a></p>"""


async def make_round(client, **values):
    body = {
        "name": "Seed 2027",
        "stage": "seed",
        "target_amount": "50000000.00",
        "sectors": ["robotics"],
        "country": "India",
        **values,
    }
    return await ok(client.post(f"{API}/rounds", json=body))


async def make_target(client, name="Test Ventures", round_=None):
    round_ = round_ or await make_round(client)
    body = {"name": name, "website": "fund.example", **SOURCE}
    firm = await ok(client.post(f"{API}/investors", json=body))
    target = await ok(
        client.post(f"{API}/rounds/{round_['id']}/targets", json={"firm_id": firm["id"]})
    )
    return round_, firm, target


async def make_person(client, firm, **values):
    body = {
        "full_name": "Test Partner",
        "work_email": "partner@fund.example",
        "lawful_basis": "published_business_contact",
        "last_verified_on": TODAY,
        **SOURCE,
        **values,
    }
    return await ok(client.post(f"{API}/investors/{firm['id']}/people", json=body))


async def make_message(client, person, target, purpose="introduction"):
    body = {"person_id": person["id"], "target_id": target["id"], "purpose": purpose}
    return await ok(client.post(f"{API}/messages", json=body))


async def research(maker, firm, pages):
    """The same call the route makes, reading fixture pages."""
    from src.core.identity import Principal
    from src.core.permissions import ALL_PERMISSIONS
    from src.investors.desk import InvestorDesk

    async with maker() as s:
        desk = InvestorDesk(s, Principal("p", ALL_PERMISSIONS, verified=True), settings)
        result = await desk.research(await s.get(InvestorFirm, firm["id"]), read=pages)
        await s.commit()
    return result


async def test_the_whole_way_from_research_to_money(company, maker, monkeypatch):
    team, founder = await company("fundraising"), await company("founder")
    round_, firm, target = await make_target(team)
    await ok(team.post(f"{API}/rounds/{round_['id']}/status", json={"status": "active"}))

    # Research: found, quoted, and unverified until someone has looked.
    found = await research(maker, firm, site(home=HOME))
    assert set(found["facts_added"]) == {"sectors", "stages"}
    assert found["emails"][0]["address"] == "pitch@fund.example"
    facts = (await ok(team.get(f"{API}/investors/{firm['id']}")))["facts"]
    assert [f["is_verified"] for f in facts] == [False, False]
    assert "robotics" in facts[0]["excerpt"]

    # Score: verified evidence counts for more.
    url = f"{API}/targets/{target['id']}"
    before = (await ok(team.post(f"{url}/score")))["target"]["fit_score"]
    for fact in facts:
        await ok(team.post(f"{API}/facts/{fact['id']}/judge", json={"verified": True}))
    after = (await ok(team.post(f"{url}/score")))["target"]
    assert after["fit_score"] > before
    assert after["fit_rationale"]

    # Draft, approve, leave in Gmail, sent by hand.
    person = await make_person(team, firm)
    message = await make_message(team, person, target)
    assert "I understand Test Ventures invests in" in message["body_text"]
    assert "Dear Test Partner," in message["body_text"]
    mailbox = Mailbox()
    monkeypatch.setattr("src.dashboard.backend.routers.fundraising.mailbox", lambda: mailbox)
    message_url = f"{API}/messages/{message['id']}"
    await refused(team.post(f"{message_url}/approve"), "fundraising.approve", 403)
    await ok(founder.post(f"{message_url}/approve"))
    await ok(founder.post(f"{message_url}/gmail-draft"))
    assert mailbox.drafts[0].recipient == "partner@fund.example"
    await ok(team.post(f"{message_url}/settle", json={"sent": True, "note": "Sent from Gmail"}))
    assert (await ok(team.get(url)))["target"]["stage"] == "contacted"

    # Reply, which makes a task.
    reply = {"text": "Interested. Can we meet?", "target_id": target["id"]}
    logged = await ok(team.post(f"{API}/people/{person['id']}/replies", json=reply))
    assert logged["reply_class"] == "meeting_requested"
    assert "Test Partner" in str(await ok(team.get("/api/tasks?scope=all")))

    # Meeting, its brief, its outcome and the follow-up.
    start = datetime.now(UTC) + timedelta(days=2)
    body = {
        "title": "First call",
        "starts_at": start.isoformat(),
        "ends_at": (start + timedelta(minutes=30)).isoformat(),
    }
    meeting = await ok(team.post(f"{url}/meetings", json=body))
    brief = await ok(team.get(url))
    assert brief["target"]["stage"] == "meeting"
    assert brief["people"][0]["full_name"] == "Test Partner"
    assert brief["gaps"] == ["Their cheque size is not recorded"]
    outcome = {"held": True, "outcome": "They asked for the plan", "next_step": "Send the plan"}
    outcome_url = f"{API}/meetings/{meeting['id']}/outcome"
    await refused(team.post(outcome_url, json=outcome), "has not happened yet")
    async with maker() as s:
        held = await s.get(InvestorMeeting, meeting["id"])
        held.starts_at = utcnow() - timedelta(hours=1)
        await s.commit()
    await ok(team.post(outcome_url, json=outcome))
    assert "Send the plan" in str(await ok(team.get("/api/tasks?scope=all")))

    # Diligence, commitment, signature and receipt.
    item = await ok(team.post(f"{url}/diligence", json={"item": "Cap table"}))
    where = {"where": "Data room, file 1"}
    assert (await ok(team.post(f"{API}/diligence/{item['id']}/provided", json=where)))[
        "provided_at"
    ]
    await refused(
        team.post(f"{url}/transition", json={"to_stage": "committed"}), "written commitment first"
    )
    money = {"investor_name": "Test Ventures", "amount": "20000000.00", "target_id": target["id"]}
    commitment = await ok(team.post(f"{API}/rounds/{round_['id']}/commitments", json=money))
    progress_url = f"{API}/rounds/{round_['id']}/progress"
    progress = await ok(team.get(progress_url))
    assert (progress["soft_committed"], progress["hard_committed"]) == ("20000000.00", "0")
    status_url = f"{API}/commitments/{commitment['id']}/status"
    received = {"status": "wired", "evidence": "Bank reference 123"}
    await refused(team.post(status_url, json=received), "cannot become wired")
    await ok(team.post(status_url, json={"status": "signed", "evidence": "Agreement, folder A"}))
    await ok(team.post(status_url, json=received))
    progress = await ok(team.get(progress_url))
    assert (progress["hard_committed"], progress["received"]) == ("20000000.00", "20000000.00")
    assert progress["analytics"]["answered"] == 1
    assert (await ok(team.get(url)))["target"]["stage"] == "closed"


# -- rules -----------------------------------------------------------------------


async def test_a_message_goes_only_to_a_recorded_person_who_may_be_written_to(company):
    team = await company("fundraising")
    _, firm, target = await make_target(team)
    free = {"recipient_address": "x@y.example", "subject": "Hi", "body_text": "Hi"}
    assert (await team.post(f"{API}/messages", json=free)).status_code == 422
    person = await make_person(team, firm, lawful_basis="none")
    body = {"person_id": person["id"], "target_id": target["id"], "purpose": "introduction"}
    await refused(team.post(f"{API}/messages", json=body), "lawful basis")
    stop = {"scope": "domain", "value": "fund.example", "reason": "Asked us to stop"}
    await ok(team.patch(f"{API}/people/{person['id']}",
                        json={"lawful_basis": "published_business_contact"}))  # fmt: skip
    await ok(team.post("/api/suppressions", json=stop))
    await refused(team.post(f"{API}/messages", json=body), "Asked us to stop")


async def test_someone_from_another_firm_is_refused(company):
    team = await company("fundraising")
    round_, _, target = await make_target(team)
    other = await ok(team.post(f"{API}/investors", json={"name": "Other Fund", **SOURCE}))
    person = await make_person(team, other)
    body = {"person_id": person["id"], "target_id": target["id"], "purpose": "introduction"}
    await refused(team.post(f"{API}/messages", json=body), "different investor")


async def test_editing_withdraws_the_approval(company, maker):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    message = await make_message(team, await make_person(team, firm), target)
    url = f"{API}/messages/{message['id']}"
    await ok(founder.post(f"{url}/approve"))
    await ok(team.patch(url, json={"body_text": "Different words"}))
    await refused(founder.post(f"{url}/reserve-send"), "approval")
    await ok(founder.post(f"{url}/approve"))
    await ok(founder.post(f"{url}/reserve-send"))
    await refused(team.patch(url, json={"body_text": "Too late"}), "")
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    assert [m.body for m in mailbox.sent] == ["Different words"]


async def test_a_reply_in_the_mailbox_reaches_the_investor(company, maker):
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    person = await make_person(team, firm)
    message = await make_message(team, person, target)
    for step in ("approve", "reserve-send"):
        await ok(founder.post(f"{API}/messages/{message['id']}/{step}"))
    mailbox = Mailbox()
    await worker_run(maker, mailbox, settings)
    mailbox.reply("t1", "We pass at this stage, sorry", "partner@fund.example")
    assert await read_mail(maker, mailbox, settings) == {"recorded": 1}
    timeline = (await ok(team.get(f"{API}/targets/{target['id']}")))["timeline"]
    assert [a["kind"] for a in timeline][:2] == ["email_reply", "email_sent"]
    # They have answered, so another cold message is refused.
    body = {"person_id": person["id"], "target_id": target["id"], "purpose": "introduction"}
    await refused(team.post(f"{API}/messages", json=body), "")


async def test_two_firms_with_the_same_name_need_confirming(company):
    team = await company("fundraising")
    await ok(team.post(f"{API}/investors", json={"name": "Alpha Capital", **SOURCE}))
    again = {"name": "ALPHA  Capital", **SOURCE}
    await refused(team.post(f"{API}/investors", json=again), "looks like the same firm")
    await ok(team.post(f"{API}/investors", json={**again, "allow_similar": True}))
    await refused(team.post(f"{API}/investors", json={"name": "No source"}), "source")


async def test_an_unverified_fact_is_not_stated_to_the_investor(company, maker):
    team = await company("fundraising")
    _, firm, target = await make_target(team)
    await research(maker, firm, site(home=HOME))
    message = await make_message(team, await make_person(team, firm), target)
    assert "I understand" not in message["body_text"]


async def test_passing_needs_a_reason_and_appears_in_the_analytics(company):
    team = await company("fundraising")
    round_, _, target = await make_target(team)
    url = f"{API}/targets/{target['id']}/transition"
    await refused(team.post(url, json={"to_stage": "passed"}), "reason")
    await ok(team.post(url, json={"to_stage": "passed", "reason": "Too early for them"}))
    progress = await ok(team.get(f"{API}/rounds/{round_['id']}/progress"))
    assert progress["analytics"]["passed_reasons"] == ["Too early for them"]


async def test_a_round_needs_an_amount_and_cannot_have_reversed_cheques(company):
    team = await company("fundraising")
    round_ = await make_round(team, target_amount=None)
    url = f"{API}/rounds/{round_['id']}"
    await refused(team.post(f"{url}/status", json={"status": "active"}), "amount being raised")
    cheques = {"minimum_check": "10", "maximum_check": "5"}
    await refused(team.patch(url, json=cheques), "cannot exceed", 422)


async def test_an_introduction_moves_the_investor_on(company):
    team = await company("fundraising")
    _, _, target = await make_target(team)
    url = f"{API}/targets/{target['id']}"
    intro = await ok(team.post(f"{url}/introductions", json={"connector_name": "An Adviser"}))
    await ok(team.post(f"{API}/introductions/{intro['id']}/ask"))
    assert "An Adviser" in str(await ok(team.get("/api/tasks?scope=all")))
    assert (await ok(team.get(url)))["target"]["stage"] == "intro_requested"
    answer = {"introduced": True, "note": "By email"}
    await ok(team.post(f"{API}/introductions/{intro['id']}/answer", json=answer))
    assert (await ok(team.get(url)))["target"]["stage"] == "ready_to_contact"


async def test_import_previews_honestly_then_adds(company):
    team = await company("fundraising")
    round_ = await make_round(team)
    text = (
        "firm,website,person,email,sectors,source_url,fee\n"
        "Alpha Capital,alpha.example,Test One,one@alpha.example,robotics,https://alpha.example/a,2\n"
        "Alpha Capital,alpha.example,Test Two,two@alpha.example,,https://alpha.example/a,\n"
        ",,,,,,\n"
        "Beta Fund,,Test Three,not-an-address,,https://beta.example/b,\n"
        "Gamma Fund,,,,robotics,,\n"
    )
    body = {"filename": "list.csv", "content": text, "round_id": round_["id"]}
    preview = await ok(team.post(f"{API}/investors/imports", json=body))
    assert (preview["valid"], preview["firms"], preview["people"]) == (2, 1, 2)
    assert preview["ignored_columns"] == ["fee"]
    assert (await ok(team.get(f"{API}/investors")))["total"] == 0
    await ok(team.post(f"{API}/investors/imports", json={**body, "commit": True}))
    firms = await ok(team.get(f"{API}/investors"))
    assert [f["name"] for f in firms["items"]] == ["Alpha Capital"]
    shown = await ok(team.get(f"{API}/investors/{firms['items'][0]['id']}"))
    assert {p["lawful_basis"] for p in shown["people"]} == {"none"}
    assert len(shown["targets"]) == 1


async def test_discovery_adds_firms_and_never_people(company, monkeypatch):
    team = await company("fundraising")
    round_ = await make_round(team)

    class Search:
        async def search(self, query, num_results):
            return [
                SimpleNamespace(
                    url="https://delta.example/", title="Delta Ventures | Home", snippet="A fund"
                ),
                SimpleNamespace(
                    url="https://news.example/x", title="Ten robots to watch", snippet=""
                ),
            ]

    where = "src.dashboard.backend.routers.fundraising.search_provider"
    monkeypatch.setattr(where, lambda: Search())
    found = await ok(team.post(f"{API}/rounds/{round_['id']}/discover"))
    assert [c["name"] for c in found["created"]] == ["Delta Ventures"]
    shown = await ok(team.get(f"{API}/investors/{found['created'][0]['id']}"))
    assert (shown["people"], shown["confidence"]) == ([], "unverified")
    assert shown["source_url"] == "https://delta.example/"


async def test_discovery_without_a_licensed_provider_says_what_to_do(company, monkeypatch):
    team = await company("fundraising")
    round_ = await make_round(team)
    monkeypatch.setattr("src.search_engines.manager.licensed_search", lambda: None)
    reply = await team.post(f"{API}/rounds/{round_['id']}/discover")
    assert reply.status_code == 503
    assert "key" in reply.text.lower()


# -- data room ---------------------------------------------------------------------


async def upload(client, content=b"%PDF-1.4 plan", **values):
    params = {"title": "Plan <b>", "category": "Business", "filename": "plan.pdf", **values}
    reply = await client.post(f"{API}/files", params=params, content=content)
    assert reply.status_code == 201, reply.text
    return reply.json()


async def test_a_file_is_shown_only_after_clearing_and_approval(company):
    client = await company.anonymous()
    team, founder = await company("fundraising"), await company("founder")
    second = await company("founder", "two")
    _, _, target = await make_target(team)
    file, hidden = await upload(team), await upload(team, title="Internal costs")
    assert file["access"] == "internal"
    link_body = {"target_id": target["id"], "recipient": "Test Partner", "file_ids": [file["id"]]}
    await refused(team.post(f"{API}/links", json=link_body), "is internal")
    clear = {"access": "investors"}
    assert (await team.post(f"{API}/files/{file['id']}/access", json=clear)).status_code == 403
    await ok(founder.post(f"{API}/files/{file['id']}/access", json=clear))

    link = await ok(founder.post(f"{API}/links", json=link_body))
    issue = f"{API}/links/{link['id']}/issue"
    await refused(team.post(issue), "approv")
    decide = f"/api/approvals/{link['approval']['id']}/decision"
    assert (await founder.post(decide, json={"approve": True})).status_code in (403, 409)
    await approve(second, link["approval"])
    issued = await ok(team.post(issue))
    path = "/api/public" + issued["url"].partition("/api/public")[2]
    await refused(team.post(issue), "already been made")
    assert path.rpartition("/")[2] not in str(await ok(team.get(f"{API}/links")))

    page = await client.get(path)
    assert page.status_code == 200
    assert "Plan &lt;b&gt;" in page.text
    assert "Internal costs" not in page.text
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["cache-control"] == "no-store"
    got = await client.get(f"{path}/{file['id']}")
    assert (got.status_code, got.content) == (200, b"%PDF-1.4 plan")
    assert "attachment" in got.headers["content-disposition"]
    assert (await client.get(f"{path}/{hidden['id']}")).status_code == 404
    assert (await client.get("/api/public/data-room/guess")).status_code == 404
    views = (await ok(team.get(f"{API}/links")))["items"][0]["views"]
    assert [v["file"] for v in views] == ["Plan <b>", None]

    # Withdrawing the file, then the link, takes effect at once.
    await ok(team.post(f"{API}/files/{file['id']}/withdraw", json={"reason": "Out of date"}))
    assert (await client.get(f"{path}/{file['id']}")).status_code == 404
    await ok(team.post(f"{API}/links/{link['id']}/revoke"))
    assert (await client.get(path)).status_code == 404


async def test_an_expired_link_stops_working(company, maker):
    client = await company.anonymous()
    from src.investors.models import DataRoomLink

    team, founder = await company("fundraising"), await company("founder")
    _, _, target = await make_target(team)
    file = await upload(team)
    access = {"access": "investors"}
    await ok(founder.post(f"{API}/files/{file['id']}/access", json=access))
    body = {"target_id": target["id"], "recipient": "Test Partner", "file_ids": [file["id"]]}
    link = await ok(team.post(f"{API}/links", json=body))
    await approve(founder, link["approval"])
    url = (await ok(team.post(f"{API}/links/{link['id']}/issue")))["url"]
    async with maker() as s:
        held = await s.scalar(select(DataRoomLink))
        held.expires_at = utcnow() - timedelta(seconds=1)
        await s.commit()
    path = "/api/public" + url.partition("/api/public")[2]
    assert (await client.get(path)).status_code == 404


# -- each kind of money on its own ---------------------------------------------------


async def test_interest_is_never_counted_as_money(company):
    team = await company("fundraising")
    round_, _, target = await make_target(team)
    url, progress = f"{API}/targets/{target['id']}", f"{API}/rounds/{round_['id']}/progress"
    await ok(team.patch(url, json={"amount_requested": "9000000.00"}))
    money = {"investor_name": "Test Ventures", "amount": "5000000.00", "target_id": target["id"]}
    item = await ok(
        team.post(f"{API}/rounds/{round_['id']}/commitments", json={**money, "status": "verbal"})
    )
    move = f"{API}/commitments/{item['id']}/status"

    async def where():
        shown = await ok(team.get(progress))
        held = {k for k, v in shown["amounts"].items() if v != "0"}
        return held, shown["hard_committed"], (await ok(team.get(url)))["target"]["stage"]

    assert (await ok(team.get(progress)))["amount_requested"] == "9000000.00"
    assert await where() == ({"verbal_interest"}, "0", "research")
    for stage in ("soft_circle", "documentation", "closed"):
        body = {"to_stage": stage, "reason": "Hopeful"}
        await refused(team.post(f"{url}/transition", json=body), "first")
    for status, kind, hard, stage in (
        ("soft_circled", "soft_circles", "0", "soft_circle"),
        ("hard", "hard_commitments", "0", "committed"),
        ("signed", "signed_not_received", "5000000.00", "documentation"),
        ("wired", "received", "5000000.00", "closed"),
    ):
        await ok(team.post(move, json={"status": status, "evidence": "Letter 4"}))
        assert await where() == ({kind}, hard, stage)


async def test_a_round_keeps_assumptions_apart_from_terms(company):
    team = await company("fundraising")
    use = [{"purpose": "Certification", "amount": "60000000.00"}]
    body = {"name": "R", "stage": "seed", "target_amount": "50000000.00", "use_of_funds": use}
    assert (await team.post(f"{API}/rounds", json=body)).status_code == 422
    use[0]["amount"] = "20000000.00"
    body |= {"instrument": "ccps", "valuation_assumption": "200000000.00"}
    assert (await team.post(f"{API}/rounds", json=body)).status_code == 422
    made = await ok(team.post(f"{API}/rounds", json={**body, "valuation_basis": "Two offers"}))
    assert made["use_of_funds"][0]["purpose"] == "Certification"


async def test_nurture_is_quiet_but_not_an_end(company):
    team = await company("fundraising")
    _, _, target = await make_target(team)
    move = f"{API}/targets/{target['id']}/transition"
    await ok(team.post(move, json={"to_stage": "nurture", "reason": "Next year"}))
    await ok(team.post(move, json={"to_stage": "engaged"}))
