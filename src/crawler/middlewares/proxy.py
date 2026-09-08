"""Proxy middleware."""
from typing import Optional

from scrapy.http import Request, Response

from src.config.settings import get_settings
from src.utils.logging import get_logger

logger = get_logger(__name__)
settings = get_settings()


class ProxyMiddleware:
    """Middleware for proxy support."""

    def __init__(self):
        self.proxy_url = settings.proxy_url
        self.proxy_auth = None

        if settings.proxy_username and settings.proxy_password:
            import base64
            auth = base64.b64encode(
                f"{settings.proxy_username}:{settings.proxy_password}".encode()
            ).decode()
            self.proxy_auth = f"Basic {auth}"

    def process_request(self, request: Request, spider) -> Optional[Request]:
        """Add proxy to request."""
        if self.proxy_url:
            request.meta["proxy"] = self.proxy_url
            if self.proxy_auth:
                request.headers["Proxy-Authorization"] = self.proxy_auth
            logger.debug("Proxy applied", url=request.url)
        return None
