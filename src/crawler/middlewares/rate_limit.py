"""Rate limiting middleware."""

import time

from scrapy import signals
from scrapy.http import Request

from src.config.settings import get_settings
from src.utils.logging import get_logger

logger = get_logger(__name__)
settings = get_settings()


class RateLimitMiddleware:
    """Middleware for rate limiting requests."""

    def __init__(self):
        self.last_request_time: dict = {}
        self.min_delay = settings.crawl_delay

    @classmethod
    def from_crawler(cls, crawler):
        middleware = cls()
        crawler.signals.connect(middleware.spider_opened, signals.spider_opened)
        return middleware

    def spider_opened(self, spider):
        logger.info("Rate limit middleware activated", spider=spider.name)

    def process_request(self, request: Request, spider) -> Request | None:
        """Apply rate limiting."""
        domain = request.meta.get("download_slot", request.url.split("/")[2])

        now = time.time()
        last_time = self.last_request_time.get(domain, 0)
        elapsed = now - last_time

        if elapsed < self.min_delay:
            delay = self.min_delay - elapsed
            logger.debug("Rate limiting", domain=domain, delay=delay)
            time.sleep(delay)

        self.last_request_time[domain] = time.time()
        return None
