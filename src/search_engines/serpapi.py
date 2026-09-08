"""SerpAPI integration for multiple search engines."""
from typing import List

from src.search_engines.base import BaseSearchEngine, SearchResult
from src.utils.logging import get_logger
from src.utils.http import AsyncHTTPClient

logger = get_logger(__name__)


class SerpAPISearchEngine(BaseSearchEngine):
    """SerpAPI implementation (supports Google, Bing, Yahoo, etc.)."""

    BASE_URL = "https://serpapi.com/search"

    def __init__(self, api_key: str, engine: str = "google"):
        super().__init__(f"serpapi_{engine}", api_key)
        self.engine = engine

    def is_available(self) -> bool:
        return self.enabled

    async def search(
        self,
        query: str,
        num_results: int = 10,
        **kwargs,
    ) -> List[SearchResult]:
        """Search using SerpAPI."""
        if not self.is_available():
            return []

        results = []

        async with AsyncHTTPClient(rate_limit=0.2) as client:
            params = {
                "api_key": self.api_key,
                "engine": self.engine,
                "q": query,
                "num": min(100, num_results),
            }
            params.update(kwargs)

            try:
                data = await client.get_json(self.BASE_URL, params=params)
                items = data.get("organic_results", [])

                for idx, item in enumerate(items[:num_results]):
                    result = SearchResult(
                        title=item.get("title", ""),
                        url=item.get("link", ""),
                        snippet=item.get("snippet", ""),
                        source=f"serpapi_{self.engine}",
                        rank=idx + 1,
                        metadata={
                            "displayed_url": item.get("displayed_url", ""),
                            "position": item.get("position", idx + 1),
                        }
                    )
                    results.append(result)

            except Exception as e:
                logger.error("SerpAPI search error", query=query, error=str(e))

        return results
