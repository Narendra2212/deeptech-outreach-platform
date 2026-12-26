"""Signing in, getting an account, and looking after one's own."""

from datetime import date
from typing import Annotated, Any

import segno
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import Field, StringConstraints
from sqlalchemy import select

from src.config.secrets import can_seal
from src.config.settings import Settings, get_settings
from src.core import account_mail
from src.core.access import failed_sign_ins
from src.core.accounts import Accounts, TooManyError
from src.core.identity import (
    IdentityService,
    Principal,
    needs_second_step,
    policy,
    principal_for,
    tidy_words,
)
from src.core.middleware import caller_address
from src.core.models import AccessEvent, AccessGrant, SignUp, Team, User
from src.crm.watch import BACKUP_AGE, last_backup
from src.dashboard.backend.deps import Caller, Session
from src.dashboard.backend.routers.common import In, Limit, find, out, refusals
from src.database.types import utcnow

router = APIRouter(prefix="/api", tags=["accounts"])

Email = Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=320)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Password = Annotated[str, Field(max_length=1000)]
Token = Annotated[str, Field(min_length=20, max_length=200)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=6, max_length=40)]


def _desk(request: Request, session: Session) -> Accounts:
    return Accounts(
        session,
        get_settings(),
        address=caller_address(request),
        device=request.headers.get("User-Agent"),
    )


Desk = Annotated[Accounts, Depends(_desk)]


class answering:  # noqa: N801 - reads as a statement at the call site
    """Refusals of a public page. What was counted is saved even then."""

    def __init__(self, desk: Accounts, tasks: BackgroundTasks):
        self.desk, self.tasks = desk, tasks

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, kind, exc, tb) -> bool:
        await self.desk.session.commit()
        for letter in self.desk.letters:
            # Afterwards, so that the time taken does not tell whether one was sent.
            self.tasks.add_task(account_mail.deliver, letter)
        if isinstance(exc, TooManyError):
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        async with refusals():
            if exc:
                raise exc
        return False


async def _mail(desk: Accounts) -> bool:
    """Send now, for somebody who has to know whether it went."""
    results = [await account_mail.deliver(letter) for letter in desk.letters]
    return bool(results) and all(results)


# -- signing in ----------------------------------------------------------------


class LoginIn(In):
    email: str = Field(max_length=320)
    password: Password


class CodeIn(In):
    ticket: Token
    code: Code


def _me(principal: Principal, user: User | None) -> dict[str, Any]:
    return {
        "name": principal.name,
        "full_name": user.full_name if user else None,
        "user_id": principal.user_id,
        "verified": principal.verified,
        "roles": user.role_names if user else [],
        "permissions": sorted(principal.permissions),
        "must_add_second_step": principal.must_add_second_step,
    }


async def _entered(session, result: dict[str, Any]) -> dict[str, Any]:
    if "ticket" in result:
        return {"needs_code": True, "ticket": result["ticket"]}
    user = result["user"]
    return {
        "token": result["token"],
        "user": _me(principal_for(user, await policy(session)), user),
    }


@router.post("/auth/login")
async def login(payload: LoginIn, session: Session, desk: Desk, tasks: BackgroundTasks):
    async with answering(desk, tasks):
        result = await desk.sign_in(payload.email, payload.password)
    if result is None:
        raise HTTPException(
            status_code=401,
            detail="Sign-in failed. After five wrong passwords an account locks for 15 minutes.",
        )
    return await _entered(session, result)


@router.post("/auth/login/code")
async def login_code(payload: CodeIn, session: Session, desk: Desk, tasks: BackgroundTasks):
    """The second step: a code from the app, or one recovery code."""
    async with answering(desk, tasks):
        result = await desk.second_step(payload.ticket, payload.code)
    if result is None:
        raise HTTPException(status_code=401, detail="That code does not fit")
    return await _entered(session, result)


@router.get("/auth/options")
async def show_options(desk: Desk):
    """What the sign-in page can offer."""
    return await desk.options()


# -- getting an account ------------------------------------------------------------


class SignUpIn(In):
    email: Email
    full_name: Name
    password: Password
    note: str | None = Field(default=None, max_length=1000)


class ConfirmIn(In):
    token: Token
    password: Password


class LinkIn(In):
    token: Token


