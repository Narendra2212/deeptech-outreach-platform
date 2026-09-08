"""robots.txt compliance middleware."""
from urllib.parse import urlparse

from scrapy.http import Request, Response
from scrapy.exceptions import IgnoreRequest

from src.utils.logging import get_logger
from src.utils.http import AsyncHTTPClient

logger = get_logger(__name__)


class RobotsTxtMiddleware:
    """Middleware for robots.txt compliance."""

    def __init__(self):
        self.robots_cache: dict = {}

    async def _fetch_robots(self, url: str) -> str:
        """Fetch robots.txt content."""
        parsed = urlparse(url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"

        try:
            async with AsyncHTTPClient() as client:
                return await client.get_text(robots_url)
        except Exception:
            return ""

    def _can_fetch(self, url: str, robots_content: str) -> bool:
        """Check if URL can be fetched per robots.txt."""
        if not robots_content:
            return True

        # Simple check - look for Disallow patterns
        path = urlparse(url).path
        lines = robots_content.split("\n")
        user_agent_relevant = False

        for line in lines:
            line = line.strip().lower()
            if line.startswith("user-agent:"):
                ua = line.split(":", 1)[1].strip()
                user_agent_relevant = ua == "*" or "bot" in ua
            elif user_agent_relevant and line.startswith("disallow:"):
                disallowed = line.split(":", 1)[1].strip()
                if path.startswith(disallowed):
                    return False

        return True

    def process_request(self, request: Request, spider) -> None:
        """Check robots.txt before request."""
        domain = urlparse(request.url).netloc

        if domain not in self.robots_cache:
            import asyncio
            self.robots_cache[domain] = asyncio.run(
                self._fetch_robots(request.url)
            )

        if not self._can_fetch(request.url, self.robots_cache[domain]):
            logger.warning("Blocked by robots.txt", url=request.url)
            raise IgnoreRequest(f"Blocked by robots.txt: {request.url}")

        return None
