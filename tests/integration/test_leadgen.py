"""Finding customers and reading what they publish about themselves."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from src.core.identity import Principal
from src.core.permissions import ALL_PERMISSIONS
from src.sales.errors import SalesError
from src.sales.leadgen import STARTERS, LeadFinder, nightly
from src.sales.models import AccountFinding, SalesAccount
from src.utils.site import SiteError
from tests.integration.conftest import requires_db
from tests.integration.helpers import SOURCE, ok, refused, site

pytestmark = [pytest.mark.integration, requires_db]

BY = Principal("p", ALL_PERMISSIONS, verified=True)
PAGES = site(
    home="""<title>Test Plant</title><a href="/contact">Contact</a>
    <a href="/tenders">Tenders</a><a href="/vendor-registration">Vendor registration</a>""",
    contact="""<p>Purchase department: purchase@plant.example</p>
    <p>Works manager: a.person@plant.example</p>
    <p>Web design by hello@agency.example</p><p>Phone: +91 20 5555 0100</p>""",
)


async def receives(domain):
    return True


async def make_account(client, **values):
    body = {"name": "Test Plant", "domain": "plant.example", **SOURCE, **values}
    return await ok(client.post("/api/sales/accounts", json=body))


async def research(maker, account, read=PAGES):
    async with maker() as s:
        result = await LeadFinder(s, BY).research(
            await s.get(SalesAccount, account["id"]), read=read
        )
        await s.commit()
    return result


async def test_from_a_website_to_a_draft(company, maker):
    sales = await company("sales")
    account = await make_account(sales)
    lead = await ok(
        sales.post(
            "/api/sales/leads",
            json={"account_id": account["id"], "title": "Silo coating", **SOURCE},
        )
    )
    await research(maker, account)
    shown = await ok(sales.get(f"/api/sales/accounts/{account['id']}"))
    found = {(f["kind"], f["value"]) for f in shown["findings"]}
    assert ("email", "purchase@plant.example") in found
    assert ("tender_page", "https://plant.example/tenders") in found
    assert ("vendor_page", "https://plant.example/vendor-registration") in found
    # The agency that built the site is not a contact at the plant.
    assert "agency" not in str(found)
    assert (await ok(sales.get(f"/api/sales/leads/{lead['id']}")))["stage"] == "enriched"

    async with maker() as s:
        finding = await s.scalar(
            select(AccountFinding).where(AccountFinding.value == "purchase@plant.example")
        )
        contact = await LeadFinder(s, BY).use_email(finding, check=receives)
        assert (contact.full_name, contact.lawful_basis) == ("Test Plant team", "none")
        contact_id = contact.id
        await s.commit()

    # Not writable until a person has confirmed the basis.
    message = {"contact_id": contact_id, "lead_id": lead["id"], "purpose": "introduction"}
    await refused(sales.post("/api/sales/messages", json=message), "lawful basis")
    basis = {"contact_ids": [contact_id], "note": "Purchase address on their contact page"}
    assert (await ok(sales.post("/api/sales/contacts/confirm-basis", json=basis)))["confirmed"] == 1
    draft = await ok(sales.post("/api/sales/messages", json=message))
    assert draft["recipient_address"] == "purchase@plant.example"


async def test_a_personal_address_needs_a_person_to_give_the_name(company, maker):
    sales = await company("sales")
    account = await make_account(sales)
    await research(maker, account)
    async with maker() as s:
        finding = await s.scalar(
            select(AccountFinding).where(AccountFinding.value == "a.person@plant.example")
        )
        finder = LeadFinder(s, BY)
        with pytest.raises(SalesError, match="Give the name"):
            await finder.use_email(finding, check=receives)

        async def dead(domain):
            return False

        with pytest.raises(SalesError, match="does not receive mail"):
            await finder.use_email(finding, full_name="Test Person", check=dead)
        contact = await finder.use_email(finding, full_name="Test Person", check=receives)
        assert contact.source_url == "https://plant.example/contact"
        with pytest.raises(SalesError, match="already a contact"):
            await finder.use_email(finding, full_name="Test Person", check=receives)


async def test_reading_twice_adds_nothing_and_a_dismissed_finding_stays_dismissed(company, maker):
    sales = await company("sales")
    account = await make_account(sales)
    assert (await research(maker, account))["new"] > 0
    shown = await ok(sales.get(f"/api/sales/accounts/{account['id']}"))
    first = shown["findings"][0]["id"]
    await ok(sales.post(f"/api/sales/findings/{first}/dismiss"))
    assert (await research(maker, account))["new"] == 0
    shown = await ok(sales.get(f"/api/sales/accounts/{account['id']}"))
    assert [f["is_dismissed"] for f in shown["findings"] if f["id"] == first] == [True]


async def test_a_site_that_cannot_be_read_is_reported(company, maker):
    sales = await company("sales")
    account = await make_account(sales)

    async def read(domain):
        raise SiteError("plant.example asks not to be read automatically")

    assert "asks not to be read" in (await research(maker, account, read))["problem"]
    shown = await ok(sales.get(f"/api/sales/accounts/{account['id']}"))
    assert "asks not to be read" in shown["research_note"]


async def test_basis_is_refused_for_an_address_from_elsewhere(company):
    sales = await company("sales")
    account = await make_account(sales)
    contact = await ok(
        sales.post(
            f"/api/sales/accounts/{account['id']}/contacts",
            json={"full_name": "X", "email": "x@plant.example", **SOURCE},
        )
    )
    body = {"contact_ids": [contact["id"]], "note": "Found in a directory somewhere"}
    result = await ok(sales.post("/api/sales/contacts/confirm-basis", json=body))
    assert result["confirmed"] == 0
    assert "own site" in result["refused"][0]["problem"]


async def test_starter_segments_are_added_once(company):
    sales = await company("sales")
    body = {"geographies": ["India"]}
    first = await ok(sales.post("/api/sales/segments/starters", json=body))
    assert len(first["items"]) == len(STARTERS)
    assert (await ok(sales.post("/api/sales/segments/starters", json=body)))["items"] == []
    url = f"/api/sales/segments/{first['items'][0]['id']}"
    assert (await ok(sales.patch(url, json={"is_active": False})))["is_active"] is False


async def test_the_nightly_run_moves_on_to_segments_that_have_waited(company, maker):
    sales = await company("sales")
    await ok(sales.post("/api/sales/segments/starters", json={"geographies": ["India"]}))
    asked = []

    class Search:
        async def search(self, query, num_results):
            asked.append(query)
            n = len(asked)
            return [SimpleNamespace(url=f"https://site{n}.example/", title=f"Works {n}",
                                    snippet="Industrial")]  # fmt: skip

    async with maker() as s:
        first = await nightly(s, BY, Search(), read=PAGES)
        before = set(asked)
        second = await nightly(s, BY, Search(), read=PAGES)
    assert first["found"] and first["read"] == first["found"]
    assert second["found"]
    assert before.isdisjoint(asked[len(before) :])
