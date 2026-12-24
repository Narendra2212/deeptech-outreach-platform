"""Identity, permissions, audit, approvals and tasks, through the real app."""

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from src.core.approvals import ApprovalError, ApprovalService
from src.core.identity import Principal
from src.core.middleware import is_public
from src.core.permissions import ALL_PERMISSIONS, required_permission
from src.core.work import sweep_deadlines
from src.dashboard.backend.main import app, settings as app_settings
from src.outreach import sending
from tests.integration.conftest import PASSWORD, requires_db

pytestmark = [pytest.mark.integration, requires_db]

ASKER = Principal("asker@example.com", ALL_PERMISSIONS, verified=True)
OTHER = Principal("other@example.com", ALL_PERMISSIONS, verified=True)
THIRD = Principal("third@example.com", ALL_PERMISSIONS, verified=True)


def test_every_api_route_has_an_access_rule():
    """A route nobody classified is refused, so this fails before users do."""
    missing = [
        (method, path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/api/") and not is_public(path)
        for method in operations
        if required_permission(method.upper(), path.replace("{", "").replace("}", "")) is None
    ]
    assert missing == []


# -- signing in ----------------------------------------------------------------


async def test_no_credentials_and_bad_tokens_are_refused(company):
    for client in (
        await company.anonymous(),
        await company.anonymous(token="made-up"),
        await company.anonymous(**{"X-API-Key": "wrong"}),
    ):
        assert (await client.get("/api/tasks")).status_code == 401


async def test_a_bad_token_does_not_fall_back_to_the_shared_key(company):
    client = await company.anonymous(token="expired", **{"X-API-Key": "shared-test-key"})
    assert (await client.get("/api/tasks")).status_code == 401


async def test_shared_key_works_until_switched_off(company, monkeypatch):
    client = await company.anonymous(**{"X-API-Key": "shared-test-key"})
    assert (await client.get("/api/tasks")).status_code == 200
    monkeypatch.setattr(app_settings, "allow_shared_api_key", False)
    assert (await client.get("/api/tasks")).status_code == 401


async def test_production_without_a_key_is_closed(company, monkeypatch):
    monkeypatch.setattr(app_settings, "api_key", None)
    client = await company.anonymous()
    monkeypatch.setattr(app_settings, "app_env", "production")
    assert (await client.get("/api/tasks")).status_code == 401
    monkeypatch.setattr(app_settings, "app_env", "development")
    assert (await client.get("/api/tasks")).status_code == 200


async def test_five_wrong_passwords_lock_the_account(company):
    await company("sales")
    client = await company.anonymous()
    for _ in range(5):
        bad = {"email": "sales.one@example.com", "password": "wrong"}
        assert (await client.post("/api/auth/login", json=bad)).status_code == 401
    good = {"email": "sales.one@example.com", "password": PASSWORD}
    assert (await client.post("/api/auth/login", json=good)).status_code == 401


async def test_signing_out_ends_the_session(company):
    client = await company("sales")
    assert (await client.post("/api/auth/logout")).status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_changing_a_password_ends_other_sessions(company):
    first, second = await company("sales"), await company("sales")
    body = {"current": PASSWORD, "new": "another long password"}
    assert (await first.post("/api/auth/password", json=body)).status_code == 204
    assert (await second.get("/api/auth/me")).status_code == 401


async def test_password_hash_never_leaves_the_api(company):
    founder = await company("founder")
    assert "scrypt" not in (await founder.get("/api/admin/users")).text


# -- permissions ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "method", "path", "allowed"),
    [
        ("sales", "GET", "/api/finance/periods", False),
        ("sales", "GET", "/api/admin/users", False),
        ("sales", "GET", "/api/settings/credentials", False),
        ("advisor", "POST", "/api/fundraising/rounds", False),
        ("fundraising", "POST", "/api/fundraising/messages/1/approve", False),
        ("accountant", "POST", "/api/finance/periods/1/approve", False),
        ("administrator", "GET", "/api/admin/users", True),
        ("founder", "GET", "/api/admin/audit", True),
    ],
)
async def test_role_boundaries(company, role, method, path, allowed):
    client = await company(role)
    assert ((await client.request(method, path)).status_code != 403) is allowed


NEW_USER = {"email": "n@example.com", "full_name": "N", "password": "a long enough one"}


