"""Celery's side of the automations.

Beat knows one entry: a tick each minute. What is due, and everything about each
job, is decided by :mod:`src.automation`, so a schedule changed on screen takes
effect without restarting anything. The history there also shows what ran.
"""

import asyncio
from datetime import timedelta
from functools import cache

from celery import shared_task

from src.config.settings import get_settings
from src.scheduler.celery_app import celery_app


def _alone(work):
    """Run in a fresh event loop, and leave no connection tied to it behind.

    A pooled connection belongs to the loop that opened it. The next task in this
    process has another loop, and would fail on a connection kept from this one.
    """
    from src.database.connection import engine

    async def run():
        try:
            return await work()
        finally:
            await engine.dispose()

    return asyncio.run(run())


@shared_task(ignore_result=True)
def automation_tick():
    """Queue the jobs that are due."""
    from src.automation.service import tick
    from src.database.connection import AsyncSessionLocal

    ids = _alone(lambda: tick(AsyncSessionLocal, get_settings()))
    for run_id in ids:
        run_automation.apply_async((run_id,), retry=False)
    return ids


# No Celery retries: the run's own record decides whether and when to try again.
@shared_task(max_retries=0, ignore_result=True)
def run_automation(run_id: int):
    from src.automation.service import execute
    from src.database.connection import AsyncSessionLocal

    return _alone(lambda: execute(AsyncSessionLocal, get_settings(), run_id))


@shared_task(max_retries=0, ignore_result=True)
def prepare_campaign(campaign_id: int):
    """Find companies or write emails for a campaign. Sends nothing."""
    from src.ai_engine.agents.providers import get_outreach_model
    from src.database.connection import AsyncSessionLocal
    from src.outreach.assistant import prepare
    from src.search_engines.manager import licensed_search

    async def work():
        model = await get_outreach_model()
        return await prepare(
            AsyncSessionLocal, get_settings(), campaign_id, model, search=licensed_search()
        )

    return _alone(work)


@shared_task(max_retries=0, ignore_result=True)
def do_funding_work(work_id: int):
    """Research investors or grants, or write a text. Sends and submits nothing."""
    from src.ai_engine.agents.providers import get_outreach_model
    from src.database.connection import AsyncSessionLocal
    from src.funding.work import run_all
    from src.search_engines.manager import licensed_search

    async def work():
        model = await get_outreach_model()
        return await run_all(
            AsyncSessionLocal, get_settings(), work_id, model, search=licensed_search()
        )

    return _alone(work)


@cache
def _studio():
    """The content studio, made ready once in each worker process."""
    from src.content_studio import worker
    from src.content_studio.app import prepare

    prepare()
    return worker


@shared_task(ignore_result=True)
def studio_tick():
    """Publish what is due in the content studio and run its light work."""
    return _studio().tick()


@shared_task(ignore_result=True)
def studio_media():
    """Render the content studio's videos and carousels, one at a time."""
    return _studio().media()


@shared_task(max_retries=0, ignore_result=True)
def dispatch_campaign_job(job_id: int):
    """Execute one queued v2 CampaignDispatchJob with reserve-before-send safety."""
    from src.database.connection import AsyncSessionLocal
    from src.platform.modules.campaigns.jobs import run_dispatch_job

    return _alone(lambda: run_dispatch_job(AsyncSessionLocal, job_id))


@shared_task(ignore_result=True)
def outbox_tick():
    """Relay due outbox events, sweep stuck dispatch jobs, and stage due sequence steps."""
    from src.database.connection import AsyncSessionLocal
    from src.platform.modules.campaigns.jobs import (
        process_outbox_events,
        stage_and_dispatch_due_sequences,
        sweep_stuck_dispatch_jobs,
    )

    def _enqueue_dispatch(job_id: int, dedupe_key: str) -> None:
        dispatch_campaign_job.apply_async((job_id,), task_id=dedupe_key, queue="mail", retry=False)

    async def work():
        swept = await sweep_stuck_dispatch_jobs(AsyncSessionLocal)
        outbox = await process_outbox_events(AsyncSessionLocal, enqueue_fn=_enqueue_dispatch)
        seq = await stage_and_dispatch_due_sequences(AsyncSessionLocal)
        return {"swept": swept, "outbox": outbox, "sequences": seq}

    return _alone(work)


celery_app.conf.beat_schedule = {
    "automation-tick": {
        "task": "src.scheduler.tasks.automation_tick",
        "schedule": timedelta(minutes=1),
        # A backlog of ticks is worth no more than one.
        "options": {"expires": 55},
    },
    "outbox-tick": {
        "task": "src.scheduler.tasks.outbox_tick",
        "schedule": timedelta(minutes=1),
        "options": {"expires": 55},
    },
    "studio-tick": {
        "task": "src.scheduler.tasks.studio_tick",
        "schedule": timedelta(minutes=1),
        "options": {"expires": 55},
    },
    "studio-media": {
        "task": "src.scheduler.tasks.studio_media",
        "schedule": timedelta(minutes=1),
        "options": {"expires": 55, "queue": "media"},
    },
}
