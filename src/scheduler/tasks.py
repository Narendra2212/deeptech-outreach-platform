"""Celery tasks for scheduled operations."""

from dataclasses import replace
from datetime import datetime

from celery import shared_task
from celery.schedules import crontab

from src.config.constants import OpportunityType
from src.config.settings import get_settings
from src.crawler.engine import CrawlerEngine
from src.database.connection import AsyncSessionLocal
from src.database.models import Opportunity
from src.deduplication.engine import DeduplicationEngine
from src.email_verification.validator import EmailValidator
from src.scheduler.celery_app import celery_app
from src.utils.logging import get_logger

logger = get_logger(__name__)


class CrawlTasks:
    """Crawl task collection."""

    @staticmethod
    @shared_task(bind=True, max_retries=3)
    def daily_crawl(self):
        """Run daily crawl for all sources."""
        logger.info("Starting daily crawl")
        import asyncio

        async def _run():
            engine = CrawlerEngine()
            return await engine.run_full_crawl()

        return asyncio.run(_run())

    @staticmethod
    @shared_task(bind=True, max_retries=3)
    def weekly_deep_crawl(self):
        """Run weekly deep crawl."""
        logger.info("Starting weekly deep crawl")
        import asyncio

        async def _run():
            engine = CrawlerEngine()
            return await engine.crawl_opportunities(
                sectors=["ai", "drone", "robotics", "aerospace", "defence"],
                countries=["india", "usa", "uk", "israel", "singapore"],
            )

        return asyncio.run(_run())

    @staticmethod
    @shared_task
    def verify_emails_batch():
        """Verify pending emails in batch."""
        logger.info("Starting email verification batch")
        import asyncio

        async def _run():
            async with AsyncSessionLocal() as db:
                from sqlalchemy import select

                from src.database.models import Contact

                result = await db.execute(
                    select(Contact)
                    .where(Contact.email_status.in_(["unverified", "unknown"]))
                    .limit(100)
                )
                contacts = result.scalars().all()
                validator = EmailValidator()
                emails = [c.email for c in contacts if c.email]
                # Awaited, not batch_verify(): this task already runs inside an
                # event loop and asyncio.run() cannot nest.
                results = await validator.batch_verify_async(emails)
                for contact, verification in zip(contacts, results, strict=True):
                    contact.email_status = verification.status
                    contact.email_verified_at = datetime.utcnow()
                await db.commit()
                return {"verified": len(contacts)}

        return asyncio.run(_run())

    @staticmethod
    @shared_task
    def deduplicate_records():
        """Run deduplication on all entities."""
        logger.info("Starting deduplication")
        import asyncio

        async def _run():
            engine = DeduplicationEngine()
            return await engine.deduplicate_all()

        return asyncio.run(_run())

    @staticmethod
    @shared_task
    def generate_rankings():
        """Generate AI rankings for all opportunities."""
        logger.info("Generating rankings")
        import asyncio

        async def _run():
            from sqlalchemy import select

            from src.ai_engine.ranker import OpportunityRanker, StartupProfile
            from src.database.connection import AsyncSessionLocal

            async with AsyncSessionLocal() as db:
                result = await db.execute(select(Opportunity))
                opportunities = result.scalars().all()
                profile = StartupProfile(
                    name="Example DeepTech Startup",
                    sectors=["drone", "ai", "robotics"],
                    stage="seed",
                    trl_level="5",
                    technology_description="Autonomous drone swarm for industrial inspection",
                    location="india",
                    funding_needed=500000,
                )
                ranker = OpportunityRanker()
                scored = ranker.rank_opportunities(
                    [
                        {
                            "id": o.id,
                            "name": o.name,
                            "opportunity_type": o.opportunity_type,
                            "sectors": o.sectors,
                            "country": o.country,
                            "description": o.description,
                            "funding_amount": o.funding_amount,
                            "funding_max": o.funding_max,
                            "application_closes": o.application_closes,
                            "is_rolling": o.is_rolling,
                            "investment_stage": o.investment_stage,
                            "trl_level": o.trl_level,
                        }
                        for o in opportunities
                    ],
                    profile,
                )
                for item in scored:
                    for opp in opportunities:
                        if opp.id == item["id"]:
                            opp.opportunity_score = item["opportunity_score"]
                            opp.priority = item["priority"]
                            break
                await db.commit()
                return {"ranked": len(scored)}

        return asyncio.run(_run())


