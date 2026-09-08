"""Google Custom Search Engine integration."""
from typing import List, Optional, Dict, Any
import json

import httpx

from src.search_engines.base import BaseSearchEngine, SearchResult
from src.utils.logging import get_logger
from src.utils.http import AsyncHTTPClient

logger = get_logger(__name__)


class GoogleSearchEngine(BaseSearchEngine):
    """Google Custom Search Engine (CSE) implementation."""

    BASE_URL = "https://www.googleapis.com/customsearch/v1"

    def __init__(self, api_key: str, cse_id: str):
        super().__init__("google", api_key)
        self.cse_id = cse_id
        self.enabled = bool(api_key and cse_id)

    def is_available(self) -> bool:
        return self.enabled

    async def search(
        self,
        query: str,
        num_results: int = 10,
        **kwargs,
    ) -> List[SearchResult]:
        """Search using Google CSE API."""
        if not self.is_available():
            logger.warning("Google CSE not configured")
            return []

        results = []
        start = 1

        async with AsyncHTTPClient(rate_limit=0.5) as client:
            while len(results) < num_results and start <= 100:
                params = {
                    "key": self.api_key,
                    "cx": self.cse_id,
                    "q": query,
                    "num": min(10, num_results - len(results)),
                    "start": start,
                }

                try:
                    response = await client.get_json(self.BASE_URL, params=params)
                    items = response.get("items", [])

                    for idx, item in enumerate(items):
                        result = SearchResult(
                            title=item.get("title", ""),
                            url=item.get("link", ""),
                            snippet=item.get("snippet", ""),
                            source="google",
                            rank=len(results) + 1,
                            metadata={
                                "display_url": item.get("displayLink", ""),
                                "formatted_url": item.get("formattedUrl", ""),
                            }
                        )
                        results.append(result)

                    if not items:
                        break
                    start += 10

                except Exception as e:
                    logger.error("Google search error", query=query, error=str(e))
                    break

        return results[:num_results]
