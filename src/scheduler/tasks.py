"""Celery tasks for scheduled operations."""

from datetime import datetime

from celery import shared_task
from celery.schedules import crontab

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
                results = validator.batch_verify(emails)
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
}
