"""The company profile, and grant eligibility that follows from it. All data is invented."""

import pytest
from sqlalchemy import select

from src.company.ranking import rank_all
from src.config.constants import OpportunityType
from src.dashboard.backend.main import settings
from src.database.models import Opportunity
from src.grants.extraction import parse_grant_page
from src.grants.programmes import save_with_rules
from tests.integration.conftest import requires_db
from tests.integration.helpers import ok, refused

pytestmark = [pytest.mark.integration, requires_db]

P, G = "/api/company/profile", "/api/grants"


async def say(client, key, value, status="unverified", **more):
    return await ok(client.put(f"{P}/{key}", json={"value": value, "status": status, **more}))


async def test_statements_are_versioned_and_verified_by_the_right_person(company):
    team, founder = await company("fundraising"), await company("founder")
    first = await say(team, "trl", 4)
    assert (first["version"], first["status"]) == (1, "unverified")
    body = {"value": 5, "status": "verified", "evidence": "Test report"}
    await refused(team.put(f"{P}/trl", json=body), "may approve")
    await refused(founder.put(f"{P}/trl", json={"value": 5, "status": "verified"}), "document")
    second = await ok(founder.put(f"{P}/trl", json=body))
    assert second["version"] == 2 and second["verified_by"] == "founder.one@example.com"
    # A later change by someone else is a new statement, not a verified one.
    await say(team, "trl", 6, "plan")
    versions = (await ok(team.get(f"{P}/trl/history")))["items"]
    assert [v["value"] for v in versions] == [6, 5, 4]
    await ok(team.post(f"{P}/trl/withdraw", json={"reason": "Not assessed yet"}))
    shown = {i["key"]: i for i in (await ok(team.get(P)))["items"]}
    assert shown["trl"]["value"] is None and shown["annual_revenue"]["value"] is None
    await refused(team.put(f"{P}/customers", json={"value": "many"}), "not part of")
    sales = await company("sales")
    assert (await sales.put(f"{P}/trl", json={"value": 9})).status_code == 403


async def test_an_import_is_all_or_nothing(company):
    team = await company("fundraising")
    good = {"key": "state", "value": "Kerala"}
    bad = {"key": "trl", "value": 40}
    url = "/api/company/profile-import"
    await refused(team.post(url, json={"facts": [good, bad]}), "1 to 9")
    shown = {i["key"]: i for i in (await ok(team.get(P)))["items"]}
    assert shown["state"]["value"] is None
    await ok(team.post(url, json={"facts": [good]}))


async def test_from_a_page_to_a_verified_answer(company):
    team, founder = await company("fundraising"), await company("founder")
    page = {
        "name": "Test Drone Fund",
        "source_url": "https://funder.example/drones",
        "country": "India",
        "text": "Eligibility: Indian companies recognised as a startup by DPIIT may apply. "
        "Drone and robotics projects. Up to Rs. 50 lakh. Applications accepted throughout the "
        "year.",
    }
    grant = await ok(team.post(f"{G}/found", json=page))
    url = f"{G}/found/{grant['id']}"
    # Read by software, so it only asks for a check, and names what is missing.
    assert grant["eligibility"]["outcome"] == "insufficient_information"
    assert "DPIIT" in grant["eligibility"]["summary"]
    await say(team, "dpiit_recognised", True)
    shown = await ok(team.get(url))
    assert shown["eligibility"]["outcome"] == "requires_manual_verification"
    for rule in shown["rules"]:
        shown = await ok(team.post(f"{url}/rules/{rule['id']}/confirm", json={}))
    assert shown["eligibility"]["outcome"] == "potentially_eligible"
    for key, value in (("country", "India"), ("dpiit_recognised", True)):
        await say(founder, key, value, "verified", evidence="Certificate")
    assert (await ok(team.get(url)))["eligibility"]["outcome"] == "eligible"

    rule = {"kind": "other", "quote": "Needs a letter from the state."}
    shown = await ok(team.post(f"{url}/rules", json=rule))
    assert shown["eligibility"]["outcome"] == "requires_manual_verification"
    number = shown["rules"][-1]["id"]
    answer = {"is_met": False, "evidence": "They declined"}
    shown = await ok(team.post(f"{url}/rules/{number}/ruling", json=answer))
    assert shown["eligibility"]["outcome"] == "ineligible"
    country = next(r["id"] for r in shown["rules"] if r["kind"] == "country")
    await refused(team.post(f"{url}/rules/{country}/ruling", json=answer), "company profile")
    await ok(team.post(f"{url}/rules/{number}/remove", json={"reason": "Withdrawn by funder"}))

    await refused(team.post(f"{url}/verify", json={"evidence": "Read it"}), "funder")
    details = {"funder": "Test Fund", "status": "open", "funding_kind": "grant"}
    await ok(team.patch(url, json=details))
    shown = await ok(team.post(f"{url}/verify", json={"evidence": "Compared the call page"}))
    assert shown["is_verified"] and shown["detail"]["last_verified_on"]
    await refused(
        team.patch(url, json={"amount_min": "9000000.00", "amount_max": "10.00"}), "more than"
    )


async def test_a_later_crawl_keeps_what_people_did(company, maker):
    team = await company("fundraising")
    values = {"name": "Fund", "source_url": "https://funder.example/x", "country": "india"}
    text = "Indian companies registered under Udyam may apply. TRL 3 to 5."
    async with maker() as s:
        await save_with_rules(s, [parse_grant_page(text=text, **values)], settings)
        await s.commit()
    found = (await ok(team.get(f"{G}/found")))["items"][0]
    url = f"{G}/found/{found['id']}"
    trl = next(r for r in (await ok(team.get(url)))["rules"] if r["kind"] == "max_trl")
    await ok(team.post(f"{url}/rules/{trl['id']}/confirm", json={"value": 6}))
    async with maker() as s:
        await save_with_rules(s, [parse_grant_page(text=text, **values)], settings)
        await s.commit()
    rules = (await ok(team.get(url)))["rules"]
    assert [r["value"] for r in rules if r["kind"] == "max_trl"] == [6]
    assert len(rules) == len({r["kind"] for r in rules})


async def test_ranking_uses_the_recorded_company(company, maker):
    team = await company("fundraising")
    await say(team, "sectors", ["underwater welding"])
    async with maker() as s:
        s.add_all(
            Opportunity(name=n, slug=n, opportunity_type=OpportunityType.GRANT, country="india",
                        sectors=sectors, is_rolling=True)
            for n, sectors in (("ours", ["underwater welding"]), ("other", ["drone"]))
        )  # fmt: skip
        await s.commit()
        assert await rank_all(s, settings) == 2
        await s.commit()
        score = dict(
            (await s.execute(select(Opportunity.name, Opportunity.opportunity_score))).all()
        )
    assert score["ours"] > score["other"]


async def test_sources_can_be_added_and_turned_off(company):
    team = await company("fundraising")
    items = (await ok(team.get(f"{G}/sources")))["items"]
    assert len(items) > 20 and all(i["is_enabled"] for i in items)
    off = await ok(team.patch(f"{G}/sources/{items[0]['id']}", json={"is_enabled": False}))
    assert not off["is_enabled"]
    feed = {"name": "Feed", "url": "https://f.example/rss", "kind": "feed", "country": "India"}
    await ok(team.post(f"{G}/sources", json=feed))
    await refused(team.post(f"{G}/sources", json=feed), "conflicts")
