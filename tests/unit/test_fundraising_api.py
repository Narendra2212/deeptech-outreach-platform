"""Tests for the fundraising API.

Runs against a real SQLite file with the session dependency overridden, so
routing, validation and the send guards are exercised end to end.

No test dispatches mail. The API stops at reservation by design, so there is no
code path here that could deliver a message.
"""

import asyncio
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.constants import MessageState, RoundStatus, TargetStage
from src.dashboard.backend.routers.fundraising import get_session, router
from src.database.connection import Base
from src.database.models import InvestorFirm, InvestorPerson

D = Decimal

TABLES = [
    Base.metadata.tables[n]
    for n in (
        "fundraising_rounds",
        "investor_firms",
        "investor_people",
        "investor_targets",
        "pipeline_events",
        "warm_introductions",
        "outreach_messages",
        "outreach_approvals",
        "suppressions",
        "send_ledger",
        "investor_meetings",
        "diligence_requests",
        "commitments",
        "fundraising_tasks",
    )
]


@pytest.fixture
def client(tmp_path):
    db_path = tmp_path / "fundraising.sqlite"
    url = f"sqlite+aiosqlite:///{db_path.as_posix()}"

    async def _create():
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=TABLES)
        await engine.dispose()

    asyncio.run(_create())

    engine = create_async_engine(url)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    app = FastAPI()
    app.include_router(router)

    async def _session():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_session] = _session

    with TestClient(app) as c:
        c.db_url = url
        yield c

    asyncio.run(engine.dispose())


