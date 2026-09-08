"""LinkedIn public profile discovery."""
from typing import List, Dict, Any, Optional
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from src.utils.logging import get_logger
from src.utils.http import AsyncHTTPClient

logger = get_logger(__name__)


class LinkedInDiscovery:
    """Discovers public LinkedIn profiles and company pages."""

    BASE_URL = "https://www.linkedin.com"

    async def search_profiles(
        self,
        company: Optional[str] = None,
        role: Optional[str] = None,
        industry: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search for public LinkedIn profiles via Google."""
        from src.search_engines.manager import SearchEngineManager

        query_parts = ["site:linkedin.com"]
        if company:
            query_parts.append(f'"{company}"')
        if role:
            query_parts.append(f'"{role}"')
        if industry:
            query_parts.append(industry)

        query = " ".join(query_parts)

        search_manager = SearchEngineManager()
        results = await search_manager.search(query, num_results=20)

        profiles = []
        for result in results:
            if "linkedin.com/in/" in result.url or "linkedin.com/company/" in result.url:
                profile = await self._parse_profile(result.url, result.title)
                if profile:
                    profiles.append(profile)

        return profiles

    async def _parse_profile(self, url: str, title: str) -> Optional[Dict[str, Any]]:
        """Parse public LinkedIn profile."""
        try:
            async with AsyncHTTPClient(rate_limit=0.3) as client:
                html = await client.get_text(url)
                soup = BeautifulSoup(html, "html.parser")

                # Extract name and role from title
                name = title.split(" | ")[0] if " | " in title else title
                role = None
                if " - " in title:
                    role = title.split(" - ")[1].split(" | ")[0]

                # Extract public email if available
                email = None
                text = soup.get_text()
                import re
                emails = re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text)
                if emails:
                    email = emails[0]

                return {
                    "name": name[:300],
                    "role": role[:200] if role else None,
                    "company": None,
                    "linkedin_url": url,
                    "email": email,
                    "source": "linkedin_public",
                }
        except Exception as e:
            logger.debug("Failed to parse LinkedIn profile", url=url, error=str(e))
            return None

    async def discover_company_people(self, company_name: str) -> List[Dict[str, Any]]:
        """Discover people at a company via public search."""
        return await self.search_profiles(company=company_name, role="founder")
