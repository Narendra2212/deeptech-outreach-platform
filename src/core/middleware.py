"""Authentication and authorisation for every request, in one place."""

from __future__ import annotations

import hmac
import ipaddress

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from src.config.settings import Settings
from src.core.identity import LOCAL_DEV, SHARED_KEY, IdentityService, Principal
from src.core.permissions import SIGNED_IN, required_permission

#: Getting in, for people who are not signed in yet. Each counts its attempts.
PUBLIC_PAGES = (
    "login", "login/code", "options", "sign-up", "confirm", "forgot", "reset", "invitation", "join",
)  # fmt: skip
#: Reachable without signing in. The interface must load before anyone can sign
#: in to it; it contains markup and code but no data.
PUBLIC_PATHS = frozenset(
    {
        "/health",
        "/livez",
        "/readyz",
        "/metrics",
        "/",
        "/ui",
        "/ui/",
        "/app",
        "/app/",
        "/api/public/unsubscribe",
    }
    | {f"/api/auth/{page}" for page in PUBLIC_PAGES}
)


def is_public(path: str) -> bool:
    # A data-room link carries its own secret, checked by its route.
    return path in PUBLIC_PATHS or path.startswith(("/ui/", "/app/", "/api/public/data-room/"))


async def authenticate(request: Request, settings: Settings) -> Principal | None:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and token:
        # A bad token is refused outright rather than falling through to a
        # weaker method, which would hide an expired session.
        async with request.app.state.session_maker() as session:
            return await IdentityService(session).resolve(token)

    if settings.api_key:
        supplied = request.headers.get("X-API-Key", "")
        matches = hmac.compare_digest(supplied.encode(), settings.api_key.encode())
        return SHARED_KEY if matches and settings.allow_shared_api_key else None

    # No key configured: open on a developer's machine, closed anywhere else.
    return LOCAL_DEV if settings.is_development else None


def caller_address(request: Request) -> str | None:
    """Where a request came from, for counting attempts.

    The forwarded address is believed only from our own proxy, which sits on a
    private network and writes the last entry itself.
    """
    direct = request.client.host if request.client else None
    try:
        near = direct is not None and ipaddress.ip_address(direct).is_private
        if near and (given := request.headers.get("X-Forwarded-For")):
            return str(ipaddress.ip_address(given.rpartition(",")[2].strip()))
    except ValueError:
        pass
    return direct


def install(app: FastAPI, settings: Settings, session_maker) -> None:
    """Attach the guard. ``settings`` is read per request, not copied."""
    app.state.session_maker = session_maker

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path.startswith("/internal/v1/"):
            # Internal service-to-service tool gateway enforces its own fail-closed
            # X-Service-Token + forwarded caller permission checks in router dependencies.
            import os

            expected = os.getenv("AGENT_SERVICE_TOKEN", "").strip()
            provided = (request.headers.get("X-Service-Token") or "").strip()
            if not expected or not hmac.compare_digest(provided, expected):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Valid X-Service-Token required"},
                )
        elif not is_public(path) and request.method != "OPTIONS":
            principal = await authenticate(request, settings)
            if principal is None:
                return JSONResponse(status_code=401, content={"detail": "Not signed in"})
            if path.startswith("/api"):
                needed = required_permission(request.method, path)
                if needed is None:
                    return JSONResponse(
                        status_code=403, content={"detail": "No access rule covers this path"}
                    )
                if needed != SIGNED_IN and not principal.can(needed):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": f"This needs the {needed} permission"},
                    )
                if principal.must_add_second_step and not path.startswith("/api/auth/"):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Add the second sign-in step to your account first"},
                    )
            request.state.principal = principal

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if path.startswith("/api"):
            response.headers.setdefault("Cache-Control", "no-store")
        if path.startswith("/ui"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            )
        return response