class GrantTasks:
    """Grant discovery and deadline tracking."""

    @staticmethod
    @shared_task(bind=True, max_retries=2)
    def discover_grants(self, countries: list[str] | None = None):
        """Crawl public funding portals and record what was found.

        Runs weekly rather than daily: government portals publish on a slow
        cycle, and crawling them nightly is impolite for no benefit.
        """
        logger.info("Starting grant discovery", countries=countries)
        import asyncio

        async def _run():
            from src.grants import CrawlBudget, GrantDiscoveryService, RobotsCache
            from src.grants.applications import save_discovered
            from src.utils.http import AsyncHTTPClient

            settings = get_settings()

            class _Fetcher:
                async def fetch(self, url: str):
                    async with AsyncHTTPClient(rate_limit=0.5) as client:
                        html = await client.get_text(url)
                        return (html, html) if html else None

            async def _fetch_text(url: str) -> str:
                async with AsyncHTTPClient(rate_limit=0.5) as client:
                    return await client.get_text(url)

            service = GrantDiscoveryService(
                _Fetcher(),
                robots=RobotsCache(user_agent=settings.user_agent, fetch_text=_fetch_text),
                budget=CrawlBudget(min_interval_seconds=settings.crawl_delay),
                respect_robots=settings.robotstxt_obey,
            )
            result = await service.discover(countries=countries)

            async with AsyncSessionLocal() as db:
                saved = await save_discovered(db, result.grants, settings)
                await db.commit()

            return {
                "grants": len(result.grants),
                "saved": saved,
                "pages_fetched": result.pages_fetched,
                "robots_blocked": result.robots_blocked,
                "needing_review": len(result.needing_review),
                "errors": len(result.errors),
            }

        return asyncio.run(_run())

    @staticmethod
    @shared_task
    def grant_deadline_report(trl_level: int | None = None):
        """Report grants closing soon, ordered by what needs attention first.

        Deliberately a report rather than an automated application: a grant
        application is a multi-week commitment and nothing here should start one
        without a person deciding to.
        """
        logger.info("Building grant deadline report")
        import asyncio

        async def _run():
            from sqlalchemy import select

            from src.grants import Urgency, rank_grants
            from src.grants.applications import company_profile, grant_of

            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(Opportunity).where(
                        Opportunity.is_active,
                        Opportunity.opportunity_type == OpportunityType.GRANT,
                    )
                )
                opportunities = result.scalars().all()

            grants = [grant_of(o) for o in opportunities]
            company = company_profile(get_settings())
            if trl_level is not None:
                company = replace(company, trl_level=trl_level)
            ranked = rank_grants(grants, company)

            urgent = [r for r in ranked if r.urgency in (Urgency.CRITICAL, Urgency.URGENT)]
            return {
                "assessed": len(ranked),
                "urgent": len(urgent),
                "names": [r.grant.name for r in urgent[:20]],
            }

        return asyncio.run(_run())


class OutreachTasks:
    """Outreach dispatch."""

    @staticmethod
    @shared_task(bind=True, max_retries=0)
    def dispatch_reserved_sends(self, limit: int = 25):
        """Deliver sends that a human has already approved and reserved.

        ``max_retries=0`` is deliberate. Celery retrying this task would re-enter
        dispatch for rows whose outcome is unknown, which is exactly how a
        duplicate reaches an investor. Failures are recorded on the ledger and
        resolved there, not by retrying.

        Does nothing unless Gmail is configured, so an unconfigured deployment
        cannot send.
        """
        logger.info("Starting outreach dispatch", limit=limit)
        import asyncio

        async def _run():
            from src.integrations.gmail import (
                GmailAuthError,
                GmailClient,
                GmailCredentials,
                OutreachDispatcher,
            )
            from src.investors.outreach import sync_sent as sync_investors
            from src.outreach.campaigns import run_due
            from src.outreach.sending import in_working_hours
            from src.sales.outreach import sync_sent as sync_customers

            settings = get_settings()
            if not in_working_hours(settings.company_timezone):
                return {"skipped": True, "reason": "Outside working hours"}
            try:
                credentials = GmailCredentials.from_settings()
            except GmailAuthError as exc:
                logger.warning("Gmail not configured; dispatch skipped", reason=str(exc))
                return {"skipped": True, "reason": str(exc)}

            client = GmailClient(credentials)

            async with AsyncSessionLocal() as db:
                campaigns = await run_due(db, settings)
                # Queued before any provider call, so a crash cannot send twice.
                await db.commit()
                dispatcher = OutreachDispatcher(db, client)
                report = await dispatcher.run(limit=limit)
                await sync_customers(db)
                await sync_investors(db)
                await db.commit()

            return {
                "campaigns": campaigns,
                "sent": report.sent,
                "failed": report.failed,
                # Each ambiguous row needs a human to confirm whether it
                # arrived. Surfaced here so monitoring can alert on it.
                "ambiguous": [o.ledger_id for o in report.ambiguous],
            }

        return asyncio.run(_run())

    @staticmethod
    @shared_task(bind=True, max_retries=0)
    def sync_mail_replies(self):
        """Bring replies in, if the owner allowed this service to read the mailbox."""
        import asyncio

        async def _run():
            from src.integrations.gmail import GmailAuthError, GmailClient, GmailCredentials
            from src.outreach.inbox import sync_replies

            try:
                client = GmailClient(GmailCredentials.from_settings())
                if not await client.able_to("read"):
                    return {"skipped": True, "reason": "Reading the mailbox is not allowed"}
            except GmailAuthError as exc:
                return {"skipped": True, "reason": str(exc)}
            async with AsyncSessionLocal() as db:
                counts = await sync_replies(db, client, get_settings())
                await db.commit()
            return counts

        return asyncio.run(_run())

    @staticmethod
    @shared_task(bind=True, max_retries=0)
    def discover_leads(self):
        """Search for new organisations and read their websites. Off unless enabled."""
        import asyncio

        async def _run():
            from src.outreach.people import SYSTEM
            from src.sales.leadgen import nightly
            from src.search_engines.manager import licensed_search

            if not get_settings().lead_discovery_nightly:
                return {"skipped": True, "reason": "LEAD_DISCOVERY_NIGHTLY is off"}
            search = licensed_search()
            if search is None:
                return {"skipped": True, "reason": "No search provider is configured"}
            async with AsyncSessionLocal() as db:
                return await nightly(db, SYSTEM, search)

        return asyncio.run(_run())

    @staticmethod
    @shared_task
    def remind_task_deadlines():
        """Raise compliance tasks, then notify people whose tasks are due or overdue."""
        import asyncio

        async def _run():
            from src.compliance.service import sweep
            from src.core.work import sweep_deadlines

            async with AsyncSessionLocal() as db:
                raised = await sweep(db)
                # Kept even if the second part fails.
                await db.commit()
                counts = await sweep_deadlines(db) | {"compliance": raised}
                await db.commit()
            return counts

        return asyncio.run(_run())