class JoinIn(ConfirmIn):
    full_name: Name | None = None


class ForgotIn(In):
    email: Email


@router.post("/auth/sign-up", status_code=202)
async def sign_up(payload: SignUpIn, desk: Desk, tasks: BackgroundTasks):
    async with answering(desk, tasks):
        await desk.ask(payload.email, payload.full_name, payload.password, payload.note)
    return {"message": "Look in your mailbox and confirm the address with the link in the email."}


@router.post("/auth/confirm")
async def confirm_address(payload: ConfirmIn, desk: Desk, tasks: BackgroundTasks):
    async with answering(desk, tasks):
        await desk.confirm(payload.token, payload.password)
    return {"message": "Thank you. An administrator now decides about your account."}


@router.post("/auth/invitation")
async def show_invitation(payload: LinkIn, desk: Desk):
    async with refusals():
        return await desk.invitation(payload.token)


@router.post("/auth/join", status_code=201)
async def join(payload: JoinIn, desk: Desk, tasks: BackgroundTasks):
    async with answering(desk, tasks), desk.session.begin_nested():
        await desk.join(payload.token, payload.password, payload.full_name)
    return {"message": "Your account is ready. Sign in with your new password."}


@router.post("/auth/forgot", status_code=202)
async def forgot(payload: ForgotIn, desk: Desk, tasks: BackgroundTasks):
    async with answering(desk, tasks):
        await desk.forgot(payload.email)
    return {
        "message": "If there is an account for this address, a link is on its way. Without mail, "
        "your administrator was told and can give you one."
    }


@router.post("/auth/reset", status_code=204)
async def reset(payload: ConfirmIn, desk: Desk, tasks: BackgroundTasks) -> None:
    async with answering(desk, tasks):
        await desk.reset(payload.token, payload.password)


# -- one's own account ---------------------------------------------------------------


async def _self(session, caller: Principal) -> User:
    if caller.user_id is None:
        raise HTTPException(status_code=409, detail="The shared key has no account of its own")
    return await session.get(User, caller.user_id, with_for_update=True)


class PasswordIn(In):
    current: Password
    new: Password


class ProveIn(In):
    password: Password


class BothIn(ProveIn):
    code: Code


class ConfirmCodeIn(In):
    code: Code


class ProfileIn(In):
    full_name: Name | None = None
    skills: list[str] | None = Field(default=None, max_length=30)
    wants_mail: bool | None = None


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, session: Session, caller: Caller) -> None:
    _, _, token = request.headers.get("Authorization", "").partition(" ")
    if token:
        await IdentityService(session).sign_out(token)
        await session.commit()


@router.get("/auth/me")
async def me(session: Session, caller: Caller):
    user = await session.get(User, caller.user_id) if caller.user_id else None
    return _me(caller, user)


@router.post("/auth/password", status_code=204)
async def change_password(payload: PasswordIn, session: Session, caller: Caller) -> None:
    user = await _self(session, caller)
    async with refusals():
        await IdentityService(session).change_password(
            user, current=payload.current, new=payload.new, by=caller
        )
    await session.commit()


@router.get("/auth/account")
async def my_account(session: Session, caller: Caller, desk: Desk):
    """Sign-in settings, where the caller is signed in, and what they were given."""
    user = await _self(session, caller)
    rules = await policy(session)
    events = await session.scalars(
        select(AccessEvent)
        .where(AccessEvent.user_id == user.id)
        .order_by(AccessEvent.id.desc())
        .limit(20)
    )
    grants = await session.scalars(
        select(AccessGrant)
        .where(AccessGrant.user_id == user.id)
        .order_by(AccessGrant.id.desc())
        .limit(30)
    )
    return _me(caller, user) | {
        "email_verified": user.email_verified_at is not None,
        "second_step": user.totp_confirmed_at is not None,
        "second_step_required": needs_second_step(user, rules),
        "skills": user.skills,
        "weekly_hours": user.weekly_hours,
        "wants_mail": user.wants_mail,
        "access_ends_on": user.access_ends_on,
        "teams": sorted(m.team.name for m in user.memberships),
        "sessions": [
            {"id": s.id, "address": s.address, "device": s.device, "created_at": s.created_at,
             "last_seen_at": s.last_seen_at, "is_this_one": s.id == caller.session_id}
            for s in await desk.sessions(user.id)
        ],
        "history": [out(e) for e in events],
        "grants": [out(g, is_live=g.is_live) for g in grants],
    }  # fmt: skip


