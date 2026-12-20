"""Startup data collection from public search results.

The previous version mapped a search result straight onto a startup record:
``title`` became the company name, ``url`` the website, ``snippet`` the
description. That records listicles and news coverage as companies — a search
for "drone startup funding" returns "Top 10 Drone Startups in 2025 |
TechCrunch", and the database gains a startup with that name and TechCrunch's
URL.

This version rejects anything that does not look like a company's own site, and
derives the name from the domain rather than from an article headline. Where it
cannot tell, it records nothing: a missing startup costs a lead, a fabricated
one costs the credibility of every record beside it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from src.search_engines.manager import SearchEngineManager
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = ["CollectedStartup", "StartupCollector", "looks_like_company_site"]

#: Hosts that publish *about* startups rather than being one.
_PUBLISHER_HOSTS = frozenset(
    {
        "techcrunch.com",
        "forbes.com",
        "bloomberg.com",
        "reuters.com",
        "businessinsider.com",
        "venturebeat.com",
        "wired.com",
        "cnbc.com",
        "economictimes.indiatimes.com",
        "yourstory.com",
        "inc42.com",
        "entrackr.com",
        "medium.com",
        "substack.com",
        "wikipedia.org",
        "crunchbase.com",
        "pitchbook.com",
        "tracxn.com",
        "dealroom.co",
        "linkedin.com",
        "twitter.com",
        "x.com",
        "facebook.com",
        "youtube.com",
        "reddit.com",
        "quora.com",
        "github.com",
        "angel.co",
        "wellfound.com",
    }
)

#: Title shapes that mark a listicle or news article rather than a company page.
_ARTICLE_MARKERS = (
    r"^\s*top\s+\d+",
    r"^\s*\d+\s+(?:best|top|leading|promising)",
    r"\bbest\s+\d+\b",
    r"\b(?:list|roundup|ranking)s?\b",
    r"\braises?\s+\$",
    r"\bfunding\s+round\b",
    r"\bseries\s+[a-d]\b.*\braise",
    r"\bnews\b",
    r"\d{4}\s*(?:guide|report|review)",
)

_ARTICLE_RE = re.compile("|".join(_ARTICLE_MARKERS), re.IGNORECASE)

#: Path segments that indicate editorial content on any host.
_ARTICLE_PATHS = (
    "/blog/",
    "/news/",
    "/article",
    "/posts/",
    "/p/",
    "/story/",
    "/press-release",
    "/insights/",
    "/resources/",
)


def _host(url: str) -> str:
    return (urlparse(url or "").hostname or "").lower().removeprefix("www.")


def _is_publisher(url: str) -> bool:
    host = _host(url)
    return any(host == p or host.endswith(f".{p}") for p in _PUBLISHER_HOSTS)


def looks_like_company_site(*, url: str, title: str) -> bool:
    """Whether a search result plausibly is a company's own site.

    Rejects known publishers, editorial paths and listicle-shaped titles. The
    bar is deliberately high: a false positive becomes a permanent junk record
    that someone later has to recognise and remove.
    """
    if not url or not title:
        return False
    if _is_publisher(url):
        return False

    path = (urlparse(url).path or "").lower()
    if any(marker in path for marker in _ARTICLE_PATHS):
        return False
    if _ARTICLE_RE.search(title):
        return False

    # A company's own site is usually reached at its root or a shallow path.
    return path.count("/") <= 3


def _company_name_from(url: str, title: str) -> str | None:
    """Derive a company name.

    Prefers the leading segment of the title, which is conventionally the site
    name, but falls back to the domain. Returns ``None`` when neither yields
    something that reads like a name.
    """
    head = re.split(r"[|\u2013\u2014\-:·]", title or "")[0].strip()
    # A plausible company name is short; a sentence is a tagline or a headline.
    if 1 < len(head) <= 60 and len(head.split()) <= 6:
        return head

    host = _host(url)
    if not host:
        return None
    label = host.split(".")[0]
    if len(label) < 2 or label in {"www", "app", "web", "home"}:
        return None
    return label.replace("-", " ").title()


@dataclass(frozen=True)
class CollectedStartup:
    """A startup candidate, with the search result it came from."""

    name: str
    website: str
    description: str | None = None
    sectors: tuple[str, ...] = ()
    source_query: str | None = None
    source_engine: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name[:500],
            "website": self.website,
            "description": (self.description or "")[:2000] or None,
            "sectors": list(self.sectors),
            "raw_data": {
                "source": self.source_engine,
                "query": self.source_query,
                "collection_method": "search_result_filtered",
            },
        }


@dataclass
class CollectionResult:
    """Outcome of a collection run."""

    startups: list[CollectedStartup] = field(default_factory=list)
    rejected_publishers: int = 0
    rejected_articles: int = 0
    duplicates: int = 0

    def render(self) -> str:
        return (
            f"Collected {len(self.startups)} startups "
            f"({self.rejected_publishers} publisher pages, "
            f"{self.rejected_articles} articles, "
            f"{self.duplicates} duplicates rejected)"
        )


class StartupCollector:
    """Collects startup candidates from public search results."""

    #: Queries are built from the requested sectors rather than hardcoded, so
    #: they cannot go stale the way a baked-in year does.
    QUERY_TEMPLATES = (
        "{sector} startup company",
        "{sector} technology company official site",
    )

    DEFAULT_SECTORS = ("drone", "robotics", "computer vision", "autonomous systems")

    def __init__(self, search_manager: Any | None = None):
        self.search_manager = search_manager or SearchEngineManager()

    def build_queries(self, sectors: Sequence[str]) -> list[str]:
        queries = [
            template.format(sector=sector)
            for sector in sectors
            for template in self.QUERY_TEMPLATES
        ]
        return list(dict.fromkeys(queries))

    async def collect(
        self,
        sectors: Sequence[str] | None = None,
        *,
        max_queries: int = 8,
        results_per_query: int = 10,
    ) -> CollectionResult:
        """Collect startup candidates.

        Args:
            sectors: Sectors to search. Defaults to the platform's focus areas.
            max_queries: Cap on queries issued, since each is a paid search on
                Google CSE and SerpAPI.
            results_per_query: Results requested per query.

        Returns:
            Candidates plus rejection counts, so a run that found nothing can be
            told apart from a run that found only publisher pages.
        """
        chosen = tuple(sectors) if sectors else self.DEFAULT_SECTORS
        queries = self.build_queries(chosen)[:max_queries]
        result = CollectionResult()
        seen: set[str] = set()

        for query in queries:
            try:
                hits = await self.search_manager.search(query, num_results=results_per_query)
            except Exception as exc:
                logger.error("Startup search failed", query=query, error=str(exc))
                continue

            for hit in hits:
                url = getattr(hit, "url", "") or ""
                title = getattr(hit, "title", "") or ""
                snippet = getattr(hit, "snippet", "") or ""

                if _is_publisher(url):
                    result.rejected_publishers += 1
                    continue
                if not looks_like_company_site(url=url, title=title):
                    result.rejected_articles += 1
                    continue

                name = _company_name_from(url, title)
                if not name:
                    result.rejected_articles += 1
                    continue

                host = _host(url)
                if host in seen:
                    result.duplicates += 1
                    continue
                seen.add(host)

                result.startups.append(
                    CollectedStartup(
                        name=name,
                        # The company's root, not the deep page we happened to find.
                        website=f"https://{host}",
                        description=snippet or None,
                        sectors=chosen,
                        source_query=query,
                        source_engine=getattr(hit, "source", None),
                    )
                )

        logger.info(
            "Startup collection complete",
            collected=len(result.startups),
            rejected_publishers=result.rejected_publishers,
            rejected_articles=result.rejected_articles,
        )
        return result

    async def collect_all(self, sectors: list[str] | None = None) -> list[dict[str, Any]]:
        """Collect startups as plain dictionaries.

        Retained for the existing crawler engine, which expects this shape.
        """
        result = await self.collect(sectors)
        return [s.as_dict() for s in result.startups]
