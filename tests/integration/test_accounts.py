"""Getting an account, signing in, and keeping it safe."""

import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, update

from src.config.settings import get_settings
from src.core import account_mail
from src.core.accounts import tidy
from src.core.models import AccessEvent, AccountLink, User, UserSession
from src.core.security import STEP, totp
from src.core.work import notify
from src.crm.watch import mail_briefs
from src.database.types import utcnow
from tests.integration.conftest import PASSWORD, requires_db
from tests.integration.helpers import Mailbox, ok, refused

pytestmark = [pytest.mark.integration, requires_db]

NEW = "another long password 7"
AUTH = "/api/auth"


@pytest.fixture
def mail(monkeypatch):
    """A stand-in mailbox. Nothing here reaches a real one."""
    box = Mailbox()
    monkeypatch.setattr(account_mail, "sender", lambda: box)
    monkeypatch.setattr(get_settings(), "public_base_url", "https://company.example")
    return box


@pytest.fixture
def sealed(monkeypatch):
    monkeypatch.setenv("SECRET_ENCRYPTION_KEY", Fernet.generate_key().decode())


def link(letter, page):
    found = re.search(rf"https://company\.example/ui/#/{page}/([\w-]+)", letter.body)
    assert found, letter.body
    return found[1]


async def login(client, email, password=PASSWORD):
    return await client.post(f"{AUTH}/login", json={"email": email, "password": password})


async def test_nobody_gets_in_without_a_confirmed_address_and_a_yes(company, mail):
    founder, visitor = await company("founder"), await company.anonymous()
    assert (await ok(visitor.get(f"{AUTH}/options")))["sign_up"]
    ask = {"email": "New.Person@example.com", "full_name": "New Person", "password": NEW}
    first = await ok(visitor.post(f"{AUTH}/sign-up", json=ask))
    # An address with an account gets the same answer, and learns of it by mail.
    known = await ok(
        visitor.post(f"{AUTH}/sign-up", json=ask | {"email": "founder.one@example.com"})
    )
    assert known == first
    assert "already" in mail.sent[1].subject
    token = link(mail.sent[0], "confirm")
    assert (await login(visitor, ask["email"], NEW)).status_code == 401
    await refused(
        visitor.post(f"{AUTH}/confirm", json={"token": token, "password": PASSWORD}), "not the"
    )
    await ok(visitor.post(f"{AUTH}/confirm", json={"token": token, "password": NEW}))
    await refused(visitor.post(f"{AUTH}/confirm", json={"token": token, "password": NEW}), "used")
    assert (await login(visitor, ask["email"], NEW)).status_code == 401
    (asking,) = (await ok(founder.get("/api/admin/joining")))["asking"]
    answer = f"/api/admin/sign-ups/{asking['id']}/answer"
    assert (await founder.post(answer, json={"accept": True})).status_code == 422
    await ok(founder.post(answer, json={"accept": True, "roles": ["sales"]}))
    reply = await login(visitor, ask["email"], NEW)
    assert reply.status_code == 200 and reply.json()["user"]["roles"] == ["sales"]
    # Refused people stay out, and asking again changes nothing.
    await ok(visitor.post(f"{AUTH}/sign-up", json=ask | {"email": "b@example.com"}))
    token = link(mail.sent[-1], "confirm")
    await ok(visitor.post(f"{AUTH}/confirm", json={"token": token, "password": NEW}))
    (asking,) = (await ok(founder.get("/api/admin/joining")))["asking"]
    answer = f"/api/admin/sign-ups/{asking['id']}/answer"
    await ok(founder.post(answer, json={"accept": False}))
    await refused(founder.post(answer, json={"accept": True, "roles": ["sales"]}), "not waiting")
    assert (await login(visitor, "b@example.com", NEW)).status_code == 401


