"""DuckDuckGo search integration (no API key required)."""

from bs4 import BeautifulSoup

from src.search_engines.base import BaseSearchEngine, SearchResult
from src.utils.http import AsyncHTTPClient
from src.utils.logging import get_logger

logger = get_logger(__name__)


class DuckDuckGoSearchEngine(BaseSearchEngine):
    """DuckDuckGo HTML search implementation."""

    BASE_URL = "https://html.duckduckgo.com/html"

    def __init__(self):
        super().__init__("duckduckgo", None)
        self.enabled = True  # No API key needed

    def is_available(self) -> bool:
        return True

    async def search(
        self,
        query: str,
        num_results: int = 10,
        **kwargs,
    ) -> list[SearchResult]:
        """Search using DuckDuckGo HTML interface."""
        results = []

        async with AsyncHTTPClient(rate_limit=0.5) as client:
            params = {"q": query, "kl": "us-en"}

            try:
                html = await client.get_text(self.BASE_URL, params=params)
                soup = BeautifulSoup(html, "html.parser")

                for _idx, result in enumerate(soup.select(".result")):
                    if len(results) >= num_results:
                        break

                    title_elem = result.select_one(".result__title")
                    url_elem = result.select_one(".result__url")
                    snippet_elem = result.select_one(".result__snippet")

                    if title_elem and url_elem:
                        results.append(
                            SearchResult(
                                title=title_elem.get_text(strip=True),
                                url=url_elem.get_text(strip=True),
                                snippet=snippet_elem.get_text(strip=True) if snippet_elem else "",
                                source="duckduckgo",
                                rank=len(results) + 1,
                            )
                        )

            except Exception as e:
                logger.error("DuckDuckGo search error", query=query, error=str(e))

        return results[:num_results]