@router.patch("/auth/account", status_code=204)
async def change_account(payload: ProfileIn, session: Session, caller: Caller) -> None:
    user = await _self(session, caller)
    values = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
    if "skills" in values:
        values["skills"] = tidy_words(values["skills"])
    async with refusals():
        await IdentityService(session).describe(user, values, by=caller)
    await session.commit()


@router.post("/auth/second-step")
async def begin_second_step(payload: ProveIn, session: Session, caller: Caller, desk: Desk):
    user = await _self(session, caller)
    async with refusals():
        secret, link = await desk.begin_second_step(user, payload.password)
    await session.commit()
    picture = segno.make(link, error="m").svg_data_uri(scale=5, dark="#16191d", light="#fff")
    return {"secret": secret, "picture": picture}


@router.post("/auth/second-step/confirm")
async def finish_second_step(payload: ConfirmCodeIn, session: Session, caller: Caller, desk: Desk):
    """Switches it on. The recovery codes are shown this once."""
    user = await _self(session, caller)
    async with refusals():
        codes = await desk.finish_second_step(user, payload.code, caller)
    await session.commit()
    return {"recovery_codes": codes}


@router.post("/auth/second-step/codes")
async def new_codes(payload: BothIn, session: Session, caller: Caller, desk: Desk):
    user = await _self(session, caller)
    async with refusals():
        codes = await desk.new_codes(user, payload.password, payload.code, caller)
    await session.commit()
    return {"recovery_codes": codes}


@router.post("/auth/second-step/remove", status_code=204)
async def drop_second_step(
    payload: BothIn, session: Session, caller: Caller, desk: Desk, tasks: BackgroundTasks
) -> None:
    user = await _self(session, caller)
    async with refusals():
        await desk.drop_second_step(user, payload.password, payload.code, caller)
    await session.commit()
    for letter in desk.letters:
        tasks.add_task(account_mail.deliver, letter)


@router.delete("/auth/sessions/{session_id}", status_code=204)
async def end_session(session_id: int, session: Session, caller: Caller, desk: Desk) -> None:
    user = await _self(session, caller)
    async with refusals():
        await desk.end_session(user.id, session_id)
    await session.commit()


@router.delete("/auth/sessions", status_code=204)
async def end_other_sessions(session: Session, caller: Caller, desk: Desk) -> None:
    user = await _self(session, caller)
    await desk.end_others(user.id, caller.session_id)
    await session.commit()


# -- for administrators -----------------------------------------------------------------


class InviteIn(In):
    email: Email
    full_name: Name
    roles: list[str] = Field(min_length=1, max_length=10)
    teams: list[int] = Field(default=[], max_length=20)
    access_ends_on: date | None = None


class AnswerIn(In):
    accept: bool
    roles: list[str] = Field(default=[], max_length=10)
    teams: list[int] = Field(default=[], max_length=20)


class PolicyIn(In):
    sign_up: bool
    domains: list[Annotated[str, Field(pattern=r"^@?[\w.-]+\.[A-Za-z]{2,}$")]] = Field(
        default=[], max_length=20
    )
    second_step: str = Field(pattern=r"^(nobody|approvers|everyone)$")
    session_hours: int = Field(ge=1, le=72)
    idle_minutes: int = Field(ge=5, le=1440)


@router.get("/admin/joining")
async def list_joining(session: Session, desk: Desk):
    """Open invitations and people asking for an account."""
    names = {t.id: t.name for t in await session.scalars(select(Team))}
    asking = await session.scalars(
        select(SignUp).where(SignUp.state.in_(["waiting", "unconfirmed"])).order_by(SignUp.id)
    )
    return {
        "invitations": [
            {"id": i.id, "email": i.email, "full_name": i.details["full_name"],
             "roles": i.details["roles"], "teams": [names.get(t) for t in i.details["teams"]],
             "invited_by": i.created_by, "expires_at": i.expires_at}
            for i in await desk.invitations()
        ],
        "asking": [
            {"id": s.id, "email": s.email, "full_name": s.full_name, "note": s.note,
             "state": s.state, "asked_at": s.created_at}
            for s in asking
        ],
        "mail": account_mail.can_mail(desk.settings),
    }  # fmt: skip


