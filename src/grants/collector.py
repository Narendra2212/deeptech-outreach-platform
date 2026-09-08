"""Government grant collector."""
from typing import List, Dict, Any, Optional
from datetime import datetime

from bs4 import BeautifulSoup

from src.utils.logging import get_logger
from src.utils.http import AsyncHTTPClient
from src.config.constants import GOVERNMENT_PORTALS
from src.database.connection import AsyncSessionLocal
from src.database.models import Opportunity, OpportunityType

logger = get_logger(__name__)


class GovernmentGrantCollector:
    """Collects government grants from official portals."""

    def __init__(self):
        self.portals = GOVERNMENT_PORTALS
        self.collected = []

    async def collect_all(self, countries: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """Collect grants from all configured portals."""
        results = []

        for country, urls in self.portals.items():
            if countries and country not in countries:
                continue

            for url in urls:
                try:
                    grants = await self._collect_from_portal(url, country)
                    results.extend(grants)
                    logger.info("Collected grants", country=country, count=len(grants), url=url)
                except Exception as e:
                    logger.error("Failed to collect grants", country=country, url=url, error=str(e))

        return results

    async def _collect_from_portal(self, url: str, country: str) -> List[Dict[str, Any]]:
        """Collect grants from a single portal."""
        async with AsyncHTTPClient(rate_limit=0.5) as client:
            html = await client.get_text(f"https://{url}")
            soup = BeautifulSoup(html, "html.parser")

            grants = []

            # Look for grant listings
            for link in soup.find_all("a", href=True):
                href = link.get("href", "")
                text = link.get_text(strip=True).lower()

                if any(kw in text for kw in ["grant", "funding", "scheme", "call", "proposal"]):
                    grant_url = href if href.startswith("http") else f"https://{url}{href}"
                    grant = await self._parse_grant_page(grant_url, country)
                    if grant:
                        grants.append(grant)

            return grants

    async def _parse_grant_page(self, url: str, country: str) -> Optional[Dict[str, Any]]:
        """Parse individual grant page."""
        try:
            async with AsyncHTTPClient(rate_limit=0.5) as client:
                html = await client.get_text(url)
                soup = BeautifulSoup(html, "html.parser")

                title = soup.title.get_text(strip=True) if soup.title else "Unknown"
                description = self._extract_text(soup, ["meta[name=description]", "p"])

                return {
                    "name": title[:500],
                    "opportunity_type": OpportunityType.GOVERNMENT_PROGRAM,
                    "country": country,
                    "website": url,
                    "description": description[:2000],
                    "funding_amount": self._extract_funding(soup),
                    "application_closes": self._extract_deadline(soup),
                    "eligibility": self._extract_eligibility(soup),
                    "raw_data": {"source": "government", "country": country},
                }
        except Exception as e:
            logger.debug("Failed to parse grant page", url=url, error=str(e))
            return None

    def _extract_text(self, soup: BeautifulSoup, selectors: List[str]) -> str:
        for selector in selectors:
            elem = soup.select_one(selector)
            if elem:
                return elem.get_text(strip=True)
        return ""

    def _extract_funding(self, soup: BeautifulSoup) -> Optional[str]:
        import re
        text = soup.get_text()
        matches = re.findall(r"[\$€£]([\d,]+(?:\.\d+)?)\s*(K|M|B)?", text)
        return f"${matches[0][0]} {matches[0][1]}" if matches else None

    def _extract_deadline(self, soup: BeautifulSoup) -> Optional[str]:
        import re
        text = soup.get_text()
        matches = re.findall(r"(?:deadline|last date|closing)[:\s]*([\d]{1,2}[/-][\d]{1,2}[/-][\d]{2,4})", text, re.IGNORECASE)
        return matches[0] if matches else None

    def _extract_eligibility(self, soup: BeautifulSoup) -> Optional[str]:
        import re
        text = soup.get_text()
        matches = re.findall(r"(?:eligibility|who can apply)[:\s]*(.{0,500}?)(?:\n|\.\s)", text, re.IGNORECASE | re.DOTALL)
        return matches[0].strip() if matches else None
