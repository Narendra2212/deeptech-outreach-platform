"""The named agents: limits, permissions, records, and what a model may not add."""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest
from sqlalchemy import select

from src.agents import registry, runner, tools
from src.agents.base import Changes
from src.config.settings import get_settings
from src.dashboard.backend.routers import agent_registry as router
from src.database.models import AgentRun, InvestorFirm, OutreachMessage
from tests.integration.conftest import requires_db
from tests.integration.helpers import ok, refused
from tests.integration.test_fundraising import make_person, make_target
from tests.integration.test_sales import make_contact, make_lead, make_opportunity, qualify

pytestmark = [pytest.mark.integration, requires_db]

R = "/api/agents/registry"
H = "/api/agents/history"


class Model:
    """Answers what it is told to, and keeps what it was asked."""

    model = "test-model"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    async def complete(self, prompt, *, system=None):
        self.asked.append(prompt)
        answer = self.answers.pop(0)
        return answer if isinstance(answer, str) else json.dumps({"text": answer[0]})


def use(monkeypatch, model):
    monkeypatch.setattr(router, "get_default_model", lambda: model)
    return model


async def run(client, key, **inputs):
    return await ok(client.post(f"{R}/{key}/run", json={"inputs": inputs}))


async def test_every_agent_says_what_it_may_do(company):
    team = await company("fundraising")
    items = (await ok(team.get(R)))["items"]
    assert len(items) == 30
    for item in items:
        assert item["what"] and item["tools"] and item["seconds"] > 0, item["key"]
        assert set(registry.AGENTS[item["key"]].tools) <= set(tools.TOOLS)
    can = {i["key"]: i["can_run"] for i in items}
    assert can["investor-writer"] and not can["sales-writer"]
    picks = {f["pick"] for i in items for f in i["inputs"] if f["pick"]}
    founder = await company("founder")
    for kind in picks:
        await ok(founder.get(f"/api/agents/choices/{kind}"))


async def test_every_agent_works_without_a_language_model(company, monkeypatch):
    """On records made here, with nothing reached outside."""
    founder = await company("founder")
    round_, firm, target = await make_target(founder)
    person = await make_person(founder, firm)
    account, deal = await make_opportunity(founder)
    contact = await make_contact(founder, account)
    lead = {"id": deal["lead_id"]}
    grant = {"name": "Test Challenge", "source_url": "https://funder.example/c", "country": "India",
             "text": "Funding for robotics. The applicant must be recognised as a startup."}  # fmt: skip
    grant = await ok(founder.post("/api/grants/found", json=grant))
    body = {"opportunity_id": grant["id"]}
    application = await ok(founder.post("/api/grants/applications", json=body))
    times = {"starts_at": "2027-02-01T05:00:00+00:00", "ends_at": "2027-02-01T05:30:00+00:00"}
    for_investor = await ok(founder.post("/api/meetings", json={
        "target_id": target["id"], "title": "Call", "agenda": "Introductions", **times}))  # fmt: skip
    for_customer = await ok(founder.post("/api/meetings", json={
        "opportunity_id": deal["id"], "title": "Visit", "agenda": "The site", **times}))  # fmt: skip
    said = {"text": "Interested. Can we talk?"}
    reply = await ok(founder.post(f"/api/fundraising/people/{person['id']}/replies", json=said))
    answer = await ok(founder.post(f"/api/sales/contacts/{contact['id']}/replies", json=said))
    source = (await ok(founder.get("/api/grants/sources")))["items"][0]
    segment = {
        "name": "Cement",
        "application": "Silos",
        "search_terms": ["cement plants"],
        "geographies": ["Gujarat"],
    }
    segment = await ok(founder.post("/api/sales/segments", json=segment))

    content = {"topic": "Silos", "formats": ["post"], "channels": ["linkedin"]}
    content = await ok(founder.post("/api/marketing/briefs", json=content))

    outside = {
        "grant-discovery", "investor-discovery", "investor-research", "lead-discovery",
        "company-research",
    }  # fmt: skip
    ids = {
        "source_id": source["id"], "round_id": round_["id"], "firm_id": firm["id"],
        "target_id": target["id"], "person_id": person["id"], "application_id": application["id"],
        "segment_id": segment["id"], "account_id": account["id"], "lead_id": lead["id"],
        "contact_id": contact["id"], "output_id": content["outputs"][0]["id"],
    }  # fmt: skip
    special = {
        "grant-research": {"opportunity_id": grant["id"]},
        "grant-eligibility": {"opportunity_id": grant["id"]},
        "proposal": {"opportunity_id": deal["id"]},
        "investor-replies": {"reply_id": reply["id"]},
        "sales-replies": {"reply_id": answer["id"]},
        "investor-meeting": {"meeting_id": for_investor["id"]},
        "sales-meeting": {"meeting_id": for_customer["id"]},
    }
    # A person who has answered may not be written to unasked, so these write to others.
    other = await make_person(founder, firm, full_name="Second", work_email="second@fund.example")
    fresh = await make_contact(founder, account, full_name="New", email="new@example.com")
    for key, agent in registry.AGENTS.items():
        if key in outside:
            continue
        given = special.get(key) or {
            name: ids[name] for name in agent.inputs.model_fields if name in ids
        }
        if key == "investor-writer":
            given["person_id"] = other["id"]
        if key == "sales-writer":
            given["contact_id"] = fresh["id"]
        if key in ("investor-follow-up", "sales-follow-up"):
            continue
        shown = await run(founder, key, **given)
        assert shown["state"] == "succeeded" and shown["result"]["summary"], key
        assert shown["tools_used"], key
        assert shown["tokens_in"] == 0 and shown["cost"] is None
    # A follow-up needs something to follow, and says so.
    await refused(founder.post(f"{R}/investor-follow-up/run", json={"inputs": {
        "target_id": target["id"], "person_id": other["id"]}}), "")  # fmt: skip


