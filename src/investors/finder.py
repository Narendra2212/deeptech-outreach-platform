"""Investor discovery and collection."""
from typing import List, Dict, Any, Optional

from src.search_engines.manager import SearchEngineManager
from src.utils.logging import get_logger
from src.utils.http import AsyncHTTPClient
from bs4 import BeautifulSoup

logger = get_logger(__name__)


class InvestorFinder:
    """Finds and collects investor data."""

    SEARCH_QUERIES = [
        "drone venture capital investors",
        "robotics VC firms",
        "AI investors seed stage",
        "deeptech hardware investors",
        "aerospace venture capital",
        "defense technology investors",
        "industrial automation investors",
        "computer vision investors",
    ]

    def __init__(self):
        self.search_manager = SearchEngineManager()

    async def find_all(self, sectors: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """Find investors across all sources."""
        results = []

        queries = self.SEARCH_QUERIES
        if sectors:
            queries = [f"{s} investors venture capital" for s in sectors]

        for query in queries[:5]:
            try:
                search_results = await self.search_manager.search(query, num_results=10)
                for result in search_results:
                    investor = await self._parse_investor_page(result.url, result.title)
                    if investor:
                        results.append(investor)
            except Exception as e:
                logger.error("Search failed", query=query, error=str(e))

        return results

    async def _parse_investor_page(self, url: str, title: str) -> Optional[Dict[str, Any]]:
        """Parse investor page."""
        try:
            async with AsyncHTTPClient(rate_limit=0.5) as client:
                html = await client.get_text(url)
                soup = BeautifulSoup(html, "html.parser")

                return {
                    "name": title[:500],
                    "investor_type": "vc",
                    "country": "unknown",
                    "website": url,
                    "investment_thesis": self._extract_text(soup, ["meta[name=description]", "p"]),
                    "sectors": self._extract_sectors(soup),
                    "raw_data": {"source": "search"},
                }
        except Exception as e:
            logger.debug("Failed to parse investor", url=url, error=str(e))
            return None

    def _extract_text(self, soup: BeautifulSoup, selectors: List[str]) -> str:
        for selector in selectors:
            elem = soup.select_one(selector)
            if elem:
                return elem.get_text(strip=True)[:2000]
        return ""

    def _extract_sectors(self, soup: BeautifulSoup) -> List[str]:
        text = soup.get_text().lower()
        sectors = []
        keywords = {
            "drone": ["drone", "uav"],
            "robotics": ["robot", "robotics"],
            "ai": ["ai", "artificial intelligence"],
            "aerospace": ["aerospace", "space"],
            "defence": ["defense", "defence"],
            "manufacturing": ["manufacturing", "industrial"],
        }
        for sector, kws in keywords.items():
            if any(kw in text for kw in kws):
                sectors.append(sector)
        return sectors if sectors else ["technology"]
