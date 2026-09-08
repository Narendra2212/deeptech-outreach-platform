"""Deduplication pipeline."""
from typing import Dict, Any

from scrapy.exceptions import DropItem

from src.utils.logging import get_logger
from src.utils.cache import CacheManager

logger = get_logger(__name__)


class DeduplicationPipeline:
    """Deduplicates items based on URL and name."""

    def __init__(self):
        self.cache = CacheManager()
        self.seen_urls: set = set()

    def process_item(self, item: Dict[str, Any], spider) -> Dict[str, Any]:
        """Check for duplicates."""
        url = item.get("website", "")
        name = item.get("name", "").lower().strip()

        # Create unique key
        key = f"crawler:item:{hash(url + name)}"

        if self.cache.exists(key):
            logger.debug("Duplicate item dropped", url=url, name=name)
            raise DropItem(f"Duplicate: {name}")

        self.cache.set(key, True, ttl=86400 * 7)  # 7 days
        return item