async def test_an_administrator_cannot_grant_more_than_they_hold(company):
    admin = await company("administrator")
    reply = await admin.post("/api/admin/users", json={**NEW_USER, "roles": ["founder"]})
    assert reply.status_code == 422
    assert "do not hold" in reply.json()["detail"]


async def test_the_shared_key_creates_the_first_founder_and_nobody_after(company):
    key = await company.anonymous(**{"X-API-Key": "shared-test-key"})
    body = {**NEW_USER, "roles": ["founder"]}
    assert (await key.post("/api/admin/users", json=body)).status_code == 201
    body["email"] = "second@example.com"
    assert (await key.post("/api/admin/users", json=body)).status_code == 422


async def test_the_last_founder_cannot_be_removed(company):
    founder = await company("founder")
    me = (await founder.get("/api/auth/me")).json()
    reply = await founder.patch(f"/api/admin/users/{me['user_id']}", json={"is_active": False})
    assert reply.status_code == 422


async def test_an_administrator_cannot_loosen_approval_policy(company):
    body = {"action": "erp.payment_entry.submit", "allow_self_approval": True}
    admin, founder = await company("administrator"), await company("founder")
    assert (await admin.put("/api/admin/policies", json=body)).status_code == 403
    assert (await founder.put("/api/admin/policies", json=body)).status_code == 200
    body["action"] = "nonsense"
    assert (await founder.put("/api/admin/policies", json=body)).status_code == 422


async def test_audit_events_cannot_be_changed_or_deleted(company, maker):
    await company("founder")
    async with maker() as s:
        for statement in ("UPDATE audit_events SET actor='x'", "DELETE FROM audit_events"):
            with pytest.raises(DBAPIError, match="append-only"):
                await s.execute(text(statement))
            await s.rollback()


# -- approvals -----------------------------------------------------------------


async def _ask(session, content, amount=None):
    return await ApprovalService(session).request(
        action="erp.purchase_order.submit",
        permission="procurement.approve",
        subject_type="Purchase Order",
        subject_id="PO-1",
        content=content,
        summary="PO-1",
        by=ASKER,
        amount=amount,
    )


def _spend(session, content):
    return ApprovalService(session).consume(
        action="erp.purchase_order.submit",
        subject_type="Purchase Order",
        subject_id="PO-1",
        content=content,
    )


async def test_nobody_approves_their_own_request(maker):
    async with maker() as s:
        request = await _ask(s, {"qty": 10})
        with pytest.raises(ApprovalError, match="cannot also approve"):
            await ApprovalService(s).decide(request.id, approve=True, by=ASKER)


async def test_the_shared_key_cannot_approve(maker):
    from src.core.identity import SHARED_KEY

    async with maker() as s:
        request = await _ask(s, {"qty": 10})
        with pytest.raises(ApprovalError, match="personal account"):
            await ApprovalService(s).decide(request.id, approve=True, by=SHARED_KEY)


async def test_an_approval_covers_only_the_approved_content_and_only_once(maker):
    async with maker() as s:
        request = await _ask(s, {"qty": 10})
        with pytest.raises(ApprovalError):
            await _spend(s, {"qty": 10})
        await ApprovalService(s).decide(request.id, approve=True, by=OTHER)
        with pytest.raises(ApprovalError, match="changed after"):
            await _spend(s, {"qty": 100})
        await _spend(s, {"qty": 10})
        with pytest.raises(ApprovalError):
            await _spend(s, {"qty": 10})


async def test_changed_content_supersedes_the_open_request(maker):
    async with maker() as s:
        first = await _ask(s, {"qty": 10})
        assert (await _ask(s, {"qty": 10})).id == first.id
        await _ask(s, {"qty": 11})
        with pytest.raises(ApprovalError, match="superseded"):
            await ApprovalService(s).decide(first.id, approve=True, by=OTHER)


async def test_an_unknown_amount_gets_the_strictest_tier(maker):
    from src.core.models import ApprovalPolicy

    async with maker() as s:
        for floor, needed in ((0, 1), (100_000, 2)):
            s.add(
                ApprovalPolicy(
                    action="erp.purchase_order.submit",
                    min_amount=floor,
                    approvals_required=needed,
                    updated_by="t",
                )
            )
        await s.flush()
        request = await _ask(s, {"qty": 1})
        assert request.approvals_required == 2
        service = ApprovalService(s)
        await service.decide(request.id, approve=True, by=OTHER)
        with pytest.raises(ApprovalError):
            await _spend(s, {"qty": 1})
        await service.decide(request.id, approve=True, by=THIRD)
        await _spend(s, {"qty": 1})


