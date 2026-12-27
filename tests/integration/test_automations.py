"""Scheduled jobs: due once, run once, retried safely, and never hidden when they fail."""

from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from src.automation import jobs
from src.automation.models import AutomationRun, AutomationSetting, RunState
from src.automation.service import execute, tick
from src.config.settings import get_settings
from src.core.models import WorkItem
from src.dashboard.backend.routers import automations as router
from src.database.models import FundraisingRound, InvestorFirm
from src.database.types import utcnow
from src.investors.desk import read_and_score
from src.outreach.people import SYSTEM
from src.utils.site import SiteError
from tests.integration.conftest import requires_db
from tests.integration.helpers import Mailbox, ok, refused, site
from tests.integration.test_fundraising import make_target
from tests.integration.test_sales import make_lead

pytestmark = [pytest.mark.integration, requires_db]

A = "/api/automations"


@pytest.fixture(autouse=True)
def no_broker(monkeypatch):
    monkeypatch.setattr(router, "hand_over", lambda run_id: False)


def swap(monkeypatch, key, run, **values):
    job = replace(jobs.JOBS[key], run=run, **values)
    monkeypatch.setitem(jobs.JOBS, key, job)


async def make_due(maker, *keys):
    """Pretend the clock was last looked at just before each job's time."""
    async with maker() as s:
        for row in await s.scalars(select(AutomationSetting)):
            row.checked_until = utcnow() - timedelta(days=8) if row.job in keys else utcnow()
        await s.commit()


async def runs(maker, key):
    async with maker() as s:
        query = select(AutomationRun).where(AutomationRun.job == key).order_by(AutomationRun.id)
        return list(await s.scalars(query))


async def test_a_due_job_is_queued_once_and_runs_once(company, maker, monkeypatch):
    settings, done = get_settings(), []

    async def work(ctx):
        done.append(1)
        return {"count": 1}

    swap(monkeypatch, "rank-opportunities", work)
    assert await tick(maker, settings) == [], "nothing is due the moment it is installed"
    await make_due(maker, "rank-opportunities")
    [run_id] = await tick(maker, settings)
    assert await tick(maker, settings) == []
    await execute(maker, settings, run_id)
    await execute(maker, settings, run_id)
    assert done == [1]
    admin = await company("administrator")
    [shown] = (await ok(admin.get(f"{A}/runs?job=rank-opportunities")))["items"]
    assert (shown["state"], shown["result"], shown["requested_by"]) == (
        "succeeded", {"count": 1}, "schedule",
    )  # fmt: skip


async def test_a_job_that_was_removed_leaves_the_rest_working(company, maker):
    settings, gone = get_settings(), "crawl-opportunities"
    assert gone not in jobs.JOBS
    async with maker() as s:
        s.add(
            AutomationSetting(job=gone, is_enabled=True, checked_until=utcnow() - timedelta(days=8))
        )
        old = AutomationRun(job=gone, trigger="schedule", requested_by="schedule")
        s.add_all(
            [
                old,
                AutomationRun(
                    job=gone, trigger="schedule", requested_by="schedule", state=RunState.DEAD
                ),
            ]
        )
        await s.commit()
    assert await tick(maker, settings) == []
    await execute(maker, settings, old.id)
    [run, _] = await runs(maker, gone)
    assert (run.state, run.result) == (RunState.SKIPPED, {"reason": "This job no longer exists"})
    admin = await company("administrator")
    assert gone not in str(await ok(admin.get(A)))
    assert (await ok(admin.get(f"{A}/runs")))["items"] == []
    tiles = (await ok(admin.get("/api/overview")))["tiles"]
    [failures] = [t for t in tiles if t["label"] == "Automation failures"]
    assert failures["value"] == 0, "nobody could close a failure of a job that is gone"
    assert gone not in str(await ok(admin.get("/api/tasks/next")))


async def test_failures_wait_longer_each_time_then_need_a_person(company, maker, monkeypatch):
    settings, admin = get_settings(), await company("administrator")

    async def work(ctx):
        raise RuntimeError("GET https://x.example/?key=abc123&q=1 refused")

    swap(monkeypatch, "rank-opportunities", work, retries=1)
    await tick(maker, settings)
    await make_due(maker, "rank-opportunities")
    [first] = await tick(maker, settings)
    await execute(maker, settings, first)
    [run] = await runs(maker, "rank-opportunities")
    assert run.state == RunState.FAILED and "abc123" not in run.error and "[hidden]" in run.error
    assert await tick(maker, settings) == []
    await tick(maker, settings, now=utcnow() + timedelta(minutes=6))
    second = (await runs(maker, "rank-opportunities"))[-1].id
    await execute(maker, settings, second)
    last = (await runs(maker, "rank-opportunities"))[-1]
    assert (last.state, last.attempt, last.retry_of) == (RunState.DEAD, 2, first)

    notices = (await ok(admin.get("/api/notifications")))["items"]
    assert any("will not be tried again" in n["message"] for n in notices)
    assert (await ok(admin.get(A)))["problems"] == 1
    again = await ok(admin.post(f"{A}/runs/{last.id}/again"))
    assert again["retry_of"] == last.id and again["worker_reached"] is False
    assert (await ok(admin.get(A)))["problems"] == 0
    await refused(admin.post(f"{A}/runs/{last.id}/close", json={"note": "Fixed"}), "gave up")


