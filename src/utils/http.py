"""Async HTTP client with rate limiting and retry logic."""
import asyncio
from typing import Any, Optional
from contextlib import asynccontextmanager

import aiohttp
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from src.config.settings import get_settings
from src.utils.logging import get_logger

logger = get_logger(__name__)
settings = get_settings()


class RateLimiter:
    """Token bucket rate limiter."""

    def __init__(self, rate: float = 1.0, burst: int = 5):
        self.rate = rate
        self.burst = burst
        self.tokens = burst
        self.last_update = asyncio.get_event_loop().time()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Acquire a token, waiting if necessary."""
        async with self._lock:
            now = asyncio.get_event_loop().time()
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
    """Async HTTP client with built-in rate limiting and retries."""

    def __init__(
        self,
        rate_limit: float = 1.0,
        timeout: int = 30,
        max_retries: int = 3,
    ):
        self.rate_limiter = RateLimiter(rate=rate_limit, burst=5)
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.max_retries = max_retries
        self._session: Optional[aiohttp.ClientSession] = None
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
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._session:
            await self._session.close()

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type((aiohttp.ClientError, asyncio.TimeoutError)),
        reraise=True,
    )
    async def get(self, url: str, **kwargs) -> aiohttp.ClientResponse:
        """Make GET request with rate limiting and retries."""
        await self.rate_limiter.acquire()
        if not self._session:
            raise RuntimeError("Client not initialized. Use async context manager.")

        logger.debug("Fetching URL", url=url)
        response = await self._session.get(url, **kwargs)
        response.raise_for_status()
        return response

    async def get_text(self, url: str, **kwargs) -> str:
        """Get text content from URL."""
        response = await self.get(url, **kwargs)
        return await response.text()

    async def get_json(self, url: str, **kwargs) -> Any:
        """Get JSON content from URL."""
        response = await self.get(url, **kwargs)
        return await response.json()
