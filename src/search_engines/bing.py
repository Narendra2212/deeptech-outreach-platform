"""Bing Search API integration."""
from typing import List

from src.search_engines.base import BaseSearchEngine, SearchResult
from src.utils.logging import get_logger
from src.utils.http import AsyncHTTPClient

logger = get_logger(__name__)


class BingSearchEngine(BaseSearchEngine):
    """Bing Search API implementation."""

    BASE_URL = "https://api.bing.microsoft.com/v7.0/search"

    def __init__(self, api_key: str):
        super().__init__("bing", api_key)

    def is_available(self) -> bool:
        return self.enabled

    async def search(
        self,
        query: str,
        num_results: int = 10,
        **kwargs,
    ) -> List[SearchResult]:
        """Search using Bing API."""
        if not self.is_available():
            return []

        results = []
        offset = 0

        async with AsyncHTTPClient(rate_limit=0.5) as client:
            while len(results) < num_results:
                params = {
                    "q": query,
                    "count": min(50, num_results - len(results)),
                    "offset": offset,
                }
                headers = {"Ocp-Apim-Subscription-Key": self.api_key}

                try:
                    response = await client.get(
                        self.BASE_URL, params=params, headers=headers
                    )
                    data = await response.json()
                    items = data.get("webPages", {}).get("value", [])

                    for item in items:
                        result = SearchResult(
                            title=item.get("name", ""),
                            url=item.get("url", ""),
                            snippet=item.get("snippet", ""),
                            source="bing",
                            rank=len(results) + 1,
                            metadata={
                                "date_last_crawled": item.get("dateLastCrawled", ""),
                            }
                        )
                        results.append(result)

                    if not items:
                        break
                    offset += len(items)

                except Exception as e:
                    logger.error("Bing search error", query=query, error=str(e))
                    break

        return results[:num_results]
