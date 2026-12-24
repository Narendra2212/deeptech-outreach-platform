"""Getting an account, keeping it safe, and getting back in."""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.secrets import can_seal, seal, unseal
from src.config.settings import Settings
from src.core.access import Access
from src.core.account_mail import Letter, address_of, can_mail, write
from src.core.audit import apply_changes, record
from src.core.identity import (
    IdentityError,
    IdentityService,
    Principal,
    needs_second_step,
    new_hash,
    normalize_email,
    note,
    policy,
    principal_for,
)
from src.core.models import (
    AccessEvent,
    AccountLink,
    RecoveryCode,
    SecurityPolicy,
    SignUp,
    User,
    UserSession,
)
from src.core.security import (
    new_recovery_codes,
    new_token,
    new_totp_secret,
    recovery_hash,
    token_hash,
    totp_step,
    verify_password,
)
from src.core.work import notify, notify_permission
from src.database.types import utcnow

LASTS = {
    "invite": timedelta(days=7),
    "verify": timedelta(days=2),
    "reset": timedelta(hours=1),
    "second_step": timedelta(minutes=5),
}
CODE_TRIES = 5
MOST_WAITING = 200
#: How many times a public page may be used: minutes, limit, count only failures.
_BY_ADDRESS = {
    "sign_in": (15, 30, True),
    "sign_up": (60, 10, False),
    "reset": (60, 10, False),
    "link": (60, 30, True),
}
_BY_EMAIL = {"sign_up": (60, 3), "reset": (60, 3)}
#: However many different addresses ask, the company mailbox writes no more than this.
MOST_LETTERS_A_DAY = 100
KEEP_EVENTS = timedelta(days=180)


class TooManyError(RuntimeError):
    """The page is used too often."""

    def __init__(self) -> None:
        super().__init__("Too many attempts. Wait a while and try again.")


