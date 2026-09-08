"""Database storage pipeline."""
from typing import Dict, Any
import asyncio

from scrapy.exceptions import DropItem

from src.database.connection import AsyncSessionLocal
from src.database.models import Opportunity, Investor, Startup, Contact
from src.utils.logging import get_logger
from src.utils.validators import generate_slug

logger = get_logger(__name__)


class DatabasePipeline:
    """Stores scraped items in database."""

    async def _store_opportunity(self, item: Dict[str, Any]) -> None:
        """Store opportunity in database."""
        async with AsyncSessionLocal() as db:
            from sqlalchemy import select

            # Check if exists
            result = await db.execute(
                select(Opportunity).where(
                    Opportunity.slug == generate_slug(item["name"])
                )
            )
            existing = result.scalar_one_or_none()

            if existing:
                # Update existing
                for key, value in item.items():
                    if hasattr(existing, key) and value is not None:
                        setattr(existing, key, value)
                existing.is_active = True
            else:
                # Create new
                opportunity = Opportunity(**item)
                db.add(opportunity)

            await db.commit()

    async def _store_investor(self, item: Dict[str, Any]) -> None:
        """Store investor in database."""
        async with AsyncSessionLocal() as db:
            from sqlalchemy import select

            result = await db.execute(
                select(Investor).where(
                    Investor.slug == generate_slug(item["name"])
                )
            )
            existing = result.scalar_one_or_none()

            if existing:
                for key, value in item.items():
                    if hasattr(existing, key) and value is not None:
                        setattr(existing, key, value)
                existing.is_active = True
            else:
                investor = Investor(**item)
                db.add(investor)

            await db.commit()

    async def _store_startup(self, item: Dict[str, Any]) -> None:
        """Store startup in database."""
        async with AsyncSessionLocal() as db:
            from sqlalchemy import select

            result = await db.execute(
                select(Startup).where(
                    Startup.slug == generate_slug(item["name"])
                )
            )
            existing = result.scalar_one_or_none()

            if existing:
                for key, value in item.items():
                    if hasattr(existing, key) and value is not None:
                        setattr(existing, key, value)
            else:
                startup = Startup(**item)
                db.add(startup)

            await db.commit()

    def process_item(self, item: Dict[str, Any], spider) -> Dict[str, Any]:
        """Process and store item."""
        try:
            if spider.name == "opportunity" or spider.name == "government":
                asyncio.run(self._store_opportunity(item))
            elif spider.name == "investor":
                asyncio.run(self._store_investor(item))
            elif spider.name == "startup":
                asyncio.run(self._store_startup(item))

            logger.info("Item stored", spider=spider.name, name=item.get("name"))

        except Exception as e:
            logger.error("Storage failed", error=str(e), item=item.get("name"))
            raise DropItem(f"Storage failed: {str(e)}")

        return item
