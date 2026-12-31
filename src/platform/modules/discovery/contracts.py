"""Public bounded-context contracts for the Discovery module (zero SQLAlchemy)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class DiscoveryProviderStatus:
    name: str
    configured: bool
    is_licensed_api: bool
    requires_api_key: bool


@dataclass(frozen=True, slots=True)
class DiscoverySearchHit:
    title: str
    url: str
    snippet: str
    source: str


class DiscoverySearchPort(Protocol):
    def list_providers(self) -> list[DiscoveryProviderStatus]: ...

    async def search(
        self,
        *,
        query: str,
        num_results: int = 10,
        sources: list[str] | None = None,
    ) -> list[DiscoverySearchHit]: ...
