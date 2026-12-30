"""Who is using the studio, and what they may do here.

People sign in to the platform, not to the studio. The platform opens a studio session for
them (gateway.py), with a role that follows from their permissions, and checks on every
request that the platform session behind it is still live.

Roles (each includes the ones below it):
  owner   - everything, including separate workspaces
  admin   - platforms, keys, accounts and destinations
  manager - approves what goes out
  editor  - writes, makes and edits content
  viewer  - reads
"""

import contextvars
import hashlib
import secrets
from dataclasses import dataclass
from urllib.parse import quote, urlparse

from fastapi import HTTPException, Request

from src.core.middleware import caller_address

from .db import one, q

#: Ascending rank. Comparisons are relative; the numbers carry no other meaning.
ROLE_RANK = {"viewer": 1, "editor": 2, "manager": 3, "admin": 4, "owner": 5}
ROLE_HELP = {
    "owner": "Everything, including separate workspaces",
    "admin": "Platforms, keys, accounts and destinations, and everything below",
    "manager": "Approves what goes out, and everything below",
    "editor": "Writes, makes and edits content",
    "viewer": "Reads",
}
SESSION_COOKIE = "content_studio"
SESSION_DAYS = 1  # the platform session behind it usually ends first
CURRENT_USER: contextvars.ContextVar = contextvars.ContextVar("current_user", default=None)


@dataclass(frozen=True, slots=True)
class RequestCtx:
    """Per-request facts the renderer needs but the admin_page signature does not carry.

    Set in require_role, which already runs on every guarded page, so the sidebar can read the
    current path and the collapse cookie without threading two more arguments through all
    twelve admin_page call sites.
    """

    path: str
    nav_collapsed: frozenset


REQUEST_CTX: contextvars.ContextVar = contextvars.ContextVar("request_ctx", default=None)

#: Session cookie holding the collapsed sidebar groups. Declared here rather than in nav.py
#: because registry imports auth, so auth must stay upstream of both at module level.
NAV_COLLAPSE_COOKIE = "content_studio_nav"


def _nav_collapsed(request: Request) -> frozenset:
    """Collapsed sidebar groups from the cookie, filtered to the known group names.

    The cookie is attacker-controlled, so its value is never rendered: it is intersected with
    the closed GROUP_ORDER vocabulary and anything unrecognised is dropped. registry is
    imported inside the function to keep auth upstream of it in the import graph.
    """
    try:
        from .registry import GROUP_ORDER
    except Exception:
        return frozenset()
    raw = request.cookies.get(NAV_COLLAPSE_COOKIE, "") or ""
    return frozenset(token for token in raw.split(".") if token in GROUP_ORDER)


def request_ctx():
    """The current RequestCtx, or None outside a guarded request."""
    return REQUEST_CTX.get()


def _h(x: str) -> str:
    return hashlib.sha256(x.encode()).hexdigest()


def client_ip(request: Request) -> str:
    return caller_address(request) or ""


# ---------------- sessions ----------------


def create_session(user_id: int, request: Request) -> str:
    token = secrets.token_urlsafe(32)
    q(
        f"""INSERT INTO sessions (token_hash, user_id, expires_at, ip_hash, user_agent)
          VALUES (%s,%s, now() + interval '{SESSION_DAYS} days', %s, %s)""",
        (
            _h(token),
            user_id,
            _h(client_ip(request)),
            (request.headers.get("user-agent") or "")[:200],
        ),
    )
    q("UPDATE users SET last_login_at=now() WHERE id=%s", (user_id,))
    return token


def session_user(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    # org_id rides along on the session lookup so orgs.require_org() needs no second query:
    # every new-module page would otherwise pay a round trip to learn its own tenant.
    return one(
        """SELECT u.id, u.email, u.name, u.role, u.org_id FROM sessions s JOIN users u ON u.id=s.user_id
                  WHERE s.token_hash=%s AND s.expires_at > now() AND u.active""",
        (_h(token),),
    )


def end_session(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        q("DELETE FROM sessions WHERE token_hash=%s", (_h(token),))


def is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def set_session_cookie(response, token: str, request: Request):
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        secure=is_https(request),
        samesite="lax",
        path="/",
    )


# ---------------- authorisation dependency ----------------


def _same_origin(request: Request) -> bool:
    """Browsers always send Origin (or Referer) on cross-site POSTs; reject those that don't match our host."""
    src = request.headers.get("origin") or request.headers.get("referer")
    if not src or src == "null":
        return src is None
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    return urlparse(src).netloc == host


def require_role(min_role: str):
    from fastapi.concurrency import run_in_threadpool

    async def dep(
        request: Request,
    ):  # async so the user is visible to the page renderer (contextvar)
        user = await run_in_threadpool(session_user, request)
        if not user:
            if request.method == "GET":
                nxt = quote(
                    request.url.path + (f"?{request.url.query}" if request.url.query else "")
                )
                raise HTTPException(303, headers={"Location": f"/ui/#/studio?next={nxt}"})
            raise HTTPException(401, "Sign in required")
        if request.method != "GET" and not _same_origin(request):
            raise HTTPException(403, "Cross-site request blocked")
        if ROLE_RANK[user["role"]] < ROLE_RANK[min_role]:
            raise HTTPException(403, f"Your role ({user['role']}) can't do this. Ask an admin.")
        CURRENT_USER.set(user)
        REQUEST_CTX.set(RequestCtx(request.url.path, _nav_collapsed(request)))
        request.state.user = user
        return user

    return dep


def current_user():
    return CURRENT_USER.get()


def audit(action: str, target: str = "", detail: str = "", user=None):
    u = user or CURRENT_USER.get()
    q(
        "INSERT INTO audit_log (user_id, action, target, detail) VALUES (%s,%s,%s,%s)",
        (u["id"] if u else None, action, str(target)[:200], str(detail)[:500]),
    )
