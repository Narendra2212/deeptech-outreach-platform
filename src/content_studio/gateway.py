"""The door between the platform and the content studio.

The studio keeps its own pages and tables but has no sign-in: the platform opens a studio
session for a person (``open_for``), and ``Gateway`` checks on every request that the platform
session behind it is still live and that the role still follows from the person's permissions.
Signing out, being blocked or losing a permission therefore works here at once.
"""

from __future__ import annotations

import logging
import re

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.requests import Request

from src.config.settings import Settings
from src.core.identity import IdentityService, Principal

from . import auth
from .db import one, q

log = logging.getLogger(__name__)

#: What the studio answers. Everything else belongs to the platform.
PATHS = re.compile(
    r"/(admin|approvals|industry-news|media/grant|public/blog-feed\.json|legal|s|obs/v1|jobs"
    r"|creative/sweep|publishing/prepare|api/v1|logout)(/|$)"
)
#: Its pages carry their scripts and styles inline, as they came.
CONTENT_SECURITY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https:; media-src 'self' blob: https:; object-src 'none'; "
    "base-uri 'none'; form-action 'self' https:; frame-ancestors 'none'"
)


def role_for(principal: Principal) -> str | None:
    """The studio role that follows from a person's permissions, or none at all."""
    if principal.can("admin.write"):
        return "owner"
    if principal.can("marketing.approve"):
        return "admin" if principal.can("settings.write") else "manager"
    if principal.can("marketing.write"):
        return "editor"
    return "viewer" if principal.can("marketing.read") else None


def person(principal: Principal, name: str) -> dict:
    """The studio's record of a platform account, made on the first visit."""
    role, email = role_for(principal), principal.name.lower()
    found = one(
        "SELECT * FROM users WHERE platform_user_id IS NOT DISTINCT FROM %s AND email = %s",
        (principal.user_id, email),
    )
    if found is None and principal.user_id is not None:
        found = one("SELECT * FROM users WHERE platform_user_id = %s", (principal.user_id,))
    if found is None:
        return one(
            """INSERT INTO users (email, name, role, platform_user_id)
               VALUES (%s, %s, %s, %s) RETURNING *""",
            (email, name, role, principal.user_id),
        )
    return one(
        "UPDATE users SET email = %s, name = %s, role = %s, active = true WHERE id = %s RETURNING *",
        (email, name, role, found["id"]),
    )


def open_for(principal: Principal, name: str, request: Request) -> str:
    """A studio session for a signed-in person: the value of its cookie."""
    user = person(principal, name)
    q("DELETE FROM sessions WHERE expires_at < now()")
    token = auth.create_session(user["id"], request)
    q(
        "UPDATE sessions SET platform_session_id = %s WHERE token_hash = %s",
        (principal.session_id, auth._h(token)),
    )
    auth.audit("signed_in", principal.name, user=user)
    return token


class Gateway:
    """Hands the studio's addresses to the studio, outside the platform's own guard."""

    def __init__(self, app, studio, platform, settings: Settings):
        self.app, self.studio = app, studio
        self.platform, self.settings = platform, settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not PATHS.match(scope["path"]):
            return await self.app(scope, receive, send)
        request = Request(scope)
        if token := request.cookies.get(auth.SESSION_COOKIE):
            await self.check(auth._h(token))

        async def guarded(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Content-Security-Policy"] = CONTENT_SECURITY
                headers.setdefault("Referrer-Policy", "same-origin")
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.studio(scope, receive, guarded)

    async def check(self, token_hash: str) -> None:
        """End the studio session if the platform session behind it is over."""
        held = await run_in_threadpool(
            one,
            """SELECT s.platform_session_id, u.id, u.role FROM sessions s
                 JOIN users u ON u.id = s.user_id WHERE s.token_hash = %s""",
            (token_hash,),
        )
        if held is None:
            return
        if held["platform_session_id"] is None:
            # A developer's machine without accounts. Nowhere else.
            if self.settings.is_development and not self.settings.api_key:
                return
            role = None
        else:
            async with self.platform.state.session_maker() as session:
                principal = await IdentityService(session).resolve_session(
                    held["platform_session_id"]
                )
            closed = principal is None or principal.must_add_second_step
            role = None if closed else role_for(principal)
        if role is None:
            await run_in_threadpool(q, "DELETE FROM sessions WHERE token_hash = %s", (token_hash,))
        elif role != held["role"]:
            await run_in_threadpool(
                q, "UPDATE users SET role = %s WHERE id = %s", (role, held["id"])
            )
