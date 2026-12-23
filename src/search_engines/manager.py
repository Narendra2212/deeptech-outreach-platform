"""Search engine manager for multi-source discovery."""

import asyncio

from src.config.settings import get_settings
from src.search_engines.base import BaseSearchEngine, SearchResult
from src.search_engines.bing import BingSearchEngine
from src.search_engines.duckduckgo import DuckDuckGoSearchEngine
from src.search_engines.google import GoogleSearchEngine
from src.search_engines.serpapi import SerpAPISearchEngine
from src.utils.logging import get_logger

logger = get_logger(__name__)
settings = get_settings()


class SearchEngineManager:
    """Manages multiple search engines for comprehensive discovery."""

    def __init__(self):
        self.engines: list[BaseSearchEngine] = []
        self._initialize_engines()

    def _initialize_engines(self) -> None:
        """Initialize all available search engines."""
        # Google CSE
        if settings.google_api_key and settings.google_cse_id:
            self.engines.append(GoogleSearchEngine(settings.google_api_key, settings.google_cse_id))
            logger.info("Google CSE initialized")

        # Bing
        if settings.bing_api_key:
            self.engines.append(BingSearchEngine(settings.bing_api_key))
            logger.info("Bing Search initialized")

        # SerpAPI
        if settings.serpapi_key:
            self.engines.append(SerpAPISearchEngine(settings.serpapi_key))
            logger.info("SerpAPI initialized")

        # DuckDuckGo (always available, no API key)
        self.engines.append(DuckDuckGoSearchEngine())
        logger.info("DuckDuckGo initialized")

    async def search(
        self,
        query: str,
        num_results: int = 10,
        sources: list[str] | None = None,
    ) -> list[SearchResult]:
        """Search across all available engines."""
        engines = self.engines
        if sources:
            engines = [e for e in engines if e.name in sources]

        tasks = [
            engine.search(query, num_results=num_results)
            for engine in engines
            if engine.is_available()
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        all_results: list[SearchResult] = []
        seen_urls: set[str] = set()

        for engine_results in results:
            if isinstance(engine_results, Exception):
                logger.error("Search engine error", error=str(engine_results))
                continue

            for result in engine_results:
                normalized_url = result.url.lower().rstrip("/")
                if normalized_url not in seen_urls:
                    seen_urls.add(normalized_url)
                    all_results.append(result)

        # Sort by rank and deduplicate
        all_results.sort(key=lambda x: x.rank)
        return all_results[:num_results]

    async def search_multiple(
        self,
        queries: list[str],
        num_results: int = 10,
    ) -> list[SearchResult]:
        """Execute multiple search queries."""
        tasks = [self.search(q, num_results) for q in queries]
        results = await asyncio.gather(*tasks)

        all_results: list[SearchResult] = []
        seen_urls: set[str] = set()

        for query_results in results:
            for result in query_results:
                normalized_url = result.url.lower().rstrip("/")
                if normalized_url not in seen_urls:
                    seen_urls.add(normalized_url)
                    all_results.append(result)

        return all_results


class LicensedSearch(SearchEngineManager):
    """Only providers used through their own API with our key.

    Scraping a search engine's result page is against its terms, so lead and
    investor discovery does not use it.
    """

    def _initialize_engines(self) -> None:
        super()._initialize_engines()
        self.engines = [e for e in self.engines if not isinstance(e, DuckDuckGoSearchEngine)]

    async def search(
        self, query: str, num_results: int = 10, sources: list[str] | None = None
    ) -> list[SearchResult]:
        failure: Exception | None = None
        # One provider is enough; the next is asked only when it fails.
        for engine in self.engines:
            try:
                return await engine.search(query, num_results=num_results)
            except Exception as exc:  # noqa: BLE001 - reported if nobody answers
                failure = exc
        raise failure or RuntimeError("No search provider is configured")


def licensed_search() -> LicensedSearch | None:
    manager = LicensedSearch()
    return manager if manager.engines else None
