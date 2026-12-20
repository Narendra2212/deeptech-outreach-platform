"""Crawl4AI adapter for JavaScript-heavy pages.

Crawl4AI (https://github.com/unclecode/crawl4ai, Apache-2.0) is a **pinned
dependency**, not vendored.

Scrapy stays primary
--------------------
The existing Scrapy engine remains the structured crawler for everything it can
already handle. This adapter exists only for pages Scrapy cannot render:
client-side funding portals, dynamic opportunity listings, and pages where
HTML-to-Markdown extraction is genuinely better than selector scraping.

:meth:`Crawl4AIAdapter.should_use` decides that, and
:class:`CrawlRouter` enforces the policy the brief requires: **the two crawlers
must not both run against the same URL.** A URL is routed once, and the decision
is recorded.

Operational controls
--------------------
URL-level deduplication, per-host rate limiting, bounded retries and robots
checks all live here rather than being assumed from the library, because the
library's defaults are tuned for convenience, not for crawling public
institutions politely.

Self-hosted by default: the adapter drives a local headless browser. Any hosted
Crawl4AI service must be configured explicitly, and the upstream promotional
banner is suppressed via ``CRAWL4AI_NO_CLOUD_NOTICE``.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from typing import Any, Iterable
from urllib.parse import urlparse, urlunparse

from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "Crawl4AIAdapter",
    "Crawl4AINotInstalledError",
    "CrawlDecision",
    "CrawlOutcome",
    "CrawlRouter",
    "RateLimiter",
    "normalize_url",
]

# The upstream banner writes to stderr on first crawler start and when a crawl is
# blocked. Harmless, but it pollutes production logs, so it is off by default.
os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")

#: Signals that a page is rendered client-side and Scrapy will see little.
_JS_MARKERS = (
    "__next_data__",
    "window.__nuxt__",
    "ng-version",
    "data-reactroot",
    "id=\"root\"></div>",
    "id='root'></div>",
    "id=\"app\"></div>",
)

#: Hosts known to require rendering. Checked before fetching anything.
_JS_HOSTS: frozenset[str] = frozenset()


class Crawl4AINotInstalledError(RuntimeError):
    """Raised when a Crawl4AI fetch is attempted without the dependency."""


class CrawlPolicyError(RuntimeError):
    """Raised when a crawl is refused by policy rather than by failure."""


def normalize_url(url: str) -> str:
    """Canonicalise a URL for deduplication.

    Lowercases scheme and host, drops the fragment, and strips a trailing slash.
    The query string is kept: on funding portals it usually selects the
    opportunity, so discarding it would collapse distinct pages into one.
    """
    parsed = urlparse(url.strip())
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower() or "https",
            (parsed.hostname or "").lower() + (f":{parsed.port}" if parsed.port else ""),
            path,
            "",
            parsed.query,
            "",
        )
    )


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


@dataclass(frozen=True)
class CrawlOutcome:
    """Result of one Crawl4AI fetch."""

    url: str
    success: bool
    status_code: int | None = None
    markdown: str = ""
    html: str = ""
    extracted: Any = None
    links: tuple[str, ...] = ()
    error: str | None = None
    attempts: int = 1

    @property
    def is_empty(self) -> bool:
        return not self.markdown.strip() and not self.html.strip()


@dataclass
class CrawlDecision:
    """Which engine should handle a URL, and why."""

    url: str
    engine: str
    reason: str


class RateLimiter:
    """Per-host minimum interval between requests.

    A single global delay is the wrong shape: crawling twenty hosts should not
    serialise, and hammering one host should not be allowed because others are
    idle.
    """

    def __init__(self, *, min_interval_seconds: float = 2.0):
        self.min_interval = min_interval_seconds
        self._last: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def acquire(self, url: str) -> None:
        host = host_of(url)
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            last = self._last.get(host)
            now = time.monotonic()
            if last is not None:
                wait = self.min_interval - (now - last)
                if wait > 0:
                    await asyncio.sleep(wait)
            self._last[host] = time.monotonic()


class Crawl4AIAdapter:
    """Fetches JavaScript-rendered pages and returns structured Markdown.

    Args:
        rate_limiter: Per-host throttle. One is created if not supplied.
        max_retries: Attempts per URL, including the first.
        respect_robots: Whether to defer to robots.txt. Leave on; turning it off
            is a decision about a site's terms, not a performance tweak.
        timeout_seconds: Per-page budget.
    """

    def __init__(
        self,
        *,
        rate_limiter: RateLimiter | None = None,
        max_retries: int = 2,
        respect_robots: bool = True,
        timeout_seconds: float = 45.0,
    ):
        self.rate_limiter = rate_limiter or RateLimiter()
        self.max_retries = max(1, max_retries)
        self.respect_robots = respect_robots
        self.timeout_seconds = timeout_seconds
        self._seen: set[str] = set()

    # -- availability ----------------------------------------------------

    @staticmethod
    def is_available() -> bool:
        try:
            import crawl4ai  # noqa: F401
        except ImportError:
            return False
        return True

    # -- routing ---------------------------------------------------------

    @staticmethod
    def should_use(
        url: str, *, html_sample: str | None = None, scrapy_text_length: int | None = None
    ) -> CrawlDecision:
        """Decide whether this URL needs rendering.

        Args:
            url: Target URL.
            html_sample: HTML already fetched cheaply, if any.
            scrapy_text_length: Visible text Scrapy extracted. A near-empty
                result from a 200 response is the clearest signal that a page is
                rendered client-side.

        Returns:
            A decision naming the engine and the reason, so routing is auditable
            rather than implicit.
        """
        host = host_of(url)
        if host in _JS_HOSTS:
            return CrawlDecision(url, "crawl4ai", f"{host} is known to require rendering")

        if scrapy_text_length is not None and scrapy_text_length < 200:
            return CrawlDecision(
                url,
                "crawl4ai",
                f"Scrapy extracted only {scrapy_text_length} characters, "
                f"which suggests the page renders client-side",
            )

        if html_sample:
            lowered = html_sample.lower()
            for marker in _JS_MARKERS:
                if marker in lowered:
                    return CrawlDecision(
                        url, "crawl4ai", f"page markup contains {marker!r}"
                    )

        return CrawlDecision(url, "scrapy", "static HTML is sufficient")

    # -- fetching --------------------------------------------------------

    async def fetch(
        self,
        url: str,
        *,
        extraction_schema: dict[str, Any] | None = None,
        force: bool = False,
    ) -> CrawlOutcome:
        """Fetch one URL with rate limiting, retries and deduplication.

        Args:
            url: Target URL.
            extraction_schema: Optional CSS extraction schema for structured
                output instead of plain Markdown.
            force: Re-fetch a URL already seen in this session.

        Raises:
            Crawl4AINotInstalledError: Dependency missing.
            CrawlPolicyError: URL already fetched and ``force`` is not set.
        """
        canonical = normalize_url(url)

        if canonical in self._seen and not force:
            raise CrawlPolicyError(
                f"{canonical} has already been fetched in this session; pass "
                f"force=True to re-fetch"
            )

        try:
            from crawl4ai import AsyncWebCrawler
        except ImportError as exc:
            raise Crawl4AINotInstalledError(
                "Crawl4AI is not installed. Install the pinned dependency "
                "('crawl4ai' in requirements.txt) and run 'crawl4ai-setup' to "
                "provision the headless browser."
            ) from exc

        self._seen.add(canonical)
        last_error: str | None = None

        for attempt in range(1, self.max_retries + 1):
            await self.rate_limiter.acquire(canonical)

            try:
                async with AsyncWebCrawler(verbose=False) as crawler:
                    result = await asyncio.wait_for(
                        crawler.arun(
                            url=canonical,
                            check_robots_txt=self.respect_robots,
                            extraction_strategy=self._strategy(extraction_schema),
                        ),
                        timeout=self.timeout_seconds,
                    )

                outcome = self._from_result(result, canonical, attempt)
                if outcome.success:
                    logger.info(
                        "Crawl4AI fetch succeeded",
                        url=canonical,
                        attempt=attempt,
                        markdown_chars=len(outcome.markdown),
                    )
                    return outcome

                last_error = outcome.error or "unsuccessful response"

            except asyncio.TimeoutError:
                last_error = f"timed out after {self.timeout_seconds}s"
            except Exception as exc:
                last_error = str(exc)

            logger.warning(
                "Crawl4AI fetch failed", url=canonical, attempt=attempt, error=last_error
            )
            if attempt < self.max_retries:
                # Linear backoff; these are public institution sites, so being
                # slow is preferable to being aggressive.
                await asyncio.sleep(attempt * 2)

        return CrawlOutcome(
            url=canonical, success=False, error=last_error, attempts=self.max_retries
        )

    @staticmethod
    def _strategy(schema: dict[str, Any] | None):
        """Build a structured extraction strategy, if one was requested."""
        if not schema:
            return None
        try:
            from crawl4ai.extraction_strategy import JsonCssExtractionStrategy
        except ImportError:
            logger.warning("Structured extraction unavailable; returning Markdown")
            return None
        return JsonCssExtractionStrategy(schema)

    @staticmethod
    def _from_result(result: Any, url: str, attempt: int) -> CrawlOutcome:
        """Project a Crawl4AI result into our own record.

        Probes each attribute rather than assuming the result shape, so an
        upstream change degrades the outcome instead of raising.
        """
        markdown = getattr(result, "markdown", "") or ""
        if not isinstance(markdown, str):
            # Newer versions expose a markdown object rather than a string.
            markdown = getattr(markdown, "raw_markdown", "") or str(markdown)

        links: tuple[str, ...] = ()
        raw_links = getattr(result, "links", None)
        if isinstance(raw_links, dict):
            collected: list[str] = []
            for group in raw_links.values():
                for item in group or []:
                    href = item.get("href") if isinstance(item, dict) else item
                    if href:
                        collected.append(str(href))
            links = tuple(dict.fromkeys(collected))

        return CrawlOutcome(
            url=url,
            success=bool(getattr(result, "success", False)),
            status_code=getattr(result, "status_code", None),
            markdown=markdown,
            html=getattr(result, "cleaned_html", "") or "",
            extracted=getattr(result, "extracted_content", None),
            links=links,
            error=getattr(result, "error_message", None),
            attempts=attempt,
        )

    @property
    def seen_urls(self) -> frozenset[str]:
        """URLs fetched in this session, canonicalised."""
        return frozenset(self._seen)


class CrawlRouter:
    """Routes each URL to exactly one engine and records the choice.

    The brief forbids running both crawlers over the same pages. Routing through
    here makes that structural: a URL already routed is not routed again, so a
    duplicate fetch cannot happen by accident.
    """

    def __init__(self, adapter: Crawl4AIAdapter | None = None):
        self.adapter = adapter or Crawl4AIAdapter()
        self._routed: dict[str, CrawlDecision] = {}

    def route(
        self,
        url: str,
        *,
        html_sample: str | None = None,
        scrapy_text_length: int | None = None,
    ) -> CrawlDecision:
        """Return the engine for a URL, deciding once and remembering."""
        canonical = normalize_url(url)
        if canonical in self._routed:
            return self._routed[canonical]

        decision = self.adapter.should_use(
            canonical,
            html_sample=html_sample,
            scrapy_text_length=scrapy_text_length,
        )
        decision.url = canonical
        self._routed[canonical] = decision
        return decision

    def route_all(self, urls: Iterable[str]) -> dict[str, list[str]]:
        """Partition URLs by engine, deduplicating as it goes.

        Deduplication happens against the bucket, not just the decision cache:
        two spellings of the same URL must yield one entry, or the page would be
        fetched twice.
        """
        buckets: dict[str, list[str]] = {"scrapy": [], "crawl4ai": []}
        placed: set[str] = set()

        for url in urls:
            decision = self.route(url)
            if decision.url in placed:
                continue
            placed.add(decision.url)
            buckets[decision.engine].append(decision.url)
        return buckets

    @property
    def decisions(self) -> dict[str, CrawlDecision]:
        return dict(self._routed)

    def already_routed(self, url: str) -> bool:
        return normalize_url(url) in self._routed
