"""Grant portal discovery with robots compliance and bounded crawling.

Replaces the unbounded link-following in ``collector.py``. The old approach
fetched every link whose text contained "grant", with no robots check, no depth
limit and no deduplication — which on a large portal means thousands of
requests against a government site.

What changed and why
--------------------
* **robots.txt is honoured.** These are public institutions; being blocked by
  one is both a technical and a relationship problem.
* **Crawling is bounded** by page count and per-host rate. An unbounded crawl of
  a funding portal is indistinguishable from a denial-of-service attempt.
* **URLs are deduplicated** across portals, because the same scheme is often
  listed on several sites and each duplicate costs a fetch and a review.
* **Nothing is fabricated.** A page that cannot be read yields an extraction
  marked for review rather than a plausible-looking record.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from src.config.constants import GOVERNMENT_PORTALS, Sector
from src.grants.extraction import ExtractedGrant, parse_grant_page
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "CrawlBudget",
    "DiscoveryResult",
    "GrantDiscoveryService",
    "PageFetcher",
    "RobotsCache",
    "looks_like_grant_link",
]

#: Link text that suggests a funding opportunity rather than site furniture.
_GRANT_KEYWORDS = (
    "grant",
    "funding",
    "scheme",
    "call for proposal",
    "call for application",
    "fellowship",
    "subsidy",
    "incentive",
    "challenge",
    "tender",
    "rfp",
    "solicitation",
    "programme",
    "program",
    "award",
)

#: Link text that looks relevant but never is.
_EXCLUDED_KEYWORDS = (
    "login",
    "sign in",
    "register",
    "contact",
    "privacy",
    "disclaimer",
    "sitemap",
    "accessibility",
    "feedback",
    "faq",
    "help",
    "archive",
    "terms",
    "cookie",
    "newsletter",
    "subscribe",
    "rss",
)

_BINARY_SUFFIXES = (
    ".zip",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".mp4",
    ".exe",
)


def looks_like_grant_link(text: str, href: str) -> bool:
    """Whether a link plausibly leads to a funding opportunity.

    Deliberately permissive on keywords but strict on exclusions: a missed grant
    costs an opportunity, while a crawled login page costs one wasted request.
    """
    lowered = (text or "").strip().lower()
    target = (href or "").lower()

    if not lowered or not target:
        return False
    if any(word in lowered for word in _EXCLUDED_KEYWORDS):
        return False
    if target.endswith(_BINARY_SUFFIXES):
        return False
    if target.startswith(("mailto:", "tel:", "javascript:", "#")):
        return False

    return any(word in lowered for word in _GRANT_KEYWORDS)


class PageFetcher(Protocol):
    """The fetch surface discovery depends on.

    Kept narrow so the existing HTTP client, the Crawl4AI adapter, or a test
    double are all interchangeable.
    """

    async def fetch(self, url: str) -> tuple[str, str] | None:
        """Return ``(html, text)`` for a URL, or ``None`` if unavailable."""
        ...


class RobotsCache:
    """Per-host robots.txt, fetched once and reused.

    A crawl that re-fetches robots.txt per page is itself impolite, so results
    are cached for the run.
    """

    def __init__(self, *, user_agent: str, fetch_text):
        self.user_agent = user_agent
        self._fetch_text = fetch_text
        self._parsers: dict[str, RobotFileParser | None] = {}
        self._lock = asyncio.Lock()

    async def allows(self, url: str) -> bool:
        """Whether robots.txt permits fetching this URL.

        A robots.txt that cannot be retrieved is treated as **allowing** the
        crawl, matching the RFC: an unreachable file is not a prohibition. A
        malformed one is treated the same way, because guessing intent from
        broken syntax is worse than proceeding politely.
        """
        host = urlparse(url).netloc.lower()
        if not host:
            return False

        async with self._lock:
            if host not in self._parsers:
                self._parsers[host] = await self._load(url, host)

        parser = self._parsers[host]
        if parser is None:
            return True
        try:
            return parser.can_fetch(self.user_agent, url)
        except Exception:
            return True

    async def _load(self, url: str, host: str) -> RobotFileParser | None:
        parsed = urlparse(url)
        robots_url = f"{parsed.scheme or 'https'}://{host}/robots.txt"
        try:
            content = await self._fetch_text(robots_url)
        except Exception as exc:
            logger.debug("robots.txt unavailable", host=host, error=str(exc))
            return None

        if not content:
            return None

        parser = RobotFileParser()
        try:
            parser.parse(content.splitlines())
        except Exception:
            return None
        return parser

    async def crawl_delay(self, url: str) -> float | None:
        """Any crawl-delay the host requests, which we honour over our own."""
        host = urlparse(url).netloc.lower()
        parser = self._parsers.get(host)
        if parser is None:
            return None
        try:
            delay = parser.crawl_delay(self.user_agent)
            return float(delay) if delay else None
        except Exception:
            return None


@dataclass
class CrawlBudget:
    """Hard limits on one discovery run.

    Without these, a single portal with a paginated listing can consume
    thousands of requests. The budget is per run, not per host, so one large
    portal cannot starve the others.
    """

    max_pages_per_portal: int = 25
    max_total_pages: int = 200
    min_interval_seconds: float = 2.0
    pages_fetched: int = field(default=0, init=False)

    def exhausted(self) -> bool:
        return self.pages_fetched >= self.max_total_pages

    def consume(self) -> None:
        self.pages_fetched += 1


@dataclass
class DiscoveryResult:
    """Outcome of a discovery run."""

    grants: list[ExtractedGrant] = field(default_factory=list)
    pages_fetched: int = 0
    robots_blocked: int = 0
    duplicates_skipped: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def needing_review(self) -> list[ExtractedGrant]:
        """Grants where something could not be extracted."""
        return [g for g in self.grants if g.needs_review]

    def render(self) -> str:
        return (
            f"Discovered {len(self.grants)} grants from {self.pages_fetched} pages "
            f"({len(self.needing_review)} need review, "
            f"{self.robots_blocked} robots-blocked, "
            f"{self.duplicates_skipped} duplicates, {len(self.errors)} errors)"
        )


class GrantDiscoveryService:
    """Discovers grants from configured public funding portals."""

    def __init__(
        self,
        fetcher: PageFetcher,
        *,
        robots: RobotsCache | None = None,
        budget: CrawlBudget | None = None,
        respect_robots: bool = True,
    ):
        self.fetcher = fetcher
        self.robots = robots
        self.budget = budget or CrawlBudget()
        self.respect_robots = respect_robots
        self._seen_urls: set[str] = set()

    @staticmethod
    def _canonical(url: str) -> str:
        parsed = urlparse(url)
        path = parsed.path.rstrip("/") or "/"
        return f"{parsed.netloc.lower()}{path}?{parsed.query}".rstrip("?")

    async def _allowed(self, url: str) -> bool:
        if not self.respect_robots or self.robots is None:
            return True
        return await self.robots.allows(url)

    async def discover(
        self,
        *,
        countries: Sequence[str] | None = None,
        portals: dict[str, list[str]] | None = None,
        sectors: Iterable[str] | None = None,
    ) -> DiscoveryResult:
        """Crawl portals and extract grant records.

        Args:
            countries: Restrict to these countries. All configured if omitted.
            portals: Override the portal registry, mainly for testing.
            sectors: Sector vocabulary to match against page text.

        Returns:
            Discovered grants plus the counts needed to tell a quiet run from a
            blocked one: a result with zero grants and high ``robots_blocked``
            means something different from zero grants and zero blocks.
        """
        registry = portals if portals is not None else GOVERNMENT_PORTALS
        vocabulary = list(sectors) if sectors is not None else [s.value for s in Sector]
        result = DiscoveryResult()

        for country, hosts in registry.items():
            if countries and country.lower() not in {c.lower() for c in countries}:
                continue

            for host in hosts:
                if self.budget.exhausted():
                    logger.info("Crawl budget exhausted", total=self.budget.pages_fetched)
                    return result

                await self._discover_portal(
                    host=host,
                    country=country,
                    vocabulary=vocabulary,
                    result=result,
                )

        logger.info(
            "Grant discovery complete",
            grants=len(result.grants),
            pages=result.pages_fetched,
            robots_blocked=result.robots_blocked,
        )
        return result

    async def _discover_portal(
        self,
        *,
        host: str,
        country: str,
        vocabulary: list[str],
        result: DiscoveryResult,
    ) -> None:
        base = host if host.startswith("http") else f"https://{host}"

        if not await self._allowed(base):
            result.robots_blocked += 1
            logger.info("Portal disallowed by robots.txt", host=host)
            return

        fetched = await self._fetch(base, result)
        if fetched is None:
            return
        html, _ = fetched

        links = self._extract_links(html, base)
        portal_pages = 0

        for text, href in links:
            if portal_pages >= self.budget.max_pages_per_portal:
                break
            if self.budget.exhausted():
                return

            canonical = self._canonical(href)
            if canonical in self._seen_urls:
                result.duplicates_skipped += 1
                continue
            self._seen_urls.add(canonical)

            if not await self._allowed(href):
                result.robots_blocked += 1
                continue

            await self._respect_delay(href)

            page = await self._fetch(href, result)
            if page is None:
                continue
            _, page_text = page
            portal_pages += 1

            grant = parse_grant_page(
                name=text or href,
                source_url=href,
                text=page_text,
                country=country,
                known_sectors=vocabulary,
            )
            result.grants.append(grant)

    async def _respect_delay(self, url: str) -> None:
        delay = self.budget.min_interval_seconds
        if self.robots is not None:
            requested = await self.robots.crawl_delay(url)
            if requested is not None:
                # The host's own request wins, even when slower than ours.
                delay = max(delay, requested)
        if delay > 0:
            await asyncio.sleep(delay)

    async def _fetch(self, url: str, result: DiscoveryResult) -> tuple[str, str] | None:
        try:
            page = await self.fetcher.fetch(url)
        except Exception as exc:
            result.errors.append(f"{url}: {exc}")
            logger.debug("Fetch failed", url=url, error=str(exc))
            return None

        if page is None:
            result.errors.append(f"{url}: no content")
            return None

        result.pages_fetched += 1
        self.budget.consume()
        return page

    @staticmethod
    def _extract_links(html: str, base: str) -> list[tuple[str, str]]:
        """Pull candidate grant links out of listing markup."""
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html or "", "html.parser")
        out: list[tuple[str, str]] = []
        seen: set[str] = set()

        for anchor in soup.find_all("a", href=True):
            href = anchor.get("href", "").strip()
            text = anchor.get_text(strip=True)

            if not looks_like_grant_link(text, href):
                continue

            absolute = urljoin(base, href)
            if urlparse(absolute).netloc != urlparse(base).netloc:
                # Off-site links are someone else's portal, reached on their
                # own terms rather than followed from here.
                continue
            if absolute in seen:
                continue
            seen.add(absolute)
            out.append((text, absolute))

        return out