async def test_an_agent_lends_nobody_access(company, maker):
    sales, team = await company("sales"), await company("fundraising")
    _, _, target = await make_target(team)
    body = {"inputs": {"target_id": target["id"]}}
    await refused(sales.post(f"{R}/diligence/run", json=body), "fundraising.read", 403)
    shown = await run(team, "diligence", target_id=target["id"])
    await refused(sales.get(f"{H}/{shown['id']}"), "No agent run", 404)
    assert (await ok(sales.get(H)))["total"] == 0
    await refused(sales.get("/api/agents/choices/round"), "fundraising.read", 403)
    # What a personal summary says is for the person who asked.
    mine = await run(team, "daily-summary")
    other = await company("founder")
    await refused(other.get(f"{H}/{mine['id']}"), "No agent run", 404)
    # Nor may it use a tool it was not given.
    from src.agents.base import AgentRefusalError, Context

    ctx = Context(None, None, None, registry.AGENTS["diligence"], tools.TOOLS, None)
    with pytest.raises(AgentRefusalError, match="may not use"):
        await ctx.use("draft_to_customer", 1, 1, "introduction")


async def test_inputs_are_checked(company):
    team = await company("fundraising")
    await refused(team.post(f"{R}/diligence/run", json={"inputs": {}}), "target_id")
    await refused(
        team.post(f"{R}/diligence/run", json={"inputs": {"target_id": 1, "sql": "x"}}), "sql"
    )
    await refused(team.post(f"{R}/diligence/run", json={"inputs": {"target_id": 99}}), "99", 404)
    await refused(team.post(f"{R}/nothing/run", json={}), "No agent", 404)


async def test_a_draft_is_written_but_never_sent(company, maker, monkeypatch):
    team = await company("fundraising")
    _, firm, target = await make_target(team)
    person = await make_person(team, firm)
    given = {"target_id": target["id"], "person_id": person["id"]}
    plain = await run(team, "investor-writer", **given)
    body = plain["result"]["text"]
    said = body.split("\n\n", 1)[1].split("\n\nRegards,")[0]

    # One unsent draft to a person is enough, so the model's goes to a colleague.
    other = await make_person(team, firm, full_name="Second", work_email="second@fund.example")
    given["person_id"] = other["id"]
    model = use(monkeypatch, Model([said + "\n\nI would value your view."]))
    shown = await run(team, "investor-writer", **given)
    assert "I would value your view." in shown["output"]
    assert shown["model"] == "test-model" and shown["tokens_in"] > 0
    assert "Regards," in shown["output"] and "STOP" in shown["output"], "the opt-out line stays"
    assert "second@fund.example" not in model.asked[0], "the model is not told the address"
    async with maker() as s:
        message = await s.get(OutreachMessage, shown["result"]["message_id"])
        assert message.state.value == "draft" and message.body_text == shown["output"]


