"""Marketing: from a brief to a published post, with nothing posted by the platform."""

import io
import zipfile
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from src.automation import jobs
from src.compliance.service import today
from src.config.settings import get_settings
from src.dashboard.backend.routers import marketing as router
from src.marketing.models import ContentOutput
from src.marketing.service import prepare
from tests.integration.conftest import requires_db
from tests.integration.helpers import approve, ok, refused
from tests.integration.test_agents_run import Model

pytestmark = [pytest.mark.integration, requires_db]

M = "/api/marketing"
MESSAGE = "Painting a silo should not need a person on a rope."


async def make_brief(client, **values):
    start = {"topic": "Safer silo painting", "message": MESSAGE, "channels": ["linkedin"],
             "formats": ["post"]}  # fmt: skip
    return await ok(client.post(f"{M}/briefs", json=start | values))


async def drafted(client, **values):
    run = await make_brief(client, **values)
    output = run["outputs"][0]
    return await ok(client.post(f"{M}/outputs/{output['id']}/write", json={}))


async def asked(founder, output_id):
    items = (await ok(founder.get("/api/approvals")))["items"]
    return next(r for r in items if r["subject_id"] == str(output_id))


async def test_who_may_do_what(company):
    writer, seller, books = (
        await company("marketing"), await company("sales"), await company("accountant"),
    )  # fmt: skip
    post = await drafted(writer)
    assert (await ok(seller.get(f"{M}/outputs/{post['id']}")))["body"]
    await refused(seller.post(f"{M}/outputs/{post['id']}/submit"), "marketing.write", 403)
    await refused(books.get(f"{M}/briefs"), "marketing.read", 403)
    await ok(writer.post(f"{M}/outputs/{post['id']}/submit"))
    request, colleague = await asked(writer, post["id"]), await company("marketing", "two")
    decision = await colleague.post(
        f"/api/approvals/{request['id']}/decision", json={"approve": True}
    )
    assert decision.status_code == 403


async def test_a_brief_asks_only_for_what_a_platform_takes(company):
    writer = await company("marketing")
    start = {"topic": "Silo painting", "formats": ["post"], "channels": ["linkedin"]}
    for change, words in (
        ({"channels": ["myspace"]}, "myspace"),
        ({"channels": ["linkedin", "blog"]}, "For Company blog, also choose: article"),
        ({"formats": ["post", "article"]}, "(article)"),
        ({"angle": "gossip"}, "angles"),
        ({"product_id": 99}, "product"),
    ):
        await refused(writer.post(f"{M}/briefs", json=start | change), words)
    await refused(writer.post(f"{M}/briefs", json=start | {"link": "javascript:x"}), "link", 422)


async def test_from_a_brief_to_results(company):
    writer, founder = await company("marketing"), await company("founder")
    post = await drafted(writer, link="https://company.example/silos")
    url = f"{M}/outputs/{post['id']}"
    assert post["state"] == "draft" and post["written_by"] == "template"
    assert MESSAGE in post["body"] and "utm_source=linkedin" in post["body"]
    assert post["problems"] == [] and post["warnings"] == []
    gone_live = {"published_on": str(today()), "published_url": "https://linkedin.example/1"}
    await refused(writer.post(f"{url}/published", json=gone_live), "approved")

    shown = await ok(writer.post(f"{url}/submit"))
    assert shown["state"] == "pending_approval"
    await refused(writer.post(f"{url}/published", json=gone_live), "")
    await approve(founder, await asked(founder, post["id"]))
    assert (await ok(writer.get(url)))["state"] == "approved"
    late = gone_live | {"published_on": str(today() + timedelta(days=2))}
    await refused(writer.post(f"{url}/published", json=late), "future")
    shown = await ok(writer.post(f"{url}/published", json=gone_live))
    assert shown["state"] == "published" and shown["published_by"] == "marketing.one@example.com"
    await refused(writer.patch(url, json={"version": shown["version"], "body": "New"}), "published")
    await refused(writer.post(f"{url}/write", json={}), "published")

    read = {"on_date": str(today()), "views": 120, "enquiries": 0}
    await refused(writer.post(f"{url}/results", json={"on_date": str(today())}), "at least one")
    await ok(writer.post(f"{url}/results", json=read))
    # The same day again corrects it.
    shown = await ok(writer.post(f"{url}/results", json=read | {"views": 130}))
    assert [r["views"] for r in shown["results"]] == [130]
    row = (await ok(writer.get(f"{M}/summary")))["channels"][0]
    assert (row["published"], row["views"], row["enquiries"], row["clicks"]) == (1, 130, 0, None)
    history = await ok(founder.get("/api/admin/audit"))
    assert "content.published" in {e["action"] for e in history["items"]}