def _seed(client, objects):
    async def _insert():
        engine = create_async_engine(client.db_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            session.add_all(objects)
            await session.commit()
        await engine.dispose()

    asyncio.run(_insert())


def _make_round(client, **kw):
    payload = {
        "name": kw.pop("name", "Seed 2027"),
        "stage": kw.pop("stage", "seed"),
        "target_amount": kw.pop("target_amount", "50000000"),
        "minimum_check": kw.pop("minimum_check", "200000"),
        "maximum_check": kw.pop("maximum_check", "1500000"),
        **kw,
    }
    response = client.post("/api/fundraising/rounds", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _make_firm(client, name="Acme Ventures"):
    _seed(client, [InvestorFirm(name=name, normalized_name=name.lower(), investor_type="vc")])
    return 1


# --------------------------------------------------------------------------
# Rounds
# --------------------------------------------------------------------------


def test_create_round_starts_in_planning(client):
    body = _make_round(client)

    assert body["status"] == RoundStatus.PLANNING
    assert body["is_open"] is False
    assert body["target_amount"] == "50000000.00"


def test_create_round_rejects_reversed_cheque_bounds(client):
    """A reversed pair silently breaks qualification, so fail loudly."""
    response = client.post(
        "/api/fundraising/rounds",
        json={
            "name": "Bad", "stage": "seed",
            "minimum_check": "2000000", "maximum_check": "100000",
        },
    )
    assert response.status_code == 422


def test_unknown_round_is_404(client):
    assert client.get("/api/fundraising/rounds/999").status_code == 404


def test_list_rounds_filters_by_status(client):
    _make_round(client)
    assert client.get("/api/fundraising/rounds").json()["total"] == 1
    assert (
        client.get("/api/fundraising/rounds", params={"status": "active"}).json()["total"]
        == 0
    )


# --------------------------------------------------------------------------
# Targets and pipeline
# --------------------------------------------------------------------------


def test_create_target_starts_at_research(client):
    r = _make_round(client)
    firm_id = _make_firm(client)

    response = client.post(
        f"/api/fundraising/rounds/{r['id']}/targets", json={"firm_id": firm_id}
    )

    assert response.status_code == 201
    assert response.json()["stage"] == TargetStage.RESEARCH


def test_target_requires_a_firm_or_person(client):
    r = _make_round(client)

    response = client.post(f"/api/fundraising/rounds/{r['id']}/targets", json={})

    assert response.status_code == 422
    assert "firm_id or a person_id" in response.json()["detail"]


def test_duplicate_target_is_rejected(client):
    r = _make_round(client)
    firm_id = _make_firm(client)
    client.post(f"/api/fundraising/rounds/{r['id']}/targets", json={"firm_id": firm_id})

    again = client.post(
        f"/api/fundraising/rounds/{r['id']}/targets", json={"firm_id": firm_id}
    )

    assert again.status_code == 409


def test_target_with_unknown_firm_is_404(client):
    r = _make_round(client)
    response = client.post(
        f"/api/fundraising/rounds/{r['id']}/targets", json={"firm_id": 999}
    )
    assert response.status_code == 404


def test_transition_records_history(client):
    r = _make_round(client)
    firm_id = _make_firm(client)
    t = client.post(
        f"/api/fundraising/rounds/{r['id']}/targets", json={"firm_id": firm_id}
    ).json()

    response = client.post(
        f"/api/fundraising/targets/{t['id']}/transition",
        json={"to_stage": "qualified", "actor": "founder@aerora.test"},
    )

    assert response.status_code == 200
    assert response.json()["target"]["stage"] == TargetStage.QUALIFIED

    history = client.get(f"/api/fundraising/targets/{t['id']}/history").json()
    assert history["total"] == 1
    assert history["items"][0]["to_stage"] == TargetStage.QUALIFIED


def test_terminal_transition_without_reason_conflicts(client):
    r = _make_round(client)
    firm_id = _make_firm(client)
    t = client.post(
        f"/api/fundraising/rounds/{r['id']}/targets", json={"firm_id": firm_id}
    ).json()

    response = client.post(
        f"/api/fundraising/targets/{t['id']}/transition",
        json={"to_stage": "passed", "actor": "a"},
    )

    assert response.status_code == 409
    assert "reason is required" in response.json()["detail"]


def test_regression_requires_explicit_permission(client):
    r = _make_round(client)
    firm_id = _make_firm(client)
    t = client.post(
        f"/api/fundraising/rounds/{r['id']}/targets", json={"firm_id": firm_id}
    ).json()
    client.post(
        f"/api/fundraising/targets/{t['id']}/transition",
        json={"to_stage": "diligence", "actor": "a"},
    )

    blocked = client.post(
        f"/api/fundraising/targets/{t['id']}/transition",
        json={"to_stage": "contacted", "actor": "a"},
    )
    assert blocked.status_code == 409

    allowed = client.post(
        f"/api/fundraising/targets/{t['id']}/transition",
        json={"to_stage": "contacted", "actor": "a", "allow_regression": True},
    )
    assert allowed.status_code == 200


def test_scoring_stores_an_explanation(client):
    """A stored score without a rationale cannot be defended."""
    r = _make_round(client)
    firm_id = _make_firm(client)
    t = client.post(
        f"/api/fundraising/rounds/{r['id']}/targets", json={"firm_id": firm_id}
    ).json()

    response = client.post(
        f"/api/fundraising/targets/{t['id']}/score",
        json={
            "sectors": ["drone"], "investment_stages": ["seed"],
            "geographies": ["india"], "ticket_size_min": "250000",
            "ticket_size_max": "1000000", "company_sectors": ["drone"],
            "company_country": "india", "claim_count": 2,
            "evidenced_claim_count": 2,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert Decimal(body["target"]["fit_score"]) > D(80)
    assert "Fit score" in body["target"]["fit_rationale"]
    assert len(body["score"]["contributions"]) == 6


# --------------------------------------------------------------------------
# Outreach: approval and send guards at the HTTP boundary
# --------------------------------------------------------------------------


def _make_message(client, address="partner@fund.test"):
    response = client.post(
        "/api/fundraising/messages",
        json={
            "recipient_address": address,
            "subject": "Aerora Dynamics — seed round",
            "body_text": "Hello, we are raising a seed round.",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_message_is_created_as_draft(client):
    body = _make_message(client)

    assert body["state"] == MessageState.DRAFT
    assert body["is_editable"] is True


def test_send_without_approval_conflicts(client):
    m = _make_message(client)

    response = client.post(f"/api/fundraising/messages/{m['id']}/reserve-send")

    assert response.status_code == 409
    assert "no live approval" in response.json()["detail"]


def test_approval_then_reservation_succeeds(client):
    m = _make_message(client)
    approved = client.post(
        f"/api/fundraising/messages/{m['id']}/approve",
        json={"approved_by": "founder@aerora.test"},
    )
    assert approved.status_code == 200
    assert len(approved.json()["approval"]["content_sha256"]) == 64

    reserved = client.post(f"/api/fundraising/messages/{m['id']}/reserve-send")

    assert reserved.status_code == 200
    assert reserved.json()["ledger"]["dispatch_status"] == "reserved"
    assert reserved.json()["message"]["state"] == MessageState.RESERVED


def test_editing_after_approval_blocks_the_send(client):
    """The invariant that matters most, enforced through HTTP."""
    m = _make_message(client)
    client.post(
        f"/api/fundraising/messages/{m['id']}/approve",
        json={"approved_by": "founder@aerora.test"},
    )

    edited = client.patch(
        f"/api/fundraising/messages/{m['id']}",
        json={"body_text": "Completely different pitch."},
    )
    assert edited.status_code == 200
    assert edited.json()["state"] == MessageState.DRAFT

    blocked = client.post(f"/api/fundraising/messages/{m['id']}/reserve-send")
    assert blocked.status_code == 409


def test_suppressed_recipient_blocks_the_send(client):
    m = _make_message(client)
    client.post(
        f"/api/fundraising/messages/{m['id']}/approve",
        json={"approved_by": "founder@aerora.test"},
    )
    client.post(
        "/api/fundraising/suppressions",
        json={
            "scope": "email", "value": "partner@fund.test",
            "reason": "Asked not to be contacted",
        },
    )

    response = client.post(f"/api/fundraising/messages/{m['id']}/reserve-send")

    assert response.status_code == 409
    assert "suppressed" in response.json()["detail"]


def test_domain_suppression_blocks_the_send(client):
    m = _make_message(client)
    client.post(
        f"/api/fundraising/messages/{m['id']}/approve",
        json={"approved_by": "founder@aerora.test"},
    )
    client.post(
        "/api/fundraising/suppressions",
        json={"scope": "domain", "value": "fund.test", "reason": "Conflict"},
    )

    assert client.post(
        f"/api/fundraising/messages/{m['id']}/reserve-send"
    ).status_code == 409


def test_second_send_to_the_same_recipient_conflicts(client):
    first = _make_message(client)
    client.post(
        f"/api/fundraising/messages/{first['id']}/approve",
        json={"approved_by": "founder@aerora.test"},
    )
    client.post(f"/api/fundraising/messages/{first['id']}/reserve-send")

    second = _make_message(client)
    client.post(
        f"/api/fundraising/messages/{second['id']}/approve",
        json={"approved_by": "founder@aerora.test"},
    )

    response = client.post(f"/api/fundraising/messages/{second['id']}/reserve-send")

    assert response.status_code == 409
    assert "already been reserved" in response.json()["detail"]


def test_reserved_message_cannot_be_edited(client):
    m = _make_message(client)
    client.post(
        f"/api/fundraising/messages/{m['id']}/approve",
        json={"approved_by": "founder@aerora.test"},
    )
    client.post(f"/api/fundraising/messages/{m['id']}/reserve-send")

    response = client.patch(
        f"/api/fundraising/messages/{m['id']}", json={"body_text": "too late"}
    )

    assert response.status_code == 409


def test_unknown_message_is_404(client):
    assert client.post("/api/fundraising/messages/999/approve", json={"approved_by": "x"}).status_code == 404


# --------------------------------------------------------------------------
# Commitments and progress
# --------------------------------------------------------------------------


def test_progress_separates_soft_from_hard(client):
    r = _make_round(client)
    client.post(
        f"/api/fundraising/rounds/{r['id']}/commitments",
        json={"investor_name": "Soft", "amount": "10000000", "status": "soft_circled"},
    )
    client.post(
        f"/api/fundraising/rounds/{r['id']}/commitments",
        json={"investor_name": "Signed", "amount": "15000000", "status": "signed"},
    )

    body = client.get(f"/api/fundraising/rounds/{r['id']}/progress").json()

    assert body["soft_committed"] == "10000000.00"
    assert body["hard_committed"] == "15000000.00"
    # Remaining counts hard commitments only.
    assert body["remaining_against_hard"] == "35000000.00"


def test_commitment_reports_whether_it_is_hard(client):
    r = _make_round(client)
    soft = client.post(
        f"/api/fundraising/rounds/{r['id']}/commitments",
        json={"investor_name": "Soft", "amount": "1000", "status": "soft_circled"},
    ).json()
    wired = client.post(
        f"/api/fundraising/rounds/{r['id']}/commitments",
        json={"investor_name": "Wired", "amount": "1000", "status": "wired"},
    ).json()

    assert soft["is_hard"] is False
    assert wired["is_hard"] is True


def test_commitment_rejects_non_positive_amount(client):
    r = _make_round(client)
    response = client.post(
        f"/api/fundraising/rounds/{r['id']}/commitments",
        json={"investor_name": "Zero", "amount": "0"},
    )
    assert response.status_code == 422


def test_progress_counts_pipeline_stages(client):
    r = _make_round(client)
    firm_id = _make_firm(client)
    t = client.post(
        f"/api/fundraising/rounds/{r['id']}/targets", json={"firm_id": firm_id}
    ).json()
    client.post(
        f"/api/fundraising/targets/{t['id']}/transition",
        json={"to_stage": "passed", "actor": "a", "reason": "Out of thesis"},
    )

    body = client.get(f"/api/fundraising/rounds/{r['id']}/progress").json()

    assert body["total_targets"] == 1
    assert body["passed"] == 1
    assert body["active_targets"] == 0


def test_empty_collections_return_cleanly(client):
    r = _make_round(client)
    firm_id = _make_firm(client)
    t = client.post(
        f"/api/fundraising/rounds/{r['id']}/targets", json={"firm_id": firm_id}
    ).json()

    assert client.get(f"/api/fundraising/targets/{t['id']}/meetings").json()["total"] == 0
    assert client.get(f"/api/fundraising/targets/{t['id']}/diligence").json()["overdue"] == 0
    assert client.get(f"/api/fundraising/rounds/{r['id']}/tasks").json()["total"] == 0
