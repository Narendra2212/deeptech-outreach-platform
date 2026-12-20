"""Compliant LinkedIn discovery, using search-engine metadata only.

This module never contacts LinkedIn. It reads what Google, Bing, SerpAPI or
DuckDuckGo already indexed, which is those providers' data served under their
terms. See :mod:`src.integrations.linkedin.policy` for the reasoning.

What this gives you, and what it does not
-----------------------------------------
It gives a decision-maker's name, public headline and LinkedIn URL — enough to
identify who to approach and to deduplicate against existing records.

It does not give an email address. Those come from the firm's own site through
:mod:`src.investors.enrichment`, which records whether an address was published
or inferred. Harvesting a contact from LinkedIn would breach the terms and
produce an address with no usable provenance.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Sequence

from src.integrations.linkedin.policy import (
    LinkedInPolicyError,
    LinkedInReference,
    assert_not_linkedin_fetch,
    parse_linkedin_reference,
)
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = ["LinkedInDiscoveryResult", "LinkedInSearchService", "SearchProvider"]

#: Seniority terms worth targeting at an investment firm.
_DECISION_MAKER_TERMS = (
    "partner",
    "general partner",
    "managing partner",
    "principal",
    "investment director",
    "managing director",
    "founder",
    "co-founder",
)


class SearchProvider(Protocol):
    """Matches :class:`~src.search_engines.manager.SearchEngineManager`."""

    async def search(self, query: str, num_results: int = 10, sources: list[str] | None = None): ...


@dataclass
class LinkedInDiscoveryResult:
    """References found, and what was rejected."""

    references: list[LinkedInReference] = field(default_factory=list)
    queries_run: list[str] = field(default_factory=list)
    non_linkedin_skipped: int = 0

    @property
    def profiles(self) -> list[LinkedInReference]:
        return [r for r in self.references if r.is_profile]

    @property
    def companies(self) -> list[LinkedInReference]:
        return [r for r in self.references if r.is_company]


class LinkedInSearchService:
    """Finds LinkedIn identities through a search engine."""

    def __init__(self, provider: SearchProvider):
        self.provider = provider

    @staticmethod
    def build_query(
        *,
        company: str | None = None,
        role: str | None = None,
        keywords: Sequence[str] = (),
    ) -> str:
        """Build a site-scoped search query.

        Scoped with ``site:linkedin.com/in`` so the search engine returns
        profiles rather than arbitrary pages mentioning LinkedIn.
        """
        parts = ["site:linkedin.com/in"]
        if company:
            parts.append(f'"{company}"')
        if role:
            parts.append(f'"{role}"')
        parts.extend(keywords)
        return " ".join(parts)

    async def find_decision_makers(
        self,
        company: str,
        *,
        roles: Sequence[str] = _DECISION_MAKER_TERMS,
        per_role: int = 5,
        max_roles: int = 4,
    ) -> LinkedInDiscoveryResult:
        """Find likely decision makers at a firm.

        Args:
            company: Firm name, quoted into the query.
            roles: Seniority terms to search for.
            per_role: Results requested per role.
            max_roles: Cap on roles searched, since each is a paid query on
                Google CSE and SerpAPI.
        """
        result = LinkedInDiscoveryResult()
        seen: set[str] = set()

        for role in list(roles)[:max_roles]:
            query = self.build_query(company=company, role=role)
            result.queries_run.append(query)

            try:
                hits = await self.provider.search(query, num_results=per_role)
            except Exception as exc:
                logger.warning("LinkedIn search failed", query=query, error=str(exc))
                continue

            for hit in hits:
                url = getattr(hit, "url", "") or ""
                title = getattr(hit, "title", "") or ""

                reference = parse_linkedin_reference(
                    url=url, title=title, discovered_via="search"
                )
                if reference is None:
                    result.non_linkedin_skipped += 1
                    continue
                if reference.url in seen:
                    continue

                seen.add(reference.url)
                result.references.append(reference)

        logger.info(
            "LinkedIn discovery complete",
            company=company,
            profiles=len(result.profiles),
            queries=len(result.queries_run),
        )
        return result

    @staticmethod
    def fetch(url: str) -> None:
        """Always refuses.

        Present so that a caller reaching for a fetch finds an explicit refusal
        naming the alternative, rather than an absent method they implement
        themselves.

        Raises:
            LinkedInPolicyError: Always, for a LinkedIn URL.
        """
        # Raises for any LinkedIn host; the line below covers everything else.
        assert_not_linkedin_fetch(url)
        raise LinkedInPolicyError(
            "LinkedInSearchService does not fetch pages. Use "
            "find_decision_makers(), which reads search-engine metadata."
        )
