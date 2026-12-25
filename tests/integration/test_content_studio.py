"""The way from the platform into the content studio, and out again."""

import io
import logging
import re

import psycopg
import pytest
from sqlalchemy import text

from src.content_studio import auth, migrate, worker
from src.content_studio.app import app as studio, first_sources, hide_keys
from src.content_studio.db import DSN, one, q
from src.content_studio.industry_news.sources import DEFAULT_SOURCES
from tests.integration.conftest import PASSWORD, requires_db
from tests.integration.helpers import ok, refused

pytestmark = [pytest.mark.integration, requires_db]

OPEN = "/api/marketing/studio/open"
HOME = "/admin/pipeline"


@pytest.fixture(autouse=True)
def tables():
    """The studio's tables live in the main test database and outlast the company's.

    Held by one test at a time, because other test processes use the same people.
    """
    migrate.run()
    with psycopg.connect(DSN, autocommit=True) as lock:
        lock.execute("SELECT pg_advisory_lock(727275)")
        q("""UPDATE users SET platform_user_id = NULL,
                              email = 'before-' || gen_random_uuid() || '@example.com'""")
        yield


async def opened(client):
    """The same browser, now carrying the studio's cookie as well."""
    reply = await client.post(OPEN)
    assert reply.status_code == 204, reply.text
    kept = reply.headers["set-cookie"]
    assert "HttpOnly" in kept and "samesite=lax" in kept.lower()
    client.cookies = reply.cookies
    return client


def role_of(email):
    return one("SELECT role FROM users WHERE email = %s", (email,))["role"]


async def test_a_signed_in_person_works_in_the_studio(company):
    founder = await opened(await company("founder"))
    page = await founder.get(HOME)
    assert page.status_code == 200 and "Aerora" in page.text
    assert page.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    # The platform itself is untouched by the studio's addresses.
    assert (await ok(founder.get("/health")))["status"]
    assert await ok(founder.get("/api/marketing/options"))


async def test_the_role_follows_from_the_permissions(company):
    await opened(await company("founder"))
    writer = await opened(await company("marketing"))
    reader = await opened(await company("sales"))
    assert role_of("founder.one@example.com") == "owner"
    assert role_of("marketing.one@example.com") == "editor"
    assert role_of("sales.one@example.com") == "viewer"
    # A writer may not enter keys, and a reader may not make anything.
    assert (await writer.post("/admin/pipeline/settings/ai", data={})).status_code == 403
    made = await reader.post("/admin/pipeline/create/run", data={"topic": "Primer"})
    assert made.status_code == 403
    await refused((await company("accountant")).post(OPEN), "marketing.read", 403)


async def test_without_a_studio_session_every_page_leads_to_the_sign_in(company):
    stranger = await company.anonymous()
    reply = await stranger.get("/admin/pipeline?tab=1")
    assert reply.status_code == 303
    assert reply.headers["location"] == "/ui/#/studio?next=/admin/pipeline%3Ftab%3D1"
    assert (await stranger.post(OPEN)).status_code == 401
    shared = await company.anonymous(**{"X-API-Key": "shared-test-key"})
    assert (await shared.post(OPEN)).status_code in (401, 403)
    forged = await company.anonymous(Cookie=f"{auth.SESSION_COOKIE}=made-up")
    assert (await forged.get(HOME)).status_code == 303


async def test_signing_out_of_the_platform_closes_the_studio(company):
    founder = await opened(await company("founder"))
    assert (await founder.get(HOME)).status_code == 200
    assert (await founder.post("/api/auth/logout")).status_code in (200, 204)
    assert (await founder.get(HOME)).status_code == 303


async def test_a_blocked_or_changed_person_is_noticed_at_once(company, maker):
    writer = await opened(await company("marketing"))
    assert (await writer.get(HOME)).status_code == 200
    async with maker() as s:
        await s.execute(text("""UPDATE user_roles SET role = 'sales' WHERE user_id =
                    (SELECT id FROM users WHERE email = 'marketing.one@example.com')"""))
        await s.commit()
    assert (await writer.get(HOME)).status_code == 200
    assert role_of("marketing.one@example.com") == "viewer"
    async with maker() as s:
        await s.execute(
            text("UPDATE users SET is_active = false WHERE email LIKE 'marketing.one%'")
        )
        await s.commit()
    assert (await writer.get(HOME)).status_code == 303


async def test_another_site_cannot_post_for_a_signed_in_person(company):
    founder = await opened(await company("founder"))
    reply = await founder.post(
        "/admin/pipeline/create/run", headers={"Origin": "https://evil.test"}
    )
    assert reply.status_code == 403 and "Cross-site" in reply.text


async def test_the_studio_never_asks_for_a_password(company):
    founder = await opened(await company("founder"))
    for path in ("/admin/login", "/admin/users", "/admin/password"):
        assert (await founder.get(path)).status_code == 404, path
    assert PASSWORD not in (await founder.get(HOME)).text


async def test_every_link_in_the_studio_leads_somewhere(company):
    """Pages were left out when the studio came over; nothing may still point to them."""
    founder = await opened(await company("founder"))
    seen, queue, broken = set(), [HOME], []
    while queue:
        path = queue.pop()
        if path in seen:
            continue
        seen.add(path)
        reply = await founder.get(path)
        if reply.status_code >= 400:
            broken.append((path, reply.status_code))
        if "text/html" not in reply.headers.get("content-type", ""):
            continue
        for link in re.findall(r'href="?(/(?:admin|approvals|legal)[^"\s>#]*)', reply.text):
            link = link.replace("&amp;", "&").split("?")[0]
            if "export" not in link and "/oauth/" not in link and "/connect/" not in link:
                queue.append(link)
    assert not broken
    assert len(seen) > 25


def test_a_new_workspace_starts_with_the_default_news_feeds():
    q("DELETE FROM industry_news_sources")
    first_sources()
    count = one("SELECT count(*) AS n FROM industry_news_sources WHERE org_id = 1")["n"]
    assert count == len(DEFAULT_SOURCES)
    q("DELETE FROM industry_news_sources WHERE slug <> %s", (DEFAULT_SOURCES[0].slug,))
    first_sources()  # what somebody removed stays removed
    assert one("SELECT count(*) AS n FROM industry_news_sources WHERE org_id = 1")["n"] == 1


def test_the_tables_are_set_up_once():
    """Their locks would stop the pages that are open when a second process starts."""
    assert migrate.run() == []


def test_the_worker_runs_the_queue(monkeypatch):
    from src.scheduler import tasks

    ran = []
    monkeypatch.setattr(worker, "tick", lambda: ran.append("tick") or {"ran": 0})
    monkeypatch.setattr(worker, "media", lambda: ran.append("media") or {"ran": 0})
    tasks._studio.cache_clear()
    assert tasks.studio_tick.run() == {"ran": 0} and tasks.studio_media.run() == {"ran": 0}
    assert ran == ["tick", "media"]


def test_a_key_never_reaches_the_log(monkeypatch, caplog):
    monkeypatch.setenv("XAI_API_KEY", "xai-very-secret-value")
    handler = logging.StreamHandler(stream := io.StringIO())
    logging.getLogger().addHandler(handler)
    try:
        hide_keys()
        logging.getLogger("httpx").warning("sent %s", "xai-very-secret-value")
    finally:
        logging.getLogger().removeHandler(handler)
    assert "very-secret" not in stream.getvalue() and "sent" in stream.getvalue()


def test_the_studio_shows_no_interactive_api_pages():
    assert studio.docs_url is None and studio.openapi_url is None