async def test_a_job_switched_off_does_not_run(company, maker, monkeypatch):
    settings, admin = get_settings(), await company("administrator")
    key = "rank-opportunities"
    assert (await ok(admin.patch(f"{A}/{key}", json={"is_enabled": False})))["next_at"] is None
    await make_due(maker, key)
    assert await tick(maker, settings) == []

    # Switched off after it was queued.
    await ok(admin.patch(f"{A}/{key}", json={"is_enabled": True}))
    await make_due(maker, key)
    [run_id] = await tick(maker, settings)
    await ok(admin.patch(f"{A}/{key}", json={"is_enabled": False}))
    await execute(maker, settings, run_id)
    assert (await runs(maker, key))[-1].result == {"reason": "Switched off"}


async def test_who_may_see_run_and_change(company):
    sales, admin = await company("sales"), await company("administrator")
    assert {j["area"] for j in (await ok(sales.get(A)))["items"]} == {"sales", "marketing"}
    await refused(sales.get(f"{A}/runs?job=find-grants"), "No automation", 404)
    await refused(sales.post(f"{A}/find-grants/run", json={}), "No automation", 404)
    await refused(sales.patch(f"{A}/find-leads", json={"is_enabled": False}), "settings", 403)
    await ok(sales.post(f"{A}/find-leads/run", json={"dry_run": True}))
    await refused(admin.post(f"{A}/deduplicate/run", json={"dry_run": True}), "cannot be rehearsed")


async def test_a_schedule_is_checked_and_told_in_words(company):
    admin = await company("administrator")
    url = f"{A}/find-grants"
    assert (await ok(admin.get(A)))["items"][0]["schedule_words"] == "Every 15 minutes"
    changed = await ok(admin.patch(url, json={"schedule": "30 18 * * 5"}))
    assert changed["schedule_words"] == "Every Friday at 18:30" and changed["is_changed"]
    # 18:30 in India is 13:00 UTC.
    assert changed["next_at"].endswith("T13:00:00")
    await refused(admin.patch(url, json={"schedule": "* * * * *"}), "every five minutes")
    await refused(admin.patch(url, json={"schedule": "61 25 * * *"}), "cannot be read")
    assert not (await ok(admin.patch(url, json={"schedule": None})))["is_changed"]


async def test_a_rehearsal_keeps_nothing(company, maker):
    settings, sales = get_settings(), await company("sales")
    admin = await company("administrator")
    past = str(date.today() - timedelta(days=1))
    await make_lead(sales, next_follow_up_on=past)
    dry = await ok(admin.post(f"{A}/raise-follow-ups/run", json={"dry_run": True}))
    assert await execute(maker, settings, dry["id"]) == {"leads": 1}

    async def tasks():
        async with maker() as s:
            query = select(func.count(WorkItem.id)).where(WorkItem.kind == "follow_up")
            return await s.scalar(query)

    assert await tasks() == 0
    for expected in ({"leads": 1}, {"leads": 0}):
        real = await ok(admin.post(f"{A}/raise-follow-ups/run", json={}))
        assert await execute(maker, settings, real["id"]) == expected
        assert await tasks() == 1


async def test_a_stopped_worker_is_noticed_and_one_copy_runs_at_a_time(company, maker, monkeypatch):
    settings = get_settings()

    async def work(ctx):
        return {}

    swap(monkeypatch, "rank-opportunities", work)
    async with maker() as s:
        stuck = AutomationRun(
            job="rank-opportunities", trigger="schedule", state=RunState.RUNNING,
            started_at=utcnow(), requested_by="schedule",
        )  # fmt: skip
        other = AutomationRun(job="rank-opportunities", trigger="person", requested_by="A person")
        s.add_all([stuck, other])
        await s.commit()
    await execute(maker, settings, other.id)
    assert (await runs(maker, "rank-opportunities"))[1].result == {
        "reason": "It was already running"
    }
    await tick(maker, settings, now=utcnow() + timedelta(hours=2))
    assert "worker stopped" in (await runs(maker, "rank-opportunities"))[0].error


