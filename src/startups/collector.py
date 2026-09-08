"""Startup data collector."""
from typing import List, Dict, Any, Optional

from src.search_engines.manager import SearchEngineManager
from src.utils.logging import get_logger

logger = get_logger(__name__)


class StartupCollector:
    """Collects startup data from public sources."""

    SEARCH_QUERIES = [
        "drone startup funding 2024 2025",
        "robotics startup series A",
        "AI computer vision startup",
        "autonomous systems startup",
        "industrial automation startup",
    ]

    def __init__(self):
        self.search_manager = SearchEngineManager()

    async def collect_all(self, sectors: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """Collect startups from all sources."""
        results = []

        queries = self.SEARCH_QUERIES
        if sectors:
            queries = [f"{s} startup funding" for s in sectors]

        for query in queries[:5]:
            try:
                search_results = await self.search_manager.search(query, num_results=10)
                for result in search_results:
                    startup = {
                        "name": result.title[:500],
                        "website": result.url,
                        "description": result.snippet[:2000],
                        "sectors": sectors or ["technology"],
                        "raw_data": {"source": result.source, "query": query},
                    }
                    results.append(startup)
            except Exception as e:
                logger.error("Startup search failed", query=query, error=str(e))

        return results
