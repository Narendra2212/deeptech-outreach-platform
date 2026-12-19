"""Investor discovery using the platform's existing search integrations.

Implements the ``find-vcs`` workflow from vc-fundraising-skill @ 04c37723 (MIT).

Provider substitution
---------------------
Upstream reaches for Apify and Exa. Neither is required here. Discovery runs on
the platform's existing :class:`~src.search_engines.manager.SearchEngineManager`
(Google CSE, Bing, SerpAPI, DuckDuckGo), which already handles availability and
cross-engine deduplication. Apify and Exa can be added later as optional
adapters behind :class:`SearchProvider`; nothing here assumes them.

Every candidate carries the URLs it was found through, so a fund in the list can
always be traced back to a page a person can open.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol, Sequence
from urllib.parse import urlparse

from src.investors.research.profiles import CompanyProfile, FundCandidate
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "DiscoveryResult",
    "InvestorDiscoveryService",
    "SearchProvider",
]

#: Hosts that aggregate or discuss funds rather than being funds themselves.
#: Candidates from these are still recorded, but not treated as a fund's own
#: site, because a directory listing is not a primary source.
_AGGREGATOR_HOSTS = frozenset(
    {
        "linkedin.com",
        "twitter.com",
        "x.com",
        "crunchbase.com",
        "pitchbook.com",
        "medium.com",
        "techcrunch.com",
        "wikipedia.org",
        "facebook.com",
        "youtube.com",
        "reddit.com",
    }
)

_FUND_NAME_NOISE = re.compile(
    r"\b(venture|ventures|capital|partners|fund|funds|vc|llp|llc|inc|ltd)\b",
    re.IGNORECASE,
)


class SearchProvider(Protocol):
    """The search surface discovery depends on.

    Matches :class:`~src.search_engines.manager.SearchEngineManager` so the real
    manager satisfies it without adaptation, and so an optional Apify or Exa
    adapter can be substituted without touching this module.
    """

    async def search_multiple(
        self, queries: list[str], num_results: int = 10
    ): ...


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def _is_aggregator(url: str) -> bool:
    host = _host(url)
    return any(host == h or host.endswith(f".{h}") for h in _AGGREGATOR_HOSTS)


def _fund_id(name: str) -> str:
    """Stable slug for a fund name, used as the upstream ``fund_id``."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "unknown"


def _normalise_fund_name(name: str) -> str:
    """Strip common suffixes so the same firm is not recorded twice."""
    cleaned = _FUND_NAME_NOISE.sub(" ", name)
    return re.sub(r"\s+", " ", cleaned).strip().lower()


@dataclass
class DiscoveryResult:
    """Outcome of a discovery run."""

    candidates: list[FundCandidate] = field(default_factory=list)
    queries_run: list[str] = field(default_factory=list)
    results_seen: int = 0
    skipped_aggregators: int = 0

    @property
    def evidenced_count(self) -> int:
        return sum(1 for c in self.candidates if c.is_evidenced)


class InvestorDiscoveryService:
    """Finds candidate funds for a company profile."""

    def __init__(self, provider: SearchProvider):
        self.provider = provider

    async def discover(
        self,
        profile: CompanyProfile,
        *,
        max_queries: int = 12,
        results_per_query: int = 10,
    ) -> DiscoveryResult:
        """Search for funds matching a profile.

        Args:
            profile: The fundraising brief driving the queries.
            max_queries: Cap on queries issued. Discovery fans out across
                sectors and geographies, so an unbounded profile could issue
                dozens of paid searches.
            results_per_query: Results requested per query.

        Returns:
            Candidates with the URLs they were found through. Aggregator and
            social links are counted but not promoted to a fund's own site.
        """
        queries = profile.search_queries()[:max_queries]
        if not queries:
            logger.warning("Profile produced no search queries", company=profile.company_name)
            return DiscoveryResult()

        results = await self.provider.search_multiple(
            queries, num_results=results_per_query
        )

        by_key: dict[str, dict] = {}
        skipped = 0

        for result in results:
            url = getattr(result, "url", "") or ""
            title = (getattr(result, "title", "") or "").strip()
            if not url or not title:
                continue

            if _is_aggregator(url):
                skipped += 1
                continue

            name = self._fund_name_from(title, url)
            if not name:
                continue

            key = _normalise_fund_name(name)
            entry = by_key.setdefault(
                key,
                {
                    "name": name,
                    "website": f"https://{_host(url)}" if _host(url) else None,
                    "sources": [],
                },
            )
            if url not in entry["sources"]:
                entry["sources"].append(url)

        candidates = [
            FundCandidate(
                fund_id=_fund_id(entry["name"]),
                fund_name=entry["name"],
                website=entry["website"],
                sectors=tuple(profile.sector),
                stages=(profile.stage,),
                geographies=tuple(profile.geo),
                source_urls=tuple(entry["sources"]),
                discovered_via="platform-search",
            )
            for entry in by_key.values()
        ]

        logger.info(
            "Investor discovery completed",
            company=profile.company_name,
            queries=len(queries),
            results=len(results),
            candidates=len(candidates),
            skipped_aggregators=skipped,
        )

        return DiscoveryResult(
            candidates=candidates,
            queries_run=queries,
            results_seen=len(results),
            skipped_aggregators=skipped,
        )

    @staticmethod
    def _fund_name_from(title: str, url: str) -> str:
        """Derive a fund name from a result title.

        Titles usually read "Acme Ventures | Seed investors in robotics", so the
        leading segment before a separator is taken. Falls back to the hostname,
        which is crude but traceable, rather than discarding the candidate.
        """
        head = re.split(r"[|\u2013\u2014\-:·]", title)[0].strip()
        if 2 < len(head) <= 80:
            return head

        host = _host(url)
        if not host:
            return ""
        return host.split(".")[0].replace("-", " ").title()

    @staticmethod
    def rank(
        candidates: Sequence[FundCandidate],
    ) -> list[FundCandidate]:
        """Order candidates by evidence strength.

        Discovery does not score fit; that is
        :func:`src.investors.scoring.score_investor_fit`. Ordering here only
        surfaces the better-sourced candidates first.
        """
        return sorted(
            candidates,
            key=lambda c: (len(c.source_urls), bool(c.website)),
            reverse=True,
        )
