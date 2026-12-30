"""Async HTTP client with rate limiting and retry logic."""

import asyncio
import time
from typing import Any
from urllib.parse import urljoin

import aiohttp
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_random_exponential

from src.config.settings import get_settings
from src.utils.logging import get_logger
from src.utils.public_net import PublicOnly, check_public

logger = get_logger(__name__)
settings = get_settings()

MAX_REDIRECTS = 5
MAX_BYTES = 5_000_000


def _is_retryable_http_error(exc: BaseException) -> bool:
    """Retry only transient network/timeout/429/5xx errors; never retry 4xx client errors."""
    if isinstance(exc, asyncio.TimeoutError):
        return True
    if isinstance(exc, aiohttp.ClientResponseError):
        return exc.status == 429 or exc.status >= 500
    return isinstance(exc, aiohttp.ClientError)


class RateLimiter:
    """Token bucket rate limiter."""

    def __init__(self, rate: float = 1.0, burst: int = 5):
        self.rate = rate
        self.burst = burst
        self.tokens = burst
        self.last_update = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Acquire a token, waiting if necessary."""
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self.last_update
            self.tokens = min(self.burst, self.tokens + elapsed * self.rate)
            self.last_update = now

            if self.tokens < 1:
                wait_time = (1 - self.tokens) / self.rate
                await asyncio.sleep(wait_time)
                self.tokens = 0
            else:
                self.tokens -= 1


class AsyncHTTPClient:
    """Async HTTP client with built-in rate limiting and retries.

    Many of the addresses come from search results and from links on other
    people's pages, so only public ones are opened, also after a redirect.
    """

    def __init__(
        self,
        rate_limit: float = 1.0,
        timeout: int = 30,
        max_retries: int = 3,
    ):
        self.rate_limiter = RateLimiter(rate=rate_limit, burst=5)
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.max_retries = max_retries
        self._session: aiohttp.ClientSession | None = None
        self._headers = {
            "User-Agent": settings.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
            "Accept-Encoding": "gzip, deflate, br",
            "DNT": "1",
            "Connection": "keep-alive",
        }

    async def __aenter__(self) -> "AsyncHTTPClient":
        self._session = aiohttp.ClientSession(
            timeout=self.timeout,
            headers=self._headers,
            connector=aiohttp.TCPConnector(resolver=PublicOnly()),
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._session:
            await self._session.close()

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_random_exponential(multiplier=1, min=1, max=10),
        retry=retry_if_exception(_is_retryable_http_error),
        reraise=True,
    )
    async def get(self, url: str, **kwargs) -> aiohttp.ClientResponse:
        """Make GET request with rate limiting and retries."""
        await self.rate_limiter.acquire()
        if not self._session:
            raise RuntimeError("Client not initialized. Use async context manager.")

        logger.debug("Fetching URL", url=url)
        for _ in range(MAX_REDIRECTS + 1):
            check_public(url)
            response = await self._session.get(url, **kwargs, allow_redirects=False)
            if response.status not in (301, 302, 303, 307, 308):
                response.raise_for_status()
                return response
            response.release()
            target = urljoin(url, response.headers.get("Location", ""))
            if urljoin(target, "/") != urljoin(url, "/"):
                # A key meant for one host is not carried to another.
                kwargs.pop("headers", None)
            url = target
            # The new address carries its own query.
            kwargs.pop("params", None)
        raise ValueError(f"{url} redirects too many times")

    async def get_text(self, url: str, **kwargs) -> str:
        """Get text content from URL."""
        response = await self.get(url, **kwargs)
        body = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            body += chunk
            if len(body) > MAX_BYTES:
                break
        response.release()
        return bytes(body[:MAX_BYTES]).decode(response.charset or "utf-8", "replace")

    async def get_json(self, url: str, **kwargs) -> Any:
        """Get JSON content from URL."""
        response = await self.get(url, **kwargs)
        return await response.json()
