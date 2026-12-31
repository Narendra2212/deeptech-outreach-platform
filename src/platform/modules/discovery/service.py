"""Discovery application service wrapping SearchEngineManager behind explicit ports."""

from __future__ import annotations

from src.config.settings import get_settings
from src.platform.modules.discovery.contracts import (
    DiscoveryProviderStatus,
    DiscoverySearchHit,
    DiscoverySearchPort,
)
from src.search_engines.manager import SearchEngineManager


class DefaultDiscoveryAdapter:
    """Adapter translating SearchEngineManager into DiscoverySearchPort."""

    def list_providers(self) -> list[DiscoveryProviderStatus]:
        settings = get_settings()
        return [
            DiscoveryProviderStatus(
                name="tavily",
                configured=bool(settings.tavily_api_key),
                is_licensed_api=True,
                requires_api_key=True,
            ),
            DiscoveryProviderStatus(
                name="serpapi",
                configured=bool(settings.serpapi_key),
                is_licensed_api=True,
                requires_api_key=True,
            ),
            DiscoveryProviderStatus(
                name="duckduckgo",
                configured=True,
                is_licensed_api=False,
                requires_api_key=False,
            ),
        ]

    async def search(
        self,
        *,
        query: str,
        num_results: int = 10,
        sources: list[str] | None = None,
    ) -> list[DiscoverySearchHit]:
        manager = SearchEngineManager()
        results = await manager.search(query=query, num_results=num_results, sources=sources)
        return [
            DiscoverySearchHit(
                title=r.title,
                url=r.url,
                snippet=r.snippet,
                source=r.source,
            )
            for r in results
        ]


class DiscoveryService:
    def __init__(self, adapter: DiscoverySearchPort | None = None) -> None:
        self._adapter: DiscoverySearchPort = adapter or DefaultDiscoveryAdapter()

    def list_providers(self) -> list[DiscoveryProviderStatus]:
        return self._adapter.list_providers()

    async def search(
        self,
        *,
        query: str,
        num_results: int = 10,
        sources: list[str] | None = None,
    ) -> list[DiscoverySearchHit]:
        return await self._adapter.search(query=query, num_results=num_results, sources=sources)