async def test_an_approval_covers_only_the_text_that_was_read(company):
    writer, founder = await company("marketing"), await company("founder")
    post = await drafted(writer)
    url = f"{M}/outputs/{post['id']}"
    await ok(writer.post(f"{url}/submit"))
    await approve(founder, await asked(founder, post["id"]))
    now = await ok(writer.get(url))
    # Choosing a date changes nothing that was approved.
    now = await ok(writer.patch(url, json={"version": now["version"], "planned_on": "2027-03-01"}))
    assert now["state"] == "approved"
    stale = {"version": now["version"] - 1, "body": "Other words"}
    await refused(writer.patch(url, json=stale), "Someone else")
    now = await ok(writer.patch(url, json=stale | {"version": now["version"]}))
    assert now["state"] == "draft"
    await refused(writer.post(f"{url}/published", json={"published_on": str(today())}), "approved")
    # Going back to the approved words does not bring the approval back.
    now = await ok(writer.patch(url, json={"version": now["version"], "body": post["body"]}))
    assert (await ok(writer.post(f"{url}/submit")))["state"] == "pending_approval"


async def test_nobody_approves_their_own_text(company):
    founder = await company("founder")
    post = await drafted(founder)
    await ok(founder.post(f"{M}/outputs/{post['id']}/submit"))
    items = (await ok(founder.get("/api/approvals")))["items"]
    for request in items:
        reply = await founder.post(
            f"/api/approvals/{request['id']}/decision", json={"approve": True}
        )
        assert reply.status_code in (403, 409)
    assert (await ok(founder.get(f"{M}/outputs/{post['id']}")))["state"] == "pending_approval"


async def test_what_cannot_be_proved_is_not_sent_for_approval(company):
    writer = await company("marketing")
    post = await drafted(writer, message=None)
    url = f"{M}/outputs/{post['id']}"
    await refused(writer.post(f"{url}/submit"), "Fill in")
    body = {"version": post["version"], "body": "Our DGCA-approved drone is risk-free."}
    await ok(writer.patch(url, json=body))
    await refused(writer.post(f"{url}/submit"), "verified fact")


async def test_only_verified_claims_of_the_chosen_product_are_used(company):
    founder = await company("founder")
    product = await ok(founder.post("/api/sales/products", json={"sku": "D1", "name": "Drone"}))
    claims = f"/api/sales/products/{product['id']}/claims"
    held = {"evidence": "Test report 4"}
    good = await ok(founder.post(claims, json={"statement": "Weighs 9 kg", **held}))
    await ok(founder.post(claims, json={"statement": "Flies 90 minutes", **held}))
    await ok(founder.post(f"/api/sales/claims/{good['id']}/verify"))
    post = await drafted(founder, product_id=product["id"])
    assert "Weighs 9 kg" in post["body"] and "90 minutes" not in post["body"]
    assert "Flies 90 minutes" not in [f["text"] for f in post["facts"]]


async def test_a_model_may_not_add_facts_and_its_tokens_are_recorded(company, monkeypatch):
    writer = await company("marketing")
    invented = "Our drones paint 500 silos each year for 40 customers."
    model = Model([invented], [invented], [invented], [invented])
    monkeypatch.setattr(router, "get_default_model", lambda: model)
    post = await drafted(writer)
    assert "500" not in post["body"] and post["written_by"] == "template"
    assert MESSAGE in model.asked[0]
    # The agent's page needs no second review: the text has its own approval.
    history = await ok(writer.get("/api/agents/history"))
    shown = next(r for r in history["items"] if r["agent_name"] == "content-writer")
    assert shown["area"] == "marketing" and not shown["needs_review"]

    good = Model(["Nobody should hang from a rope to paint a silo. How do you do it?"])
    monkeypatch.setattr(router, "get_default_model", lambda: good)
    url = f"{M}/outputs/{post['id']}"
    now = await ok(writer.post(f"{url}/write", json={"instruction": "Shorter"}))
    assert now["written_by"] == "test-model" and now["body"].startswith("Nobody should")
    # Without a model there is nothing that could follow the instruction.
    monkeypatch.setattr(router, "get_default_model", lambda: None)
    await refused(writer.post(f"{url}/write", json={"instruction": "Longer"}), "language model")
    assert (await ok(writer.get(url)))["body"] == now["body"]


