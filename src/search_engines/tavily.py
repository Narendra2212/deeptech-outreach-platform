"""Tavily Search API integration (AI-native web search, generous free tier)."""

from __future__ import annotations

import httpx

from src.search_engines.base import BaseSearchEngine, SearchResult
from src.utils.logging import get_logger

logger = get_logger(__name__)


class TavilySearchEngine(BaseSearchEngine):
    """Tavily Search API (`POST https://api.tavily.com/search`)."""

    BASE_URL = "https://api.tavily.com/search"

    def __init__(self, api_key: str, *, timeout: float = 15.0):
        super().__init__("tavily", api_key)
        self.timeout = timeout

    def is_available(self) -> bool:
        return self.enabled

    async def search(
        self,
        query: str,
        num_results: int = 10,
        **kwargs,
    ) -> list[SearchResult]:
        if not self.is_available():
            return []

        payload = {
            "api_key": self.api_key,
            "query": query,
            "max_results": min(20, max(1, num_results)),
            "search_depth": kwargs.get("search_depth", "basic"),
            "include_answer": False,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(self.BASE_URL, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:  # noqa: BLE001
            logger.error("Tavily search error", query=query, error=str(exc))
            raise

        results: list[SearchResult] = []
        for idx, item in enumerate(data.get("results", [])[:num_results]):
            url = (item.get("url") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    title=item.get("title", ""),
                    url=url,
                    snippet=item.get("content", ""),
                    source="tavily",
                    rank=idx + 1,
                    metadata={"score": item.get("score")},
                )
            )
        return results
