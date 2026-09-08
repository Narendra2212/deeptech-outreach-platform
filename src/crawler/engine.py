"""Main crawler engine orchestrating all spiders."""
import asyncio
from typing import List, Optional, Dict, Any
from datetime import datetime

from scrapy.crawler import CrawlerProcess
from scrapy.settings import Settings as ScrapySettings

from src.config.settings import get_settings
from src.config.constants import SEARCH_QUERIES, TARGET_COUNTRIES
from src.utils.logging import get_logger
from src.database.models import ScrapingJob

logger = get_logger(__name__)
settings = get_settings()


class CrawlerEngine:
    """Orchestrates web crawling for all opportunity types."""

    def __init__(self):
        self.scrapy_settings = ScrapySettings()
        self._configure_scrapy()

    def _configure_scrapy(self) -> None:
        """Configure Scrapy settings."""
        self.scrapy_settings.setdict({
            "BOT_NAME": "deeptech_outreach",
            "USER_AGENT": settings.user_agent,
            "ROBOTSTXT_OBEY": settings.robotstxt_obey,
            "DOWNLOAD_DELAY": settings.crawl_delay,
            "CONCURRENT_REQUESTS": settings.max_concurrent_requests,
            "DOWNLOAD_TIMEOUT": settings.download_timeout,
            "RETRY_ENABLED": True,
            "RETRY_TIMES": 3,
            "RETRY_HTTP_CODES": [500, 502, 503, 504, 408, 429],
            "COOKIES_ENABLED": False,
            "TELNETCONSOLE_ENABLED": False,
            "LOG_LEVEL": "INFO" if not settings.debug else "DEBUG",
            "ITEM_PIPELINES": {
                "src.crawler.pipelines.validation.ValidationPipeline": 100,
                "src.crawler.pipelines.deduplication.DeduplicationPipeline": 200,
                "src.crawler.pipelines.storage.DatabasePipeline": 300,
                "src.crawler.pipelines.export.ExportPipeline": 400,
            },
            "DOWNLOADER_MIDDLEWARES": {
                "src.crawler.middlewares.rate_limit.RateLimitMiddleware": 50,
                "src.crawler.middlewares.proxy.ProxyMiddleware": 100,
                "src.crawler.middlewares.robots.RobotsTxtMiddleware": 150,
            },
            "AUTOTHROTTLE_ENABLED": True,
            "AUTOTHROTTLE_START_DELAY": 1,
            "AUTOTHROTTLE_MAX_DELAY": 10,
            "AUTOTHROTTLE_TARGET_CONCURRENCY": 2,
        })

    async def crawl_opportunities(
        self,
        sectors: Optional[List[str]] = None,
        countries: Optional[List[str]] = None,
        opportunity_types: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Crawl all opportunity types."""
        from src.crawler.spiders.opportunity_spider import OpportunitySpider
        from src.crawler.spiders.government_spider import GovernmentSpider

        logger.info(
            "Starting opportunity crawl",
            sectors=sectors,
            countries=countries,
        )

        process = CrawlerProcess(self.scrapy_settings)

        # Add opportunity spider
        process.crawl(
            OpportunitySpider,
            sectors=sectors,
            countries=countries,
            opportunity_types=opportunity_types,
        )

        # Add government spider
        process.crawl(
            GovernmentSpider,
            countries=countries,
        )

        # Run in thread pool to avoid blocking
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, process.start, False)

        return {
            "status": "completed",
            "timestamp": datetime.utcnow().isoformat(),
        }

    async def crawl_investors(
        self,
        sectors: Optional[List[str]] = None,
        countries: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Crawl investor data."""
        from src.crawler.spiders.investor_spider import InvestorSpider

        logger.info("Starting investor crawl", sectors=sectors, countries=countries)

        process = CrawlerProcess(self.scrapy_settings)
        process.crawl(InvestorSpider, sectors=sectors, countries=countries)

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, process.start, False)

        return {
            "status": "completed",
            "timestamp": datetime.utcnow().isoformat(),
        }

    async def crawl_startups(
        self,
        sectors: Optional[List[str]] = None,
        countries: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Crawl startup data."""
        from src.crawler.spiders.startup_spider import StartupSpider

        logger.info("Starting startup crawl", sectors=sectors, countries=countries)

        process = CrawlerProcess(self.scrapy_settings)
        process.crawl(StartupSpider, sectors=sectors, countries=countries)

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, process.start, False)

        return {
            "status": "completed",
            "timestamp": datetime.utcnow().isoformat(),
        }

    async def run_full_crawl(self) -> Dict[str, Any]:
        """Run complete crawl for all data types."""
        results = {}

        results["opportunities"] = await self.crawl_opportunities()
        results["investors"] = await self.crawl_investors()
        results["startups"] = await self.crawl_startups()

        return results
