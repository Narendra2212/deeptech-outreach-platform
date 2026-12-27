"""Optional crawler adapters. A plain page read comes first."""

from src.crawler.adapters.crawl4ai_adapter import (
    Crawl4AIAdapter,
    Crawl4AINotInstalledError,
    CrawlDecision,
    CrawlOutcome,
    CrawlRouter,
    RateLimiter,
    normalize_url,
)

__all__ = [
    "Crawl4AIAdapter",
    "Crawl4AINotInstalledError",
    "CrawlDecision",
    "CrawlOutcome",
    "CrawlRouter",
    "RateLimiter",
    "normalize_url",
]
