"""HTTP session verification & security-header middleware for standalone Content Studio.

Replaces in-process SQLAlchemy calls into Core Platform's ``IdentityService`` with a
fail-closed HTTP check against ``GET /internal/v1/sessions/{session_id}/studio-role``.
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
from typing import Any

import httpx
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.requests import Request

log = logging.getLogger(__name__)

CONTENT_SECURITY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https:; media-src 'self' blob: https:; object-src 'none'; "
    "base-uri 'none'; form-action 'self' https:; frame-ancestors 'none'"
)

_BYPASS_SESSION_CHECK_PREFIXES = ("/livez", "/readyz", "/health", "/internal/")


def _token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class HttpCoreSessionVerifier:
    """Verifies that a Core Platform session is still live and returns its Studio role."""

    def __init__(
        self,
        *,
        core_api_url: str | None = None,
        service_token: str | None = None,
        timeout_s: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = (core_api_url or os.getenv("CORE_API_URL", "http://api:8000")).rstrip("/")
        self._token = (
            service_token if service_token is not None else os.getenv("AGENT_SERVICE_TOKEN", "")
        )
        self._timeout_s = timeout_s
        self._transport = transport

    async def resolve_role(self, platform_session_id: int) -> str | None:
        headers: dict[str, str] = {"X-Caller-Actor": "content-studio"}
        if self._token:
            headers["X-Service-Token"] = self._token
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_s, transport=self._transport
            ) as client:
                resp = await client.get(
                    f"{self._base_url}/internal/v1/sessions/{platform_session_id}/studio-role",
                    headers=headers,
                )
            if resp.status_code != 200:
                log.warning(
                    "Core session verify returned %s for session %s",
                    resp.status_code,
                    platform_session_id,
                )
                return None
            data: dict[str, Any] = resp.json()
            if not data.get("active"):
                return None
            role = data.get("role")
            return str(role) if role else None
        except Exception as exc:  # noqa: BLE001 - fail closed when Core API cannot verify session
            log.warning("Core session verify failed for session %s: %s", platform_session_id, exc)
            return None


def issue_studio_session(
    *,
    email: str,
    name: str,
    role: str,
    platform_user_id: int | None,
    platform_session_id: int | None,
    client_ip: str = "",
    user_agent: str = "",
) -> str:
    """Create/update the Studio user record and mint a Studio session cookie token."""
    from src.content_studio import auth as studio_auth
    from src.content_studio.db import one, q

    norm_email = email.strip().lower()
    found = one(
        "SELECT * FROM users WHERE platform_user_id IS NOT DISTINCT FROM %s AND email = %s",
        (platform_user_id, norm_email),
    )
    if found is None and platform_user_id is not None:
        found = one("SELECT * FROM users WHERE platform_user_id = %s", (platform_user_id,))
    if found is None:
        user = one(
            """INSERT INTO users (email, name, role, platform_user_id)
               VALUES (%s, %s, %s, %s) RETURNING *""",
            (norm_email, name, role, platform_user_id),
        )
    else:
        user = one(
            "UPDATE users SET email = %s, name = %s, role = %s, active = true WHERE id = %s RETURNING *",
            (norm_email, name, role, found["id"]),
        )

    q("DELETE FROM sessions WHERE expires_at < now()")
    token = secrets.token_urlsafe(32)
    hashed = _token_hash(token)
    q(
        """INSERT INTO sessions (token_hash, user_id, expires_at, ip_hash, user_agent, platform_session_id)
           VALUES (%s, %s, now() + make_interval(days => %s), %s, %s, %s)""",
        (
            hashed,
            user["id"],
            int(studio_auth.SESSION_DAYS),
            _token_hash(client_ip),
            user_agent[:200],
            platform_session_id,
        ),
    )
    q("UPDATE users SET last_login_at = now() WHERE id = %s", (user["id"],))
    studio_auth.audit("signed_in", norm_email, user=user)
    return token


class StandaloneStudioGuardMiddleware:
    """Applies Studio CSP/security headers and validates Core Platform session liveness over HTTP."""

    def __init__(self, app, *, verifier: HttpCoreSessionVerifier) -> None:
        self.app = app
        self._verifier = verifier

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        path = scope.get("path", "")
        if not path.startswith(_BYPASS_SESSION_CHECK_PREFIXES):
            request = Request(scope)
            token = request.cookies.get("content_studio")
            if token:
                await self._verify_cookie(_token_hash(token))

        async def guarded(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Content-Security-Policy"] = CONTENT_SECURITY
                headers.setdefault("Referrer-Policy", "same-origin")
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, guarded)

    async def _verify_cookie(self, token_hash: str) -> None:
        from src.content_studio.db import one, q

        try:
            held = await run_in_threadpool(
                one,
                """SELECT s.platform_session_id, u.id, u.role FROM sessions s
                   JOIN users u ON u.id = s.user_id WHERE s.token_hash = %s""",
                (token_hash,),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("Studio session lookup failed: %s", exc)
            return

        if held is None:
            return

        platform_sid = held["platform_session_id"]
        if platform_sid is None:
            app_env = os.getenv("APP_ENV", "production").strip().lower()
            if app_env == "development" and not os.getenv("API_KEY", "").strip():
                return
            role = None
        else:
            role = await self._verifier.resolve_role(int(platform_sid))

        if role is None:
            await run_in_threadpool(q, "DELETE FROM sessions WHERE token_hash = %s", (token_hash,))
        elif role != held["role"]:
            await run_in_threadpool(
                q, "UPDATE users SET role = %s WHERE id = %s", (role, held["id"])
            )