async def test_sign_up_can_be_closed_or_kept_to_company_addresses(company, mail):
    founder, visitor = await company("founder"), await company.anonymous()
    rules = {"sign_up": True, "domains": ["@Aerora.example"], "second_step": "nobody",
             "session_hours": 12, "idle_minutes": 60}  # fmt: skip
    kept = await ok(founder.put("/api/admin/security", json=rules))
    assert kept["domains"] == ["aerora.example"]
    ask = {"email": "x@example.com", "full_name": "X", "password": NEW}
    await refused(visitor.post(f"{AUTH}/sign-up", json=ask), "company email")
    await ok(founder.put("/api/admin/security", json=rules | {"sign_up": False}))
    await refused(visitor.post(f"{AUTH}/sign-up", json=ask), "invitation")
    assert not mail.sent
    sales = await company("sales")
    assert (await sales.put("/api/admin/security", json=rules)).status_code == 403


async def test_too_many_letters_are_not_sent(company, mail):
    visitor = await company.anonymous()
    ask = {"email": "x@example.com", "full_name": "X", "password": NEW}
    for _ in range(3):
        await ok(visitor.post(f"{AUTH}/sign-up", json=ask))
    await refused(visitor.post(f"{AUTH}/sign-up", json=ask), "Too many", 429)
    assert len(mail.sent) == 3


async def test_an_invitation_opens_one_account_with_what_was_chosen(company, mail):
    founder, visitor = await company("founder"), await company.anonymous()
    team = await ok(founder.post("/api/teams", json={"name": "Sales"}))
    invite = {"email": "guest@example.com", "full_name": "Guest", "roles": ["sales"],
              "teams": [team["id"]], "access_ends_on": "2099-01-01"}  # fmt: skip
    made = await ok(founder.post("/api/admin/invitations", json=invite))
    assert made == {"mailed": True, "link": None}
    old = link(mail.sent[0], "join")
    await ok(founder.post("/api/admin/invitations", json=invite))
    token = link(mail.sent[1], "join")
    await refused(visitor.post(f"{AUTH}/invitation", json={"token": old}), "used")
    seen = await ok(visitor.post(f"{AUTH}/invitation", json={"token": token}))
    assert seen["email"] == "guest@example.com"
    join = {"token": token, "password": "short"}
    await refused(visitor.post(f"{AUTH}/join", json=join), "12")
    await ok(visitor.post(f"{AUTH}/join", json=join | {"password": NEW}))
    await refused(visitor.post(f"{AUTH}/join", json=join | {"password": NEW}), "used")
    reply = (await login(visitor, "guest@example.com", NEW)).json()
    guest = await company.anonymous(token=reply["token"])
    mine = await ok(guest.get(f"{AUTH}/account"))
    assert mine["teams"] == ["Sales"] and mine["access_ends_on"] == "2099-01-01"
    assert mine["email_verified"]


async def test_an_invitation_gives_no_more_than_the_inviter_still_has(company, maker, mail):
    founder, admin = await company("founder"), await company("administrator")
    visitor = await company.anonymous()
    invite = {"email": "g@example.com", "full_name": "G", "roles": ["founder"]}
    await refused(admin.post("/api/admin/invitations", json=invite), "do not hold")
    await ok(admin.post("/api/admin/invitations", json=invite | {"roles": ["administrator"]}))
    token = link(mail.sent[0], "join")
    async with maker() as s:
        await s.execute(
            update(User)
            .where(User.email == "administrator.one@example.com")
            .values(is_active=False)
        )
        await s.commit()
    await refused(
        visitor.post(f"{AUTH}/join", json={"token": token, "password": NEW}), "no longer valid"
    )
    (waiting,) = (await ok(founder.get("/api/admin/joining")))["invitations"]
    await ok(founder.delete(f"/api/admin/invitations/{waiting['id']}"))
    await refused(visitor.post(f"{AUTH}/invitation", json={"token": token}), "used")


