"""Base search engine interface."""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Optional, Dict, Any


@dataclass
class SearchResult:
    """Search result item."""
    title: str
    url: str
    snippet: str
    source: str
    rank: int
    metadata: Optional[Dict[str, Any]] = None


class BaseSearchEngine(ABC):
    """Abstract base class for search engines."""

    def __init__(self, name: str, api_key: Optional[str] = None):
        self.name = name
        self.api_key = api_key
        self.enabled = api_key is not None

    @abstractmethod
    async def search(
        self,
        query: str,
        num_results: int = 10,
        **kwargs,
    ) -> List[SearchResult]:
        """Execute search query."""
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Check if search engine is available."""
        pass
