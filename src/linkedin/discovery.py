"""LinkedIn public profile discovery.

.. deprecated::
    Use :mod:`src.integrations.linkedin` instead.

This module previously fetched ``linkedin.com`` profile pages directly, parsed
them with BeautifulSoup, and harvested any email address found in the markup.
That breaches LinkedIn's User Agreement, which prohibits automated access to its
pages, and produced contact details with no usable provenance.

The page-fetching path has been removed rather than deprecated in place: leaving
it available would have meant a single call site could still breach the terms.
Discovery now returns identities assembled from search-engine metadata, which is
the search provider's index rather than LinkedIn's content.
"""

from typing import Any

from src.utils.logging import get_logger

logger = get_logger(__name__)


class LinkedInDiscovery:
    """Discovers public LinkedIn identities via search-engine metadata.

    Retained as a thin wrapper so existing callers keep working. New code should
    use :class:`src.integrations.linkedin.LinkedInSearchService` directly, which
    returns typed references with provenance.
    """

    BASE_URL = "https://www.linkedin.com"

    async def search_profiles(
        self,
        company: str | None = None,
        role: str | None = None,
        industry: str | None = None,
    ) -> list[dict[str, Any]]:
        """Find public LinkedIn identities.

        Returns name, role and URL taken from search results. **No email
        address is returned**: harvesting one from LinkedIn would breach the
        terms. Source contact details through
        :mod:`src.investors.enrichment`, which records whether an address was
        published or inferred.
        """
        from src.integrations.linkedin import parse_linkedin_reference
        from src.search_engines.manager import SearchEngineManager

        query_parts = ["site:linkedin.com/in"]
        if company:
            query_parts.append(f'"{company}"')
        if role:
            query_parts.append(f'"{role}"')
        if industry:
            query_parts.append(industry)

        results = await SearchEngineManager().search(
            " ".join(query_parts), num_results=20
        )

        profiles: list[dict[str, Any]] = []
        for result in results:
            reference = parse_linkedin_reference(
                url=getattr(result, "url", "") or "",
                title=getattr(result, "title", "") or "",
                discovered_via="search",
            )
            if reference is None:
                continue

            profiles.append(
                {
                    "name": (reference.display_name or "")[:300] or None,
                    "role": (reference.headline or "")[:200] or None,
                    "company": company,
                    "linkedin_url": reference.url,
                    # Deliberately absent. See the module docstring.
                    "email": None,
                    "source": "search_engine_metadata",
                }
            )

        logger.info(
            "LinkedIn identities discovered",
            company=company,
            count=len(profiles),
        )
        return profiles

    async def discover_company_people(self, company_name: str) -> list[dict[str, Any]]:
        """Discover people at a company via public search."""
        return await self.search_profiles(company=company_name, role="founder")