async def test_two_concurrent_attempts_spend_one_approval_once(maker):
    async with maker() as s:
        request = await _ask(s, {"qty": 10})
        await ApprovalService(s).decide(request.id, approve=True, by=OTHER)
        await s.commit()

    async def attempt():
        async with maker() as s:
            await _spend(s, {"qty": 10})
            await asyncio.sleep(0.05)
            await s.commit()

    results = await asyncio.gather(attempt(), attempt(), return_exceptions=True)
    assert sum(isinstance(r, ApprovalError) for r in results) == 1


# -- tasks ---------------------------------------------------------------------


async def test_completing_a_task_needs_its_evidence(company):
    client = await company("engineering")
    body = {"title": "Thrust test", "acceptance_criteria": "Report filed"}
    task = (await client.post("/api/tasks", json=body)).json()
    url = f"/api/tasks/{task['id']}"
    assert (await client.patch(url, json={"state": "completed"})).status_code == 409
    done = {"state": "completed", "completion_evidence": "TR-014"}
    assert (await client.patch(url, json=done)).json()["state"] == "completed"


async def test_tasks_of_others_are_not_visible(company):
    founder, sales = await company("founder"), await company("sales")
    me = (await founder.get("/api/auth/me")).json()
    body = {"title": "Private", "assignee_id": me["user_id"]}
    task = (await founder.post("/api/tasks", json=body)).json()
    assert (await sales.get("/api/tasks")).json()["total"] == 0
    assert (await sales.patch(f"/api/tasks/{task['id']}", json={"title": "x"})).status_code == 404


async def test_deadline_reminders_are_sent_once(company, maker):
    client = await company("sales")
    me = (await client.get("/api/auth/me")).json()
    body = {"title": "Late", "assignee_id": me["user_id"], "due_at": "2020-01-01T00:00:00Z"}
    await client.post("/api/tasks", json=body)
    for expected in (1, 0):
        async with maker() as s:
            assert (await sweep_deadlines(s))["overdue"] == expected
            await s.commit()
    assert len((await client.get("/api/notifications")).json()["items"]) == 1


# -- follow-up rules on the shared send ledger -----------------------------------


async def test_follow_ups_need_a_confirmed_earlier_step_and_a_gap(maker):
    from datetime import timedelta

    from src.config.constants import DispatchStatus
    from src.database.models import OutreachMessage
    from src.database.types import utcnow

    async with maker() as s:
        controls = sending.SendControls(s)

        async def send(step):
            message = OutreachMessage(
                recipient_address="a@b.example",
                recipient_normalized="a@b.example",
                subject=f"s{step}",
                body_text="b",
                sequence_step=step,
            )
            s.add(message)
            await s.flush()
            await controls.approve(message, approved_by="x")
            return await controls.reserve_send(message, provider="gmail")

        first = await send(1)
        with pytest.raises(sending.AlreadySentError):
            await send(1)
        with pytest.raises(sending.TooSoonError, match="not been confirmed"):
            await send(2)
        first.dispatch_status = DispatchStatus.SENT
        first.completed_at = utcnow()
        with pytest.raises(sending.TooSoonError, match="no sooner"):
            await send(2)
        first.completed_at = utcnow() - timedelta(days=5)
        assert (await send(2)).sequence_step == 2


# -- front page and search ---------------------------------------------------------


async def test_the_front_page_and_search_show_only_permitted_records(company):
    sales, accountant = await company("sales"), await company("accountant")
    source = {"source_url": "https://example.com"}
    body = {"name": "100% Findable Works", **source}
    assert (await sales.post("/api/sales/accounts", json=body)).status_code == 201
    query = {"q": "100% find"}
    assert len((await sales.get("/api/search", params=query)).json()["items"]) == 1
    assert (await sales.get("/api/search", params={"q": "%%"})).json()["items"] == []
    assert (await accountant.get("/api/search", params=query)).json()["items"] == []
    links = [t["link"] for t in (await accountant.get("/api/overview")).json()["tiles"]]
    # An accountant may read bills and papers. Nobody has recorded a balance, so no cash is shown.
    assert links == [
        "#/inbox", "#/inbox", "#/spending/bills", "#/spending/purchases", "#/documents",
    ]  # fmt: skip