async def test_a_carousel_is_shown_and_downloaded_with_its_caption(company):
    writer, founder = await company("marketing"), await company("founder")
    points = [{"text": "Ropes are slow"}, {"text": "Scaffolding takes days"}]
    made = await drafted(
        writer, formats=["carousel"], points=points, link="https://company.example"
    )
    url = f"{M}/outputs/{made['id']}"
    assert made["slides"] == 4 and MESSAGE in made["caption"]
    page = await writer.get(f"{url}/slides/1")
    assert page.headers["content-type"] == "image/png" and page.content[:4] == b"\x89PNG"
    await refused(writer.get(f"{url}/slides/9"), "No slide", 404)
    drafts = await writer.get(f"{url}/slides")
    assert "draft" in drafts.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(drafts.content)) as pack:
        assert pack.namelist() == [f"slide-{n:02}.png" for n in range(1, 5)] + ["caption.txt"]
    await ok(writer.post(f"{url}/submit"))
    await approve(founder, await asked(founder, made["id"]))
    final = await writer.get(f"{url}/slides")
    assert "draft" not in final.headers["content-disposition"]
    # Without the stamp the picture is another one.
    assert (await writer.get(f"{url}/slides/1")).content != page.content

    now = await ok(writer.get(url))
    long = "## A\n" + "word " * 900 + "\n## B\nx\nCaption:\nHi"
    await ok(writer.patch(url, json={"version": now["version"], "body": long}))
    await refused(writer.post(f"{url}/submit"), "Slide 1 has too much")


async def test_a_plan_makes_drafts_and_approves_nothing(company, maker):
    writer = await company("marketing")
    settings, now = get_settings(), today()
    plan = {"name": "Weekly", "topics": ["Why ropes", "How drones hold still"], "every_days": 7,
            "next_on": str(now - timedelta(days=30)), "channels": ["linkedin", "x"],
            "formats": ["post"]}  # fmt: skip
    plan = await ok(writer.post(f"{M}/plans", json=plan))
    async with maker() as s:
        context = jobs.Context(session=s, settings=settings, maker=maker)
        told = await jobs.JOBS["prepare-content"].rehearse(context)
        assert told == {"would_start": ["Why ropes"]}
    assert (await ok(writer.get(f"{M}/briefs")))["total"] == 0

    assert await prepare(maker, settings, None) == {"briefs": 1, "written": 2, "failed": 0}
    # Missed weeks are not caught up, and a second run on the day adds nothing.
    assert await prepare(maker, settings, None) == {"briefs": 0, "written": 0, "failed": 0}
    shown = (await ok(writer.get(f"{M}/plans")))["items"][0]
    assert shown["used"] == 1 and shown["next_on"] == str(now + timedelta(days=7))
    async with maker() as s:
        states = {o.state.value for o in await s.scalars(select(ContentOutput))}
    assert states == {"draft"}
    # A changed list goes on with what has not been written about.
    topics = {"topics": ["News", "Why ropes", "How drones hold still"]}
    shown = await ok(writer.patch(f"{M}/plans/{plan['id']}", json=topics))
    assert shown["used"] == 1 and shown["topics"] == ["Why ropes", "News", "How drones hold still"]


async def test_planned_content_reaches_the_day_and_the_week(company):
    writer, founder = await company("marketing"), await company("founder")
    post = await drafted(writer)
    url = f"{M}/outputs/{post['id']}"
    day = str(date.today() - timedelta(days=1))
    await ok(writer.patch(url, json={"version": post["version"], "planned_on": day}))
    items = (await ok(writer.get("/api/tasks/next")))["items"]
    assert f"#/marketing/outputs/{post['id']}" in [i["link"] for i in items]
    tiles = (await ok(writer.get("/api/overview")))["tiles"]
    planned = next(t for t in tiles if t["label"] == "Content planned this week")
    assert planned["value"] == 1 and planned["alert"]
    assert (await ok(writer.get(f"{M}/calendar")))["items"][0]["late"]
    found = await ok(founder.get("/api/search", params={"q": "Safer silo"}))
    assert "Content" in str(found)
    await ok(writer.post(f"{url}/cancel", json={"reason": "Not now"}))
    assert (await ok(writer.get(f"{M}/calendar")))["items"] == []