async def test_without_mail_links_are_handed_over_by_an_administrator(company):
    founder, sales = await company("founder"), await company("sales")
    visitor = await company.anonymous()
    options = await ok(visitor.get(f"{AUTH}/options"))
    assert not options["sign_up"] and not options["reset_by_mail"]
    made = await ok(founder.post("/api/admin/invitations", json={
        "email": "g@example.com", "full_name": "G", "roles": ["sales"]}))  # fmt: skip
    assert not made["mailed"] and made["link"].startswith("/ui/#/join/")
    answer = await ok(visitor.post(f"{AUTH}/forgot", json={"email": "sales.one@example.com"}))
    nobody = await ok(visitor.post(f"{AUTH}/forgot", json={"email": "nobody@example.com"}))
    assert answer == nobody
    (notice,) = (await ok(founder.get("/api/notifications")))["items"]
    assert "asks for a new password" in notice["message"]
    me = await ok(sales.get(f"{AUTH}/me"))
    given = await ok(founder.post(f"/api/admin/users/{me['user_id']}/reset-link"))
    token = given["link"].rpartition("/")[2]
    await ok(visitor.post(f"{AUTH}/reset", json={"token": token, "password": NEW}))
    # Every earlier session ended, and the old password is gone.
    assert (await sales.get(f"{AUTH}/me")).status_code == 401
    assert (await login(visitor, "sales.one@example.com")).status_code == 401
    assert (await login(visitor, "sales.one@example.com", NEW)).status_code == 200


async def test_an_administrator_cannot_open_a_founders_account(company):
    founder, admin = await company("founder"), await company("administrator")
    me = await ok(founder.get(f"{AUTH}/me"))
    url = f"/api/admin/users/{me['user_id']}"
    await refused(admin.post(f"{url}/reset-link"), "Ask a founder")
    await refused(admin.post(f"{url}/clear-second-step"), "Ask a founder")


async def test_a_forgotten_password_is_set_by_mail_once(company, maker, mail):
    await company("sales")
    visitor = await company.anonymous()
    await ok(visitor.post(f"{AUTH}/forgot", json={"email": "sales.one@example.com"}))
    token = link(mail.sent[0], "reset")
    async with maker() as s:
        held = await s.scalar(select(AccountLink))
        assert token not in (held.token_sha256, str(held.details))
    await refused(visitor.post(f"{AUTH}/reset", json={"token": token, "password": "short"}), "12")
    await ok(visitor.post(f"{AUTH}/reset", json={"token": token, "password": NEW}))
    await refused(visitor.post(f"{AUTH}/reset", json={"token": token, "password": NEW}), "used")
    assert mail.sent[-1].subject.startswith("Your password was changed")
    await ok(visitor.post(f"{AUTH}/forgot", json={"email": "sales.one@example.com"}))
    token = link(mail.sent[-1], "reset")
    async with maker() as s:
        await s.execute(update(AccountLink).values(expires_at=utcnow() - timedelta(minutes=1)))
        await s.commit()
    await refused(visitor.post(f"{AUTH}/reset", json={"token": token, "password": NEW}), "too old")


