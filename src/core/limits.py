"""How often, and with how much, one address may call. In front of everything else.

Counted in memory by the single API process: it must answer without the database,
which is what a flood would exhaust first. The sign-in pages have stricter limits
of their own, kept in the database (src/core/accounts.py).
"""

from __future__ import annotations

import ipaddress
import time

from starlette.requests import Request
from starlette.responses import JSONResponse

from src.config.settings import Settings
from src.core.middleware import caller_address, is_public

#: Seconds, and the most calls in them.
ALL = (60, 600)
#: Pages that need no sign-in, apart from the interface's own files.
PUBLIC = (60, 60)
#: Calls without a valid sign-in: somebody trying keys, or looking for open doors.
REFUSED = (600, 100)
MOST_ADDRESSES = 20_000
#: The largest request from somebody who shows no sign of being signed in.
STRANGERS_BYTES = 64 * 1024


class _TooLargeError(Exception):
    pass


class Counter:
    """Counts per address in fixed windows."""

    def __init__(self, seconds: int, most: int):
        self.seconds, self.most = seconds, most
        self.seen: dict[str, tuple[float, int]] = {}

    def count(self, address: str, now: float) -> int:
        start, n = self.seen.get(address, (now, 0))
        if now - start >= self.seconds:
            start, n = now, 0
        if address not in self.seen and len(self.seen) >= MOST_ADDRESSES:
            self.forget(now)
        self.seen[address] = (start, n + 1)
        return n + 1

    def wait(self, address: str, now: float) -> int:
        """Seconds until this address may call again, or 0."""
        start, n = self.seen.get(address, (now, 0))
        left = start + self.seconds - now
        return int(left) + 1 if n >= self.most and left > 0 else 0

    def forget(self, now: float) -> None:
        self.seen = {a: v for a, v in self.seen.items() if now - v[0] < self.seconds}
        if len(self.seen) >= MOST_ADDRESSES:
            # A flood from very many addresses. Memory matters more than the counts.
            self.seen.clear()


class Limits:
    def __init__(self, app, settings: Settings):
        self.app, self.settings = app, settings
        self.all, self.public, self.refused = Counter(*ALL), Counter(*PUBLIC), Counter(*REFUSED)

    def _address(self, request: Request) -> str | None:
        """Only an internet address tells callers apart; see ``Accounts._counts``."""
        found = caller_address(request)
        try:
            ip = ipaddress.ip_address(found or "")
        except ValueError:
            return None
        if not ip.is_global:
            return None
        # One customer of a provider holds a whole /64 and can change within it.
        return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else str(ip)

    def _stranger(self, request: Request) -> bool:
        if self.settings.is_development and not self.settings.api_key:
            return False
        headers = request.headers
        return not (
            headers.get("authorization")
            or headers.get("x-api-key")
            or "content_studio" in request.cookies
        ) or (is_public(request.url.path) and request.url.path.startswith("/api/"))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        path, now = scope["path"], time.monotonic()
        address = self._address(request)
        if (
            path in ("/health", "/livez", "/readyz", "/ui", "/app")
            or path.startswith(("/ui/", "/app/"))
        ):
            address = None
        if address:
            counters = [self.all]
            if is_public(path):
                counters.append(self.public)
            wait = max(c.wait(address, now) for c in (*counters, self.refused))
            if wait:
                answer = JSONResponse(
                    {"detail": "Too many requests. Wait a while and try again."},
                    status_code=429,
                    headers={"Retry-After": str(wait)},
                )
                return await answer(scope, receive, send)
            for counter in counters:
                counter.count(address, now)

        started = False

        async def noted(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                # A wrong password is counted by the sign-in pages themselves.
                if address and message["status"] == 401 and not is_public(path):
                    self.refused.count(address, now)
            await send(message)

        if not self._stranger(request):
            return await self.app(scope, receive, noted)

        size = 0

        async def measured():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > STRANGERS_BYTES:
                raise _TooLargeError
            return message

        too_large = JSONResponse({"detail": "That is too large"}, status_code=413)
        given = request.headers.get("content-length", "")
        if given.isdigit() and int(given) > STRANGERS_BYTES:
            return await too_large(scope, receive, send)
        try:
            await self.app(scope, measured, noted)
        except Exception as exc:
            # The framework may wrap what the body raised.
            if size <= STRANGERS_BYTES or started:
                raise exc
            await too_large(scope, receive, send)