class ReportTasks:
    """The weekly company report."""

    @staticmethod
    @shared_task(bind=True, max_retries=0)
    def prepare_weekly_report(self):
        """Prepare last week's report if it is Monday morning or later and there is none."""
        import asyncio

        async def _run():
            from src.outreach.people import SYSTEM
            from src.reports.service import ReportError, prepare_if_due

            async with AsyncSessionLocal() as db:
                try:
                    report = await prepare_if_due(db, SYSTEM, get_settings())
                except ReportError as exc:
                    # A person prepared it in the same moment.
                    return {"skipped": True, "reason": str(exc)}
                if report is None:
                    return {"skipped": True, "reason": "Not due"}
                await db.commit()
                return {"report": report.id}

        return asyncio.run(_run())


# Celery Beat schedule
# NOTE: @shared_task registers tasks under "<module>.<function_name>",
# ignoring the wrapping `crawl_tasks` class used purely for namespacing here.
# The task names below match what Celery actually registers (verified via
# `celery_app.tasks.keys()`) -- the previous "...tasks.crawl_tasks.<name>"
# form does not match any registered task and would fail at runtime with
# "Received unregistered task" for every scheduled job.
celery_app.conf.beat_schedule = {
    "daily-crawl": {
        "task": "src.scheduler.tasks.daily_crawl",
        "schedule": crontab(hour=2, minute=0),
    },
    "weekly-deep-crawl": {
        "task": "src.scheduler.tasks.weekly_deep_crawl",
        "schedule": crontab(day_of_week=0, hour=3, minute=0),
    },
    "email-verification": {
        "task": "src.scheduler.tasks.verify_emails_batch",
        "schedule": crontab(hour=4, minute=0),
    },
    "deduplication": {
        "task": "src.scheduler.tasks.deduplicate_records",
        "schedule": crontab(day_of_week=1, hour=5, minute=0),
    },
    "ranking": {
        "task": "src.scheduler.tasks.generate_rankings",
        "schedule": crontab(hour=6, minute=0),
    },
    # Weekly, not daily: government portals publish on a slow cycle and
    # crawling them nightly is impolite for no benefit.
    "grant-discovery": {
        "task": "src.scheduler.tasks.discover_grants",
        "schedule": crontab(day_of_week=2, hour=3, minute=30),
    },
    "grant-deadline-report": {
        "task": "src.scheduler.tasks.grant_deadline_report",
        "schedule": crontab(hour=7, minute=0),
    },
    "task-deadlines": {
        "task": "src.scheduler.tasks.remind_task_deadlines",
        "schedule": crontab(minute=10),
    },
    # Hourly because this schedule is in UTC and the week is the company's. The
    # task does nothing once the week's report exists.
    "weekly-report": {
        "task": "src.scheduler.tasks.prepare_weekly_report",
        "schedule": crontab(minute=25),
    },
    "mail-replies": {
        "task": "src.scheduler.tasks.sync_mail_replies",
        "schedule": crontab(minute="5-59/15"),
    },
    "lead-discovery": {
        "task": "src.scheduler.tasks.discover_leads",
        "schedule": crontab(hour=20, minute=20),
    },
    # Runs all day because this schedule is in UTC; the task itself does nothing
    # outside the company's working hours. Outreach that arrives at 03:00 reads
    # as automated, which is the opposite of the intent.
    "outreach-dispatch": {
        "task": "src.scheduler.tasks.dispatch_reserved_sends",
        "schedule": crontab(minute="*/15"),
    },
}
