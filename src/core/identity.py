"""Users, sessions and the principal behind each request."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from fastapi import HTTPException, Request
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import apply_changes, record
from src.core.models import AccessEvent, SecurityPolicy, User, UserRole, UserSession
from src.core.permissions import ALL_PERMISSIONS, ROLES, permissions_for
from src.core.security import (
    DUMMY_HASH,
    check_password,
    hash_password,
    new_token,
    token_hash,
    verify_password,
)
from src.database.types import utcnow

MAX_FAILED_LOGINS = 5
LOCKOUT = timedelta(minutes=15)
#: How often "last seen" is written. More often would mean a write per request.
SEEN_EVERY = timedelta(minutes=2)


class IdentityError(ValueError):
    """A request about users or roles that cannot be honoured."""


@dataclass(frozen=True)
class Principal:
    """Who is making a request, and what they may do."""

    name: str
    permissions: frozenset[str] = field(default_factory=frozenset)
    user_id: int | None = None
    #: False for the shared API key, where any name given is only a claim.
    verified: bool = False
    #: Signed in, but the company's rules ask for a second sign-in step first.
    must_add_second_step: bool = False
    session_id: int | None = None

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def require(self, permission: str) -> None:
        if not self.can(permission):
            raise HTTPException(status_code=403, detail=f"This needs the {permission} permission")

    def actor(self, claimed: str | None = None) -> str:
        """The name to record. A signed-in user cannot act under another name."""
        if self.verified:
            return self.name
        return f"{claimed} (via API key)" if claimed else self.name


#: The shared key predates user accounts. It stays usable for service calls and
#: for creating the first user, and can then be switched off with
#: ALLOW_SHARED_API_KEY=false.
SHARED_KEY = Principal(name="shared-api-key", permissions=ALL_PERMISSIONS)
LOCAL_DEV = Principal(name="local-development", permissions=ALL_PERMISSIONS)


def get_principal(request: Request) -> Principal:
    """The principal the middleware attached. Missing means the caller is unknown."""
    principal = getattr(request.state, "principal", None)
    if principal is None:
        raise HTTPException(status_code=401, detail="Not signed in")
    return principal


def recorded_actor(request: Request, claimed: str) -> str:
    """Actor for endpoints that also accept a name in the request.

    With no principal attached (a router mounted on its own) the claim is all
    there is. Otherwise a signed-in user's identity always wins, so the name in
    an approval cannot be typed in by somebody else.
    """
    principal = getattr(request.state, "principal", None)
    if principal is not None and principal.verified:
        return principal.name
    return claimed


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def policy(session: AsyncSession) -> SecurityPolicy:
    """The sign-in rules in force. The defaults apply until somebody changes them."""
    found = await session.scalar(select(SecurityPolicy).order_by(SecurityPolicy.id).limit(1))
    return found or SecurityPolicy(
        sign_up=True, domains=[], second_step="nobody", session_hours=12, idle_minutes=120
    )


def needs_second_step(user: User, rules: SecurityPolicy) -> bool:
    if rules.second_step == "approvers":
        return any(p.endswith(".approve") or p == "admin.write" for p in user.permissions)
    return rules.second_step == "everyone"


def _check_roles(roles: list[str]) -> list[str]:
    unknown = sorted(set(roles) - ROLES.keys())
    if unknown:
        raise IdentityError(f"Unknown role: {', '.join(unknown)}")
    return sorted(set(roles))


def tidy_words(words: list[str]) -> list[str]:
    """Labels and skills are compared, so they are kept in one form."""
    return sorted({w.strip().casefold()[:60] for w in words if w.strip()})


def new_hash(password: str, *about: str) -> str:
    try:
        check_password(password, *about)
        return hash_password(password)
    except ValueError as exc:
        raise IdentityError(str(exc)) from exc


class IdentityService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create_user(
        self,
        *,
        email: str,
        full_name: str,
        password: str | None,
        roles: list[str],
        by: Principal,
        password_hash: str | None = None,
    ) -> User:
        """``password_hash`` is for a password the person chose and we checked before."""
        email = normalize_email(email)
        roles = self.check_roles(roles, by)
        await self._check_bootstrap(by)
        if await self.session.scalar(select(User.id).where(User.email == email)):
            raise IdentityError(f"{email} already has an account")
        user = User(
            email=email,
            full_name=full_name.strip(),
            password_hash=password_hash or new_hash(password or "", email, full_name),
        )
        user.roles = [UserRole(role=role, granted_by=by.name) for role in roles]
        user.grants, user.memberships = [], []
        self.session.add(user)
        await self.session.flush()
        record(self.session, by, "user.created", "user", user.id, {"roles": {"to": roles}})
        return user

    def check_roles(self, roles: list[str], by: Principal) -> list[str]:
        roles = _check_roles(roles)
        self._check_grant(roles, by)
        return roles

    async def _check_bootstrap(self, by: Principal) -> None:
        """An unverified caller may only create the very first founder.

        After that the shared key could be used to mint a second identity and
        approve one's own requests.
        """
        if by.verified:
            return
        founder = await self.session.scalar(
            select(UserRole.id)
            .join(User)
            .where(UserRole.role == "founder", User.is_active.is_(True))
        )
        if founder:
            raise IdentityError("Sign in as a person with access to manage users")

    @staticmethod
    def _check_grant(roles: list[str], by: Principal) -> None:
        """Nobody can grant authority they do not hold.

        Without this an administrator, who cannot approve payments, could make
        an account that can.
        """
        excess = permissions_for(roles) - by.permissions
        if excess:
            raise IdentityError(
                f"You cannot grant permissions you do not hold: {', '.join(sorted(excess))}"
            )

    async def set_roles(self, user: User, roles: list[str], *, by: Principal) -> User:
        roles = _check_roles(roles)
        await self._check_bootstrap(by)
        before = user.role_names
        self._check_grant(sorted(set(roles) - set(before)), by)
        await self._keep_a_founder(user, still_founder="founder" in roles and user.is_active)
        for held in list(user.roles):
            if held.role not in roles:
                user.roles.remove(held)
        for role in roles:
            if role not in before:
                user.roles.append(UserRole(role=role, granted_by=by.name))
        await self.session.flush()
        record(
            self.session,
            by,
            "user.roles",
            "user",
            user.id,
            {"roles": {"from": before, "to": roles}},
        )
        return user

    async def set_active(self, user: User, active: bool, *, by: Principal) -> User:
        await self._check_bootstrap(by)
        if not active:
            await self._keep_a_founder(user, still_founder=False)
            await self.end_sessions(user.id)
        user.is_active = active
        await self.session.flush()
        record(self.session, by, "user.active", "user", user.id, {"is_active": {"to": active}})
        return user

    async def describe(self, user: User, values: dict, *, by: Principal) -> None:
        """Name, hours, skills and last day. No permissions."""
        for name in ("full_name", "weekly_hours", "skills"):
            if name in values and values[name] is None:
                raise IdentityError(f"{name} cannot be empty")
        if "skills" in values:
            values["skills"] = tidy_words(values["skills"])
        if values.get("access_ends_on"):
            await self._check_bootstrap(by)
            await self._keep_a_founder(user, still_founder=False)
        if changes := apply_changes(user, values):
            await self.session.flush()
            record(self.session, by, "user.changed", "user", user.id, changes)

    async def _keep_a_founder(self, user: User, *, still_founder: bool) -> None:
        """Refuse to remove the last founder, which would lock everyone out."""
        if still_founder or "founder" not in user.role_names:
            return
        others = await self.session.scalar(
            select(func.count())
            .select_from(UserRole)
            .join(User)
            .where(UserRole.role == "founder", User.is_active.is_(True), User.id != user.id)
        )
        if not others:
            raise IdentityError(
                "This is the only active founder account, so it must stay a founder, stay on and "
                "have no last day of access"
            )

    async def change_password(self, user: User, *, current: str, new: str, by: Principal) -> None:
        if not verify_password(current, user.password_hash):
            raise IdentityError("The current password is wrong")
        user.password_hash = new_hash(new, user.email, user.full_name)
        await self.end_sessions(user.id)
        record(self.session, by, "user.password", "user", user.id)

    # -- sessions --------------------------------------------------------

    async def check_sign_in(self, email: str, password: str) -> User | None:
        """The account these belong to, or ``None`` for any failure.

        The caller cannot learn whether the account exists, is locked or is
        disabled. The failed-login count must be committed by the caller even
        when this returns ``None``.
        """
        user = await self.session.scalar(
            select(User).where(User.email == normalize_email(email)).with_for_update()
        )
        matches = verify_password(password, user.password_hash if user else DUMMY_HASH)
        if user is None or not user.may_sign_in:
            return None
        if user.locked_until and user.locked_until > utcnow():
            return None
        if not matches:
            self.count_failure(user)
            return None
        return user

    def count_failure(self, user: User) -> None:
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED_LOGINS:
            user.locked_until = utcnow() + LOCKOUT
            user.failed_logins = 0
            record(self.session, Principal(name=user.email), "user.locked", "user", user.id)

    async def open_session(
        self, user: User, *, address: str | None = None, device: str | None = None
    ) -> str:
        """A bearer token, once every sign-in step is passed."""
        now = utcnow()
        user.failed_logins = 0
        user.locked_until = None
        user.last_login_at = now
        rules = await policy(self.session)
        token, hashed = new_token()
        self.session.add(
            UserSession(
                user_id=user.id,
                token_sha256=hashed,
                expires_at=now + timedelta(hours=rules.session_hours),
                last_seen_at=now,
                address=address,
                device=device,
            )
        )
        await self.session.flush()
        return token

    async def resolve(self, token: str) -> Principal | None:
        """The principal for a bearer token, or ``None`` if it is not live."""
        return await self._live(UserSession.token_sha256 == token_hash(token))

    async def resolve_session(self, session_id: int) -> Principal | None:
        """The same for a session known by its number, as the content studio keeps it."""
        return await self._live(UserSession.id == session_id)

    async def _live(self, which) -> Principal | None:
        """Commits when it notes that the session is still in use."""
        now = utcnow()
        held = await self.session.scalar(
            select(UserSession).where(
                which,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > now,
            )
        )
        if held is None:
            return None
        rules = await policy(self.session)
        seen = held.last_seen_at or held.created_at
        if now - seen > timedelta(minutes=rules.idle_minutes):
            return None
        user = await self.session.get(User, held.user_id)
        if not user.may_sign_in:
            return None
        principal = principal_for(user, rules, held.id)
        if now - seen > SEEN_EVERY:
            held.last_seen_at = now
            await self.session.commit()
        return principal

    async def sign_out(self, token: str) -> None:
        await self.session.execute(
            update(UserSession)
            .where(UserSession.token_sha256 == token_hash(token))
            .values(revoked_at=utcnow())
        )

    async def end_sessions(self, user_id: int) -> None:
        await self.session.execute(
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=utcnow())
        )


def principal_for(
    user: User, rules: SecurityPolicy | None = None, session_id: int | None = None
) -> Principal:
    return Principal(
        name=user.email,
        permissions=user.permissions,
        user_id=user.id,
        verified=True,
        must_add_second_step=bool(
            rules and not user.totp_confirmed_at and needs_second_step(user, rules)
        ),
        session_id=session_id,
    )


async def note(
    session: AsyncSession,
    kind: str,
    email: str,
    ok: bool,
    *,
    user_id: int | None = None,
    address: str | None = None,
    device: str | None = None,
) -> None:
    """Keep a line about the use of a public account page."""
    session.add(
        AccessEvent(
            kind=kind, email=normalize_email(email)[:320], ok=ok, user_id=user_id,
            address=address, device=device,
        )
    )  # fmt: skip
    await session.flush()