@router.post("/admin/invitations", status_code=201)
async def invite(payload: InviteIn, session: Session, caller: Caller, desk: Desk):
    async with refusals():
        token = await desk.invite(**payload.model_dump(), by=caller)
    await session.commit()
    mailed = await _mail(desk)
    # The link opens an account, so it is shown only when nobody else can deliver it.
    return {"mailed": mailed, "link": None if mailed else f"/ui/#/join/{token}"}


@router.delete("/admin/invitations/{invitation_id}", status_code=204)
async def take_back(invitation_id: int, session: Session, caller: Caller, desk: Desk) -> None:
    async with refusals():
        await desk.take_back(invitation_id, caller)
    await session.commit()


@router.post("/admin/sign-ups/{sign_up_id}/answer", status_code=204)
async def answer_sign_up(
    sign_up_id: int, payload: AnswerIn, session: Session, caller: Caller, desk: Desk
) -> None:
    if payload.accept and not payload.roles:
        raise HTTPException(status_code=422, detail="Choose at least one role")
    async with refusals():
        await desk.answer(sign_up_id, by=caller, **payload.model_dump())
    await session.commit()
    await _mail(desk)


@router.post("/admin/users/{user_id}/reset-link")
async def make_reset_link(user_id: int, session: Session, caller: Caller, desk: Desk):
    """For somebody who cannot receive the mail. Works once, for one hour."""
    user = await find(session, User, user_id)
    async with refusals():
        token = await desk.reset_link(user, caller)
    await session.commit()
    return {"link": f"/ui/#/reset/{token}"}


@router.post("/admin/users/{user_id}/clear-second-step", status_code=204)
async def clear_second_step(user_id: int, session: Session, caller: Caller, desk: Desk) -> None:
    user = await find(session, User, user_id)
    async with refusals():
        await desk.clear_second_step(user, caller)
    await session.commit()
    await _mail(desk)


@router.post("/admin/users/{user_id}/sign-out", status_code=204)
async def sign_out_user(user_id: int, session: Session, caller: Caller) -> None:
    user = await find(session, User, user_id)
    await IdentityService(session).end_sessions(user.id)
    await session.commit()


def safety_checks(settings: Settings) -> list[dict[str, Any]]:
    """What the server's own settings say about its safety. Says nothing secret."""
    backup = last_backup(settings)
    fresh = backup is not None and utcnow() - backup <= BACKUP_AGE
    https = (settings.public_base_url or "").startswith("https://")
    shared = bool(settings.api_key) and settings.allow_shared_api_key
    checks = [
        ("Reached over HTTPS", https, "Passwords could be read on the way."),
        ("Shared key switched off", not shared, "Whoever has the key gets in without an account."),
        ("Saved keys are encrypted", can_seal(), "No provider key can be saved without it."),
        ("Backup of the last day", fresh, "What came in since the last backup could be lost."),
    ]
    return [{"name": n, "ok": ok, "why": None if ok else why} for n, ok, why in checks]


@router.get("/admin/security")
async def show_security(session: Session, limit: Limit = 50):
    """The sign-in rules, how well accounts are protected, and recent sign-ins."""
    users = list(await session.scalars(select(User).where(User.is_active)))
    events = await session.scalars(select(AccessEvent).order_by(AccessEvent.id.desc()).limit(limit))
    failed, _ = await failed_sign_ins(session)
    return {
        "checks": safety_checks(get_settings()),
        "failed_today": failed,
        "locked": sorted(u.full_name for u in users if u.locked_until and u.locked_until > utcnow()),
        "policy": out(await policy(session)),
        "people": len(users),
        "with_second_step": sum(u.totp_confirmed_at is not None for u in users),
        "approvers_without": sorted(
            u.full_name for u in users
            if u.totp_confirmed_at is None and any(p.endswith(".approve") for p in u.permissions)
        ),
        "events": [out(e) for e in events],
    }  # fmt: skip


@router.put("/admin/security")
async def set_security(payload: PolicyIn, session: Session, caller: Caller, desk: Desk):
    async with refusals():
        rules = await desk.set_policy(payload.model_dump(), caller)
    await session.commit()
    return out(rules)
