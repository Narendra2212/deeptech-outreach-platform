"""Search engine manager for multi-source discovery."""
from typing import List, Set
import asyncio

from src.search_engines.base import BaseSearchEngine, SearchResult
from src.search_engines.google import GoogleSearchEngine
from src.search_engines.bing import BingSearchEngine
from src.search_engines.duckduckgo import DuckDuckGoSearchEngine
from src.search_engines.serpapi import SerpAPISearchEngine
from src.config.settings import get_settings
from src.utils.logging import get_logger

logger = get_logger(__name__)
settings = get_settings()


class SearchEngineManager:
    """Manages multiple search engines for comprehensive discovery."""

    def __init__(self):
        self.engines: List[BaseSearchEngine] = []
        self._initialize_engines()

    def _initialize_engines(self) -> None:
        """Initialize all available search engines."""
        # Google CSE
        if settings.google_api_key and settings.google_cse_id:
            self.engines.append(
                GoogleSearchEngine(settings.google_api_key, settings.google_cse_id)
            )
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
        sources: Optional[List[str]] = None,
    ) -> List[SearchResult]:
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

        all_results: List[SearchResult] = []
        seen_urls: Set[str] = set()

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
        queries: List[str],
        num_results: int = 10,
    ) -> List[SearchResult]:
        """Execute multiple search queries."""
        tasks = [self.search(q, num_results) for q in queries]
        results = await asyncio.gather(*tasks)

        all_results: List[SearchResult] = []
        seen_urls: Set[str] = set()

        for query_results in results:
            for result in query_results:
                normalized_url = result.url.lower().rstrip("/")
                if normalized_url not in seen_urls:
                    seen_urls.add(normalized_url)
                    all_results.append(result)

        return all_results