async def test_a_retried_send_job_does_not_write_twice(company, maker, monkeypatch):
    """The job fails after the message went out. Running it again sends nothing."""
    from src.integrations import gmail
    from src.outreach import sending
    from tests.integration.test_fundraising import make_message, make_person, make_target

    settings = get_settings()
    team, founder = await company("fundraising"), await company("founder")
    _, firm, target = await make_target(team)
    person = await make_person(team, firm)
    message = await make_message(team, person, target)
    url = f"/api/fundraising/messages/{message['id']}"
    await ok(founder.post(f"{url}/approve"))
    await ok(founder.post(f"{url}/reserve-send"))

    mailbox = Mailbox()
    monkeypatch.setattr(gmail, "GmailClient", lambda credentials: mailbox)
    monkeypatch.setattr(gmail.GmailCredentials, "from_settings", classmethod(lambda cls: None))
    monkeypatch.setattr(sending, "in_working_hours", lambda *a: True)
    from src.investors import outreach

    real = outreach.sync_sent

    async def broken(session):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(outreach, "sync_sent", broken)
    first = await ok(founder.post(f"{A}/send-mail/run", json={}))
    await execute(maker, settings, first["id"])
    assert len(mailbox.sent) == 1
    assert (await runs(maker, "send-mail"))[0].state == RunState.DEAD

    monkeypatch.setattr(outreach, "sync_sent", real)
    second = await ok(founder.post(f"{A}/runs/{first['id']}/again"))
    result = await execute(maker, settings, second["id"])
    assert result["sent"] == 0 and len(mailbox.sent) == 1


def test_missed_times_are_found_in_the_company_zone():
    from zoneinfo import ZoneInfo

    from src.automation.schedule import next_time

    zone = ZoneInfo("Asia/Kolkata")
    after = datetime(2027, 1, 4, 3, 30)  # Monday, 09:00 in India
    assert next_time("0 9 * * 1", after, zone) == datetime(2027, 1, 11, 3, 30)
    assert next_time("*/15 * * * *", after, zone) == datetime(2027, 1, 4, 3, 45)


HOME = "<title>Fund</title><p>We are a venture fund. We invest in robotics at seed.</p>"


async def test_investors_are_read_once_and_scored(company, maker):
    team = await company("fundraising")
    round_, firm, _ = await make_target(team)
    async with maker() as s:
        (await s.get(FundraisingRound, round_["id"])).status = "active"
        (await s.get(InvestorFirm, firm["id"])).website = "https://ventures.example"
        await s.commit()
        first = await read_and_score(s, SYSTEM, get_settings(), read=site(home=HOME))
        assert (first["read"], first["scored"]) == (1, 1) and first["facts"] > 0
        again = await read_and_score(s, SYSTEM, get_settings(), read=site(home=HOME))
        assert (again["read"], again["facts"], again["scored"]) == (0, 0, 1)
        await s.commit()

        async def broken(domain):
            raise SiteError("It did not answer")

        held = await s.get(InvestorFirm, firm["id"])
        held.researched_at = None
        await s.commit()
        assert (await read_and_score(s, SYSTEM, get_settings(), read=broken))["unreadable"] == 1
        await s.refresh(held)
        assert held.research_note == "It did not answer" and held.researched_at


async def test_searching_for_investors_needs_consent_and_a_provider(maker, monkeypatch):
    run, settings = jobs.JOBS["find-investors"].run, get_settings()
    async with maker() as s:
        context = jobs.Context(s, settings.model_copy())
        assert "is off" in (await run(context))["reason"]
        context.settings.investor_discovery_weekly = True
        monkeypatch.setattr("src.search_engines.manager.licensed_search", lambda: None)
        assert "No search provider" in (await run(context))["reason"]


async def test_a_coming_meeting_asks_for_preparation_once(company, maker):
    team = await company("fundraising")
    _, _, target = await make_target(team)
    starts = (utcnow() + timedelta(days=1)).replace(microsecond=0)
    body = {"target_id": target["id"], "title": "First call", "agenda": "Us",
            "starts_at": f"{starts.isoformat()}+00:00",
            "ends_at": f"{(starts + timedelta(minutes=30)).isoformat()}+00:00"}  # fmt: skip
    await ok(team.post("/api/meetings", json=body))
    async with maker() as s:
        context = jobs.Context(s, get_settings())
        run = jobs.JOBS["raise-follow-ups"].run
        assert (await run(context))["meetings"] == 1
        assert (await run(context))["meetings"] == 0