async def second_step_on(client):
    begun = await ok(client.post(f"{AUTH}/second-step", json={"password": PASSWORD}))
    assert begun["picture"].startswith("data:image/svg+xml")
    code = totp(begun["secret"], int(time.time() // STEP))
    codes = await ok(client.post(f"{AUTH}/second-step/confirm", json={"code": code}))
    return begun["secret"], codes["recovery_codes"], code


async def test_the_second_step_guards_the_account(company, maker, sealed):
    sales, visitor = await company("sales"), await company.anonymous()
    await refused(sales.post(f"{AUTH}/second-step", json={"password": NEW}), "wrong")
    secret, spare, used = await second_step_on(sales)
    async with maker() as s:
        user = await s.scalar(select(User))
        assert secret not in user.totp_secret
    first = (await login(visitor, "sales.one@example.com")).json()
    assert first["needs_code"] and "token" not in first
    # The ticket opens nothing, and a code works once.
    held = await company.anonymous(token=first["ticket"])
    assert (await held.get(f"{AUTH}/me")).status_code == 401
    enter = {"ticket": first["ticket"], "code": used}
    assert (await visitor.post(f"{AUTH}/login/code", json=enter)).status_code == 401
    reply = await visitor.post(f"{AUTH}/login/code", json=enter | {"code": spare[0]})
    assert reply.status_code == 200 and reply.json()["token"]
    first = (await login(visitor, "sales.one@example.com")).json()
    enter = {"ticket": first["ticket"], "code": spare[0]}
    assert (await visitor.post(f"{AUTH}/login/code", json=enter)).status_code == 401
    mine = await ok(sales.get(f"{AUTH}/account"))
    assert mine["second_step"] and secret not in str(mine) and "totp" not in str(mine)
    drop = {"password": PASSWORD, "code": spare[1]}
    await ok(sales.post(f"{AUTH}/second-step/remove", json=drop))
    assert "token" in (await login(visitor, "sales.one@example.com")).json()


async def test_guessing_codes_locks(company, sealed):
    sales, visitor = await company("sales"), await company.anonymous()
    await second_step_on(sales)
    first = (await login(visitor, "sales.one@example.com")).json()
    enter = {"ticket": first["ticket"], "code": "abcdef"}
    for _ in range(5):
        assert (await visitor.post(f"{AUTH}/login/code", json=enter)).status_code == 401
    assert (await login(visitor, "sales.one@example.com")).status_code == 401


async def test_the_company_can_ask_for_a_second_step(company, sealed):
    founder, sales = await company("founder"), await company("sales")
    rules = {"sign_up": False, "domains": [], "second_step": "everyone", "session_hours": 12,
             "idle_minutes": 60}  # fmt: skip
    await ok(founder.put("/api/admin/security", json=rules))
    assert (await sales.get("/api/tasks")).status_code == 403
    assert (await ok(sales.get(f"{AUTH}/me")))["must_add_second_step"]
    _, spare, _ = await second_step_on(sales)
    await ok(sales.get("/api/tasks"))
    drop = {"password": PASSWORD, "code": spare[0]}
    await refused(sales.post(f"{AUTH}/second-step/remove", json=drop), "rules ask")


async def test_sessions_can_be_seen_and_ended(company, maker):
    here, there = await company("sales"), await company("sales")
    mine = await ok(here.get(f"{AUTH}/account"))
    assert [s["is_this_one"] for s in mine["sessions"]].count(True) == 1
    other = next(s for s in mine["sessions"] if not s["is_this_one"])
    finance = await company("finance")
    assert (await finance.delete(f"{AUTH}/sessions/{other['id']}")).status_code == 404
    await ok(here.delete(f"{AUTH}/sessions/{other['id']}"))
    assert (await there.get(f"{AUTH}/me")).status_code == 401
    async with maker() as s:
        await s.execute(update(UserSession).values(last_seen_at=utcnow() - timedelta(days=1)))
        await s.commit()
    assert (await here.get(f"{AUTH}/me")).status_code == 401


async def test_access_that_ended_opens_nothing(company):
    founder, sales = await company("founder"), await company("sales")
    me = await ok(sales.get(f"{AUTH}/me"))
    await ok(founder.patch(f"/api/admin/users/{me['user_id']}",
                           json={"access_ends_on": "2020-01-01"}))  # fmt: skip
    assert (await sales.get(f"{AUTH}/me")).status_code == 401
    visitor = await company.anonymous()
    assert (await login(visitor, "sales.one@example.com")).status_code == 401


async def test_old_notes_are_forgotten_and_fresh_ones_kept(company, maker):
    await company("sales")
    async with maker() as s:
        s.add(AccessEvent(kind="sign_in", email="x@example.com", ok=False,
                          at=utcnow() - timedelta(days=200)))  # fmt: skip
        await s.commit()
        assert (await tidy(s))["events"] == 1
        assert len(list(await s.scalars(select(AccessEvent)))) == 1


async def test_the_brief_is_mailed_once_to_who_asked(company, maker, mail):
    await company("sales")
    await company("finance")

    settings = get_settings()
    on = datetime.now(ZoneInfo(settings.company_timezone)).date()
    async with maker() as s:
        for user in list(await s.scalars(select(User))):
            await notify(s, user.id, kind="brief", message="Two things", dedupe_key=f"brief:{on}")
            user.email_verified_at = utcnow()
            user.wants_mail = user.email.startswith("sales")
        await s.commit()
        assert (await mail_briefs(s, settings))["sent"] == 1
        assert (await mail_briefs(s, settings))["sent"] == 0
    assert [m.recipient for m in mail.sent] == ["sales.one@example.com"]