@pytest.mark.parametrize(
    ("added", "why"),
    [
        (" We have 40 customers.", "figures"),
        (" See https://evil.example/x.", "address"),
        (" The drone is certified.", "claim"),
    ],
)
async def test_what_a_model_makes_up_is_set_aside(company, monkeypatch, added, why):
    team = await company("fundraising")
    round_, _, _ = await make_target(team)
    lie = ["Do the next thing." + added]
    model = use(monkeypatch, Model(lie, lie))
    shown = await run(team, "fundraising-strategy", round_id=round_["id"])
    assert len(model.asked) == 2, "it gets one chance to put it right"
    assert added.strip() not in shown["output"]
    assert shown["result"]["written_by"] == "template"
    assert why in shown["result"]["warnings"][0]
    assert shown["tokens_in"] > 0, "a refused answer still cost something"


async def test_prose_is_reviewed_by_a_person(company, monkeypatch):
    team, founder = await company("fundraising"), await company("founder")
    round_, _, _ = await make_target(team)
    shown = await run(team, "investor-update", round_id=round_["id"])
    assert shown["needs_review"] and "[Make one specific request.]" in shown["output"]
    url = f"{H}/{shown['id']}/review"
    judged = {"approve": True, "note": "Read it"}
    await refused(team.post(url, json=judged), "agents.approve", 403)
    assert (await ok(founder.post(url, json=judged)))["review_status"] == "approved"
    await refused(founder.post(url, json=judged), "nothing to review")


async def test_the_daily_limit_and_the_price(company, monkeypatch):
    team = await company("fundraising")
    round_, _, _ = await make_target(team)
    settings = get_settings()
    monkeypatch.setattr(settings, "openai_price_in", 10)
    monkeypatch.setattr(settings, "openai_price_out", 30)
    use(monkeypatch, Model(["Go on."]))
    shown = await run(team, "fundraising-strategy", round_id=round_["id"])
    assert float(shown["cost"]) > 0
    monkeypatch.setattr(settings, "agent_tokens", 1)
    model = use(monkeypatch, Model())
    shown = await run(team, "fundraising-strategy", round_id=round_["id"])
    assert model.asked == [] and "limit" in shown["result"]["warnings"][-1]


async def test_a_failure_is_recorded_and_keeps_nothing(company, maker, monkeypatch):
    team = await company("fundraising")
    _, firm, _ = await make_target(team)
    tried = []

    def swap(work, **values):
        agent = replace(registry.AGENTS["investor-research"], run=work, **values)
        monkeypatch.setitem(registry.AGENTS, "investor-research", agent)

    async def flaky(ctx, given):
        tried.append(1)
        row = await ctx.session.get(InvestorFirm, given.firm_id)
        row.description = f"Attempt {len(tried)}"
        await ctx.session.flush()
        if len(tried) == 1:
            raise httpx.ConnectError("no route")
        return Changes(summary="Done")

    async def no_wait(_):
        return None

    monkeypatch.setattr(runner.asyncio, "sleep", no_wait)
    swap(flaky)
    shown = await run(team, "investor-research", firm_id=firm["id"])
    assert shown["attempts"] == 2 and shown["state"] == "succeeded"

    async def broken(ctx, given):
        row = await ctx.session.get(InvestorFirm, given.firm_id)
        row.description = "Half done"
        await ctx.session.flush()
        raise LookupError("The page is gone")

    swap(broken)
    url = f"{R}/investor-research/run"
    await refused(team.post(url, json={"inputs": {"firm_id": firm["id"]}}), "gone", 404)

    async def slow(ctx, given):
        await asyncio.Event().wait()

    swap(slow, seconds=0.05)
    await refused(team.post(url, json={"inputs": {"firm_id": firm["id"]}}), "Stopped after")
    async with maker() as s:
        assert (await s.get(InvestorFirm, firm["id"])).description == "Attempt 2"
        states = list(await s.scalars(select(AgentRun.state).order_by(AgentRun.id)))
    assert states == ["succeeded", "failed", "failed"]


async def test_a_lead_is_explained(company):
    sales = await company("sales")
    _, lead = await make_lead(sales)
    shown = await run(sales, "lead-qualification", lead_id=lead["id"])
    assert "no score yet" in shown["result"]["summary"]
    await qualify(sales, lead)
    shown = await run(sales, "lead-qualification", lead_id=lead["id"])
    assert "of 100" in shown["result"]["summary"]
    assert shown["result"]["warnings"] == ["No budget is confirmed"]