class Accounts:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        address: str | None = None,
        device: str | None = None,
    ):
        self.session = session
        self.settings = settings
        self.address = address
        self.device = (device or "")[:300] or None
        self.identity = IdentityService(session)
        #: To send once the change is saved.
        self.letters: list[Letter] = []

    # -- limits and notes --------------------------------------------------------

    async def _seen(self, minutes: int, *where: Any) -> int:
        since = utcnow() - timedelta(minutes=minutes)
        query = select(func.count()).select_from(AccessEvent)
        return await self.session.scalar(query.where(AccessEvent.at > since, *where))

    @property
    def _counts(self) -> bool:
        """Whether the address tells callers apart.

        Behind an address translation everybody seems to come from one private
        address, and one person's mistakes would shut everybody out.
        """
        try:
            return bool(self.address) and ipaddress.ip_address(self.address).is_global
        except ValueError:
            return False

    async def throttle(self, kind: str, email: str | None = None) -> None:
        minutes, most, failures = _BY_ADDRESS[kind]
        if self._counts:
            only = (AccessEvent.ok.is_(False),) if failures else ()
            if (
                await self._seen(
                    minutes, AccessEvent.kind == kind, AccessEvent.address == self.address, *only
                )
                >= most
            ):
                raise TooManyError
        if kind in _BY_EMAIL:
            minutes, most = _BY_EMAIL[kind]
            same = AccessEvent.email == normalize_email(email or "")
            if await self._seen(minutes, AccessEvent.kind == kind, same) >= most:
                raise TooManyError
            if (
                await self._seen(24 * 60, AccessEvent.kind.in_(_BY_EMAIL), AccessEvent.ok)
                >= MOST_LETTERS_A_DAY
            ):
                raise TooManyError

    async def _note(self, kind: str, email: str, ok: bool, user_id: int | None = None) -> None:
        await note(
            self.session, kind, email, ok,
            user_id=user_id, address=self.address, device=self.device,
        )  # fmt: skip

    # -- one-time links ------------------------------------------------------------

    async def _link(
        self, kind: str, email: str, by: str, user_id: int | None = None, details: Any = None
    ) -> str:
        """A fresh secret. Earlier ones of the same kind stop working."""
        email = normalize_email(email)
        if kind != "second_step":
            await self._close_links(kind, email)
        token, hashed = new_token()
        self.session.add(
            AccountLink(
                kind=kind, email=email, user_id=user_id, token_sha256=hashed, details=details,
                created_by=by, expires_at=utcnow() + LASTS[kind],
            )
        )  # fmt: skip
        await self.session.flush()
        return token

    async def _close_links(self, kind: str, email: str) -> None:
        await self.session.execute(
            update(AccountLink)
            .where(
                AccountLink.kind == kind, AccountLink.email == email, AccountLink.closed_at.is_(None)
            )
            .values(closed_at=utcnow())
        )  # fmt: skip

    async def _open_link(self, kind: str, token: str) -> AccountLink:
        found = await self.session.scalar(
            select(AccountLink)
            .where(
                AccountLink.kind == kind,
                AccountLink.token_sha256 == token_hash(token),
                AccountLink.closed_at.is_(None),
                AccountLink.expires_at > utcnow(),
            )
            .with_for_update()
        )
        if found is None:
            raise IdentityError("This link was used already or is too old. Ask for a new one.")
        return found

    # -- signing in ------------------------------------------------------------------

    async def sign_in(self, email: str, password: str) -> dict[str, Any] | None:
        """``None`` is any failure. Commit either way: attempts have to be counted."""
        await self.throttle("sign_in")
        user = await self.identity.check_sign_in(email, password)
        if user is None:
            await self._note("sign_in", email, False)
            return None
        if user.totp_confirmed_at:
            return {"ticket": await self._link("second_step", user.email, user.email, user.id)}
        return await self._enter(user)

    async def second_step(self, ticket: str, code: str) -> dict[str, Any] | None:
        await self.throttle("sign_in")
        link = await self._open_link("second_step", ticket)
        user = await self.session.get(User, link.user_id, with_for_update=True)
        locked = user.locked_until and user.locked_until > utcnow()
        if not user.may_sign_in or locked:
            return None
        link.attempts += 1
        if not await self._code_fits(user, code):
            if link.attempts >= CODE_TRIES:
                link.closed_at = utcnow()
            self.identity.count_failure(user)
            await self._note("sign_in", user.email, False, user.id)
            return None
        link.closed_at = utcnow()
        return await self._enter(user)

    @staticmethod
    def _secret(user: User) -> str:
        try:
            return unseal(user.totp_secret)
        except Exception as exc:  # noqa: BLE001 - the key changed or is missing
            raise IdentityError(
                "The server cannot read the second step. Use a recovery code instead."
            ) from exc

    async def _code_fits(self, user: User, code: str) -> bool:
        code = code.strip().replace(" ", "")
        if len(code) == 6 and code.isdigit():
            step = totp_step(self._secret(user), code, user.totp_last_step)
            if step is None:
                return False
            user.totp_last_step = step
            return True
        spare = await self.session.scalar(
            select(RecoveryCode).where(
                RecoveryCode.user_id == user.id,
                RecoveryCode.code_sha256 == recovery_hash(code),
                RecoveryCode.used_at.is_(None),
            )
        )
        if spare is None:
            return False
        spare.used_at = utcnow()
        left = await self.session.scalar(
            select(func.count()).select_from(RecoveryCode).where(
                RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None),
                RecoveryCode.id != spare.id,
            )
        )  # fmt: skip
        await self._warn(user, "A recovery code was used to sign in",
                         f"{left} left. Make new ones if that was not you or few remain.")  # fmt: skip
        return True

    async def _enter(self, user: User) -> dict[str, Any]:
        good = (AccessEvent.user_id == user.id, AccessEvent.kind == "sign_in", AccessEvent.ok)
        been_here = await self.session.scalar(select(AccessEvent.id).where(*good).limit(1))
        known = await self.session.scalar(
            select(AccessEvent.id).where(*good, AccessEvent.device == self.device).limit(1)
        )
        if been_here and not known:
            await self._warn(user, "Signed in from a new device or browser",
                             "If that was not you, end the session under My account and change "
                             "your password.")  # fmt: skip
        await self._note("sign_in", user.email, True, user.id)
        token = await self.identity.open_session(user, address=self.address, device=self.device)
        return {"token": token, "user": user}

    async def _warn(self, user: User, what: str, more: str) -> None:
        """Tell the owner of the account, inside the application and by mail."""
        await notify(
            self.session, user.id, kind="security", message=f"{what}. {more}", link="#/account",
            dedupe_key=f"security:{what[:80]}:{utcnow():%Y%m%d%H%M%S%f}",
        )  # fmt: skip
        self._letter(user.email, what, f"{what}.", more)

    def _letter(self, to: str, subject: str, *lines: str) -> None:
        if can_mail(self.settings):
            self.letters.append(write(self.settings, to, subject, *lines))

    # -- asking for an account ---------------------------------------------------------

    async def options(self) -> dict[str, Any]:
        rules = await policy(self.session)
        mail = can_mail(self.settings)
        return {
            "sign_up": rules.sign_up and mail,
            "reset_by_mail": mail,
            "domains": rules.domains,
            "first_run": not await self.session.scalar(select(User.id).limit(1)),
        }

    async def ask(self, email: str, full_name: str, password: str, note_: str | None) -> None:
        """Ask for an account. The answer never tells whether one exists already."""
        email = normalize_email(email)
        rules = await policy(self.session)
        if not rules.sign_up or not can_mail(self.settings):
            raise IdentityError("Accounts are given by invitation. Ask your administrator.")
        await self.throttle("sign_up", email)
        if rules.domains and email.rpartition("@")[2] not in rules.domains:
            raise IdentityError("Use your company email address")
        hashed = new_hash(password, email, full_name)
        await self._note("sign_up", email, True)
        if await self.session.scalar(select(User.id).where(User.email == email)):
            self._letter(
                email, "You already have an account",
                "Somebody asked for an account with this address, but there is one already.",
                f"Sign in, or set a new password, at {address_of(self.settings, '')}",
            )  # fmt: skip
            return
        item = await self.session.scalar(select(SignUp).where(SignUp.email == email))
        if item is None:
            waiting = await self.session.scalar(
                select(func.count()).select_from(SignUp).where(SignUp.state == "waiting")
            )
            if waiting >= MOST_WAITING:
                raise TooManyError
            item = SignUp(email=email, state="unconfirmed")
            self.session.add(item)
        elif item.state != "unconfirmed":
            return
        item.full_name, item.password_hash, item.note = full_name.strip(), hashed, note_
        await self.session.flush()
        token = await self._link("verify", email, email)
        self._letter(
            email, "Confirm your email address",
            "You asked for an account. Confirm that this address is yours:",
            address_of(self.settings, f"confirm/{token}"),
            "The link works for two days. An administrator then decides about the account.",
        )  # fmt: skip

    async def confirm(self, token: str, password: str) -> None:
        """The address is theirs. The password shows it is the same person who asked.

        Without it, somebody could ask in another's name and have them confirm it.
        """
        await self.throttle("link")
        link = await self._open_link("verify", token)
        item = await self.session.scalar(select(SignUp).where(SignUp.email == link.email))
        if item is None or not verify_password(password, item.password_hash):
            link.attempts += 1
            if link.attempts >= CODE_TRIES:
                link.closed_at = utcnow()
            await self._note("link", link.email, False)
            raise IdentityError("That is not the password chosen when asking for the account")
        link.closed_at = utcnow()
        item.state = "waiting"
        record(self.session, Principal(item.email), "account.asked", "sign_up", item.id)
        await notify_permission(
            self.session, "admin.write", kind="account",
            message=f"{item.full_name} ({item.email}) asks for an account",
            link="#/admin/joining", dedupe_key=f"sign-up:{item.id}",
        )  # fmt: skip

    async def answer(
        self, sign_up_id: int, *, by: Principal, accept: bool, roles: list[str], teams: list[int]
    ) -> User | None:
        """Give the account, with what it may do, or say no."""
        item = await self.session.get(SignUp, sign_up_id, with_for_update=True)
        if item is None:
            raise LookupError(f"No request {sign_up_id}")
        if item.state != "waiting":
            raise IdentityError("This request is not waiting for an answer")
        item.decided_by = by.name
        if not accept:
            item.state = "refused"
            record(self.session, by, "account.refused", "sign_up", item.id)
            return None
        user = await self.identity.create_user(
            email=item.email, full_name=item.full_name, password=None,
            password_hash=item.password_hash, roles=roles, by=by,
        )  # fmt: skip
        user.email_verified_at = utcnow()
        item.state = "accepted"
        await self._join_teams(user, teams, by)
        self._letter(user.email, "Your account is ready",
                     f"You can now sign in at {address_of(self.settings, '')}")  # fmt: skip
        return user

    async def _join_teams(self, user: User, teams: Iterable[int], by: Principal) -> None:
        for team_id in dict.fromkeys(teams):
            await Access(self.session, by).add_member(team_id, user)

    # -- invitations ----------------------------------------------------------------------

    async def invite(
        self,
        *,
        email: str,
        full_name: str,
        roles: list[str],
        teams: list[int],
        access_ends_on: date | None,
        by: Principal,
    ) -> str:
        """Returns the secret of the link. The caller mails it, or shows it once."""
        if not by.verified:
            raise IdentityError("Sign in as a person with access to manage users")
        email = normalize_email(email)
        if await self.session.scalar(select(User.id).where(User.email == email)):
            raise IdentityError(f"{email} already has an account")
        self.identity.check_roles(roles, by)
        for team_id in teams:
            await Access(self.session, by).check_team_grants(team_id)
        if access_ends_on and access_ends_on < utcnow().date():
            raise IdentityError("The last day of access is in the past")
        details = {
            "full_name": full_name.strip(), "roles": sorted(set(roles)), "teams": teams,
            "access_ends_on": access_ends_on.isoformat() if access_ends_on else None,
            "mailed": can_mail(self.settings),
        }  # fmt: skip
        token = await self._link("invite", email, by.name, by.user_id, details)
        record(self.session, by, "account.invited", "account", email,
               {"roles": {"to": details["roles"]}, "teams": {"to": teams}})  # fmt: skip
        self._letter(
            email, "Your invitation",
            f"Hello {full_name.strip()},",
            f"{by.name} invites you to the company platform. Choose a password to begin:",
            address_of(self.settings, f"join/{token}"),
            "The link works once, for seven days.",
        )  # fmt: skip
        return token

    async def invitation(self, token: str) -> dict[str, Any]:
        link = await self._open_link("invite", token)
        return {"email": link.email, "full_name": link.details["full_name"]}

    async def join(self, token: str, password: str, full_name: str | None) -> User:
        await self.throttle("link")
        link = await self._open_link("invite", token)
        inviter = await self.session.get(User, link.user_id)
        # What it gives is judged again: the person who asked may have left meanwhile.
        if inviter is None or not inviter.may_sign_in or "admin.write" not in inviter.permissions:
            raise IdentityError("This invitation is no longer valid. Ask for a new one.")
        by, details = principal_for(inviter), link.details
        user = await self.identity.create_user(
            email=link.email, full_name=full_name or details["full_name"], password=password,
            roles=details["roles"], by=by,
        )  # fmt: skip
        if details["mailed"]:
            user.email_verified_at = utcnow()
        if details["access_ends_on"]:
            user.access_ends_on = date.fromisoformat(details["access_ends_on"])
        await self._join_teams(user, details["teams"], by)
        link.closed_at = utcnow()
        await notify(
            self.session, inviter.id, kind="account", message=f"{user.full_name} has joined",
            link="#/admin", dedupe_key=f"joined:{user.id}",
        )  # fmt: skip
        return user

    async def invitations(self) -> list[AccountLink]:
        rows = await self.session.scalars(
            select(AccountLink)
            .where(AccountLink.kind == "invite", AccountLink.closed_at.is_(None))
            .order_by(AccountLink.id.desc())
        )
        return list(rows)

    async def take_back(self, invitation_id: int, by: Principal) -> None:
        link = await self.session.get(AccountLink, invitation_id)
        if link is None or link.kind != "invite" or link.closed_at:
            raise LookupError(f"No open invitation {invitation_id}")
        link.closed_at = utcnow()
        record(self.session, by, "account.invitation_taken_back", "account", link.email)

    # -- a forgotten password -----------------------------------------------------------------

    async def forgot(self, email: str) -> None:
        """Never tells whether the account exists."""
        email = normalize_email(email)
        await self.throttle("reset", email)
        user = await self.session.scalar(select(User).where(User.email == email))
        await self._note("reset", email, True)
        if user is None or not user.may_sign_in:
            return
        if not can_mail(self.settings):
            await notify_permission(
                self.session, "admin.write", kind="account",
                message=f"{user.full_name} cannot sign in and asks for a new password. Make sure "
                        "it is really them, then give them a link from Admin.",
                link="#/admin", dedupe_key=f"reset:{user.id}:{utcnow():%Y%m%d}",
            )  # fmt: skip
            return
        token = await self._link("reset", email, email, user.id, {"mailed": True})
        self._letter(
            email, "Set a new password", "Somebody asked for a new password for your account:",
            address_of(self.settings, f"reset/{token}"),
            "The link works once, for one hour. Your old password works until then.",
        )  # fmt: skip

    async def reset_link(self, user: User, by: Principal) -> str:
        """For an administrator to hand over when mail is not connected."""
        self._over(user, by)
        token = await self._link("reset", user.email, by.name, user.id, {"mailed": False})
        record(self.session, by, "user.reset_link", "user", user.id)
        return token

    def _over(self, user: User, by: Principal) -> None:
        """Who can open an account can use it, so they must hold all it holds."""
        if not by.verified:
            raise IdentityError("Sign in as a person with access to manage users")
        if user.id == by.user_id:
            raise IdentityError("Use My account for your own account")
        if user.permissions - by.permissions:
            raise IdentityError("This person may do things you may not. Ask a founder.")

    async def reset(self, token: str, password: str) -> None:
        await self.throttle("link")
        link = await self._open_link("reset", token)
        user = await self.session.get(User, link.user_id, with_for_update=True)
        if not user.may_sign_in:
            raise IdentityError("This account is closed")
        user.password_hash = new_hash(password, user.email, user.full_name)
        user.failed_logins, user.locked_until = 0, None
        if (link.details or {}).get("mailed"):
            user.email_verified_at = user.email_verified_at or utcnow()
        await self._close_links("reset", user.email)
        await self.identity.end_sessions(user.id)
        record(self.session, Principal(user.email), "user.password_reset", "user", user.id)
        await self._warn(user, "Your password was changed", "You were signed out everywhere.")

    # -- the second sign-in step ----------------------------------------------------------------

    def _proves(self, user: User, password: str) -> None:
        if not verify_password(password, user.password_hash):
            raise IdentityError("The password is wrong")

    async def begin_second_step(self, user: User, password: str) -> tuple[str, str]:
        """The secret, and the address an authenticator app reads from the picture."""
        from urllib.parse import quote

        self._proves(user, password)
        if user.totp_confirmed_at:
            raise IdentityError("The second step is already on")
        if not can_seal():
            raise IdentityError("The server has no encryption key yet. Set SECRET_ENCRYPTION_KEY.")
        secret = new_totp_secret()
        user.totp_secret, user.totp_last_step = seal(secret), None
        label = quote(f"{self.settings.company_name}:{user.email}")
        issuer = quote(self.settings.company_name)
        return secret, f"otpauth://totp/{label}?secret={secret}&issuer={issuer}"

    async def finish_second_step(self, user: User, code: str, by: Principal) -> list[str]:
        if user.totp_confirmed_at or not user.totp_secret:
            raise IdentityError("Start again")
        if not (len(code.strip()) == 6 and await self._code_fits(user, code)):
            raise IdentityError("That code does not fit. Check the time on your phone.")
        user.totp_confirmed_at = utcnow()
        await self.end_others(user.id, by.session_id)
        record(self.session, by, "user.second_step", "user", user.id, {"on": {"to": True}})
        return await self._fresh_codes(user)

    async def _fresh_codes(self, user: User) -> list[str]:
        await self.session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
        codes = new_recovery_codes()
        self.session.add_all(
            RecoveryCode(user_id=user.id, code_sha256=recovery_hash(c)) for c in codes
        )
        return codes

    async def _both(self, user: User, password: str, code: str) -> None:
        self._proves(user, password)
        if not user.totp_confirmed_at:
            raise IdentityError("The second step is not on")
        if not await self._code_fits(user, code):
            raise IdentityError("That code does not fit")

    async def new_codes(self, user: User, password: str, code: str, by: Principal) -> list[str]:
        await self._both(user, password, code)
        record(self.session, by, "user.recovery_codes", "user", user.id)
        return await self._fresh_codes(user)

    async def drop_second_step(self, user: User, password: str, code: str, by: Principal) -> None:
        if needs_second_step(user, await policy(self.session)):
            raise IdentityError("The company's rules ask for a second step from you")
        await self._both(user, password, code)
        await self._no_second_step(user, by)

    async def clear_second_step(self, user: User, by: Principal) -> None:
        """For somebody who lost their phone and codes. They are told, and signed out."""
        self._over(user, by)
        await self._no_second_step(user, by)
        await self.identity.end_sessions(user.id)

    async def _no_second_step(self, user: User, by: Principal) -> None:
        user.totp_secret = user.totp_confirmed_at = user.totp_last_step = None
        await self.session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
        record(self.session, by, "user.second_step", "user", user.id, {"on": {"to": False}})
        await self._warn(user, "The second sign-in step was switched off", f"By {by.name}.")

    # -- sessions --------------------------------------------------------------------------------

    async def sessions(self, user_id: int) -> list[UserSession]:
        rules = await policy(self.session)
        now = utcnow()
        rows = await self.session.scalars(
            select(UserSession)
            .where(
                UserSession.user_id == user_id, UserSession.revoked_at.is_(None),
                UserSession.expires_at > now,
                func.coalesce(UserSession.last_seen_at, UserSession.created_at)
                > now - timedelta(minutes=rules.idle_minutes),
            )
            .order_by(UserSession.last_seen_at.desc())
        )  # fmt: skip
        return list(rows)

    async def end_session(self, user_id: int, session_id: int) -> None:
        held = await self.session.get(UserSession, session_id)
        if held is None or held.user_id != user_id:
            raise LookupError(f"No session {session_id}")
        held.revoked_at = held.revoked_at or utcnow()

    async def end_others(self, user_id: int, keep: int | None) -> None:
        await self.session.execute(
            update(UserSession)
            .where(
                UserSession.user_id == user_id, UserSession.id != (keep or 0),
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=utcnow())
        )  # fmt: skip

    # -- the company's rules ----------------------------------------------------------------------

    async def set_policy(self, values: dict[str, Any], by: Principal) -> SecurityPolicy:
        if not by.verified:
            raise IdentityError("Sign in as a person with access to manage users")
        if values.get("domains"):
            values["domains"] = sorted({d.strip().lower().lstrip("@") for d in values["domains"]})
        rules = await policy(self.session)
        if values.get("second_step", "nobody") != "nobody" and not can_seal():
            raise IdentityError("The server has no encryption key yet. Set SECRET_ENCRYPTION_KEY.")
        self.session.add(rules)
        changes = apply_changes(rules, values)
        rules.updated_by = by.name
        await self.session.flush()
        record(self.session, by, "security.policy", "security_policy", rules.id, changes)
        return rules


async def tidy(session: AsyncSession) -> dict[str, int]:
    """Forget what is no longer needed: old notes, spent links and dead sessions."""
    now = utcnow()
    gone = {}
    for name, model, where in (
        ("events", AccessEvent, AccessEvent.at < now - KEEP_EVENTS),
        ("links", AccountLink, AccountLink.expires_at < now - timedelta(days=30)),
        ("sessions", UserSession, UserSession.expires_at < now - timedelta(days=30)),
        ("sign_ups", SignUp, (SignUp.state == "unconfirmed")
         & (SignUp.updated_at < now - timedelta(days=7))),
    ):  # fmt: skip
        gone[name] = (await session.execute(delete(model).where(where))).rowcount
    return gone


__all__ = ["Accounts", "TooManyError", "tidy"]
