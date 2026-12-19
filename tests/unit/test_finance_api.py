"""Tests for the financial records API.

Runs against a real in-memory SQLite database with the session dependency
overridden, so routing, validation, serialisation and the approval gate are all
exercised end to end rather than mocked.
"""

import asyncio
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.constants import FinancialBasis, ReviewStatus, StakeholderType
from src.dashboard.backend.routers.finance import get_session, router
from src.database.connection import Base
from src.database.models import CapTableStakeholder, FinancialPeriod, SafeInstrument

D = Decimal

FINANCIAL_TABLES = [
    Base.metadata.tables[name]
    for name in (
        "financial_periods",
        "financial_evidence",
        "financial_audit_entries",
        "cap_table_stakeholders",
        "safe_instruments",
    )
]


@pytest.fixture
def client(tmp_path):
    """App with only the finance router, backed by a throwaway SQLite file.

    A file rather than ``:memory:`` deliberately. An in-memory SQLite database
    belongs to a single connection, so seeding from outside the request cycle
    would either hit a different empty database or depend on pool reuse. A file
    is visible to every connection and every event loop, which keeps the fixture
    honest.
    """
    db_path = tmp_path / "finance-test.sqlite"
    url = f"sqlite+aiosqlite:///{db_path.as_posix()}"

    async def _create():
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=FINANCIAL_TABLES)
        await engine.dispose()

    asyncio.run(_create())

    engine = create_async_engine(url)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    app = FastAPI()
    app.include_router(router)

    async def _session():
        async with maker() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_session] = _session

    with TestClient(app) as test_client:
        test_client.db_url = url
        yield test_client

    asyncio.run(engine.dispose())


def _seed(client, objects):
    """Insert ORM objects directly, bypassing the API."""

    async def _insert():
        engine = create_async_engine(client.db_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            session.add_all(objects)
            await session.commit()
        await engine.dispose()

    asyncio.run(_insert())


def _period(month, *, payroll="10000", basis=FinancialBasis.ACTUAL, status=ReviewStatus.APPROVED):
    return FinancialPeriod(
        month=month, basis=basis, review_status=status, payroll=D(payroll)
    )


# --------------------------------------------------------------------------
# Recording periods
# --------------------------------------------------------------------------


def test_create_period_returns_draft_regardless_of_input(client):
    """A figure must pass review before it can be used externally."""
    response = client.post(
        "/api/finance/periods",
        params={"actor": "cfo@aerora.test"},
        json={"month": "2026-01", "payroll": "30000.50", "saas": "10000.25"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["review_status"] == ReviewStatus.DRAFT
    assert body["is_approved"] is False
    # Exact decimals preserved as strings, not floats.
    assert body["payroll"] == "30000.50"
    assert body["saas"] == "10000.25"
    assert body["other_rev"] is None


def test_create_period_rejects_malformed_month(client):
    response = client.post(
        "/api/finance/periods",
        params={"actor": "a"},
        json={"month": "2026-13", "payroll": "1"},
    )
    assert response.status_code == 422


def test_create_period_rejects_duplicate_month_and_basis(client):
    payload = {"month": "2026-01", "payroll": "100"}
    client.post("/api/finance/periods", params={"actor": "a"}, json=payload)

    duplicate = client.post("/api/finance/periods", params={"actor": "a"}, json=payload)

    assert duplicate.status_code == 409


def test_same_month_allowed_across_bases(client):
    client.post(
        "/api/finance/periods",
        params={"actor": "a"},
        json={"month": "2026-01", "payroll": "100", "basis": "actual"},
    )
    forecast = client.post(
        "/api/finance/periods",
        params={"actor": "a"},
        json={"month": "2026-01", "payroll": "120", "basis": "forecast"},
    )

    assert forecast.status_code == 201


def test_create_period_writes_audit_entry(client):
    created = client.post(
        "/api/finance/periods",
        params={"actor": "importer@aerora.test"},
        json={"month": "2026-01", "payroll": "100"},
    ).json()

    audit = client.get(f"/api/finance/audit/financial_period/{created['id']}")

    assert audit.status_code == 200
    items = audit.json()["items"]
    assert len(items) == 1
    assert items[0]["action"] == "created"
    assert items[0]["actor"] == "importer@aerora.test"


# --------------------------------------------------------------------------
# Review workflow
# --------------------------------------------------------------------------


def test_approve_then_reject_is_audited_in_order(client):
    created = client.post(
        "/api/finance/periods",
        params={"actor": "a"},
        json={"month": "2026-01", "payroll": "100"},
    ).json()
    pid = created["id"]

    approved = client.post(
        f"/api/finance/periods/{pid}/approve",
        json={"actor": "cfo@aerora.test", "reason": "Month closed"},
    )
    assert approved.status_code == 200
    assert approved.json()["review_status"] == ReviewStatus.APPROVED
    assert approved.json()["approved_by"] == "cfo@aerora.test"

    rejected = client.post(
        f"/api/finance/periods/{pid}/reject",
        json={"actor": "auditor@aerora.test", "reason": "Payroll unverified"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["approved_by"] is None

    actions = [i["action"] for i in client.get(f"/api/finance/audit/financial_period/{pid}").json()["items"]]
    assert actions == ["created", "approved", "rejected"]


def test_double_approval_conflicts(client):
    created = client.post(
        "/api/finance/periods",
        params={"actor": "a"},
        json={"month": "2026-01", "payroll": "100"},
    ).json()
    client.post(
        f"/api/finance/periods/{created['id']}/approve", json={"actor": "cfo"}
    )

    again = client.post(
        f"/api/finance/periods/{created['id']}/approve", json={"actor": "cfo"}
    )

    assert again.status_code == 409


def test_rejection_requires_a_reason(client):
    created = client.post(
        "/api/finance/periods",
        params={"actor": "a"},
        json={"month": "2026-01", "payroll": "100"},
    ).json()

    response = client.post(
        f"/api/finance/periods/{created['id']}/reject", json={"actor": "cfo"}
    )

    assert response.status_code == 422


def test_approving_unknown_period_is_404(client):
    response = client.post("/api/finance/periods/999/approve", json={"actor": "cfo"})
    assert response.status_code == 404


# --------------------------------------------------------------------------
# Derived figures
# --------------------------------------------------------------------------


def test_metrics_computes_burn_and_runway(client):
    _seed(client, [_period("2026-01"), _period("2026-02"), _period("2026-03")])

    response = client.get("/api/finance/metrics", params={"opening_cash": "100000"})

    assert response.status_code == 200
    body = response.json()
    assert body["month"] == "2026-03"
    # Scale reflects the NUMERIC(20,2) columns the figures were read from.
    assert body["cash"] == "70000.00"
    assert body["monthly_burn"] == "10000.00"
    # 70000.00 / 10000.00 divides exactly.
    assert body["runway_months"] == "7"
    assert body["zero_cash_month"] == "2026-10"
    assert body["cash_flow_positive"] is False


def test_metrics_requires_opening_cash(client):
    response = client.get("/api/finance/metrics")
    assert response.status_code == 422


def test_metrics_rejects_non_decimal_opening_cash(client):
    response = client.get("/api/finance/metrics", params={"opening_cash": "lots"})
    assert response.status_code == 422


def test_metrics_404_when_no_data(client):
    response = client.get("/api/finance/metrics", params={"opening_cash": "1000"})
    assert response.status_code == 404


def test_metrics_excludes_forecasts_from_actuals(client):
    _seed(
        client,
        [
            _period("2026-01", payroll="10000"),
            _period("2026-02", payroll="99999", basis=FinancialBasis.FORECAST),
        ],
    )

    body = client.get("/api/finance/metrics", params={"opening_cash": "100000"}).json()

    assert body["month"] == "2026-01"
    assert body["cash"] == "90000.00"


def test_external_metrics_blocked_without_approval(client):
    _seed(client, [_period("2026-01", status=ReviewStatus.DRAFT)])

    response = client.get(
        "/api/finance/metrics/external", params={"opening_cash": "100000"}
    )

    assert response.status_code == 409
    assert "approved" in response.json()["detail"].lower()


def test_external_metrics_returns_approved_actuals(client):
    _seed(client, [_period("2026-01", payroll="10000")])

    response = client.get(
        "/api/finance/metrics/external", params={"opening_cash": "100000"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["approved_only"] is True
    assert body["cash"] == "90000.00"


# --------------------------------------------------------------------------
# Cap table and round modelling
# --------------------------------------------------------------------------


def test_cap_table_excludes_converted_safes_and_reports_pool(client):
    import datetime

    _seed(
        client,
        [
            CapTableStakeholder(name="Founder", shares=D("8000000")),
            CapTableStakeholder(
                name="Pool", stakeholder_type=StakeholderType.POOL, shares=D("1000000")
            ),
            SafeInstrument(investor_name="Open", principal=D("1000000")),
            SafeInstrument(
                investor_name="Converted",
                principal=D("500000"),
                converted_on=datetime.date(2026, 6, 1),
            ),
        ],
    )

    body = client.get("/api/finance/cap-table").json()

    assert [s["investor"] for s in body["safes"]] == ["Open"]
    assert body["unallocated_pool_shares"] == "1000000.000000"
    assert {s["name"] for s in body["stakeholders"]} == {"Founder", "Pool"}


def test_round_model_against_stored_cap_table(client):
    _seed(client, [CapTableStakeholder(name="Founder", shares=D("8000000"))])

    response = client.post(
        "/api/finance/round-model",
        json={"pre_money": "8000000", "new_money": "2000000", "pool_target": "0"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["post_money"] == "10000000"
    assert body["price_per_share"] == "1"
    by_name = {r["name"]: r for r in body["rows"]}
    assert by_name["Founder"]["pct"] == "0.8"
    assert by_name["New investors"]["pct"] == "0.2"


def test_round_model_conflicts_on_empty_cap_table(client):
    response = client.post(
        "/api/finance/round-model",
        json={"pre_money": "8000000", "new_money": "2000000"},
    )
    assert response.status_code == 409


def test_round_model_validates_inputs(client):
    response = client.post(
        "/api/finance/round-model",
        json={"pre_money": "0", "new_money": "2000000"},
    )
    assert response.status_code == 422


def test_audit_history_empty_for_unknown_entity(client):
    body = client.get("/api/finance/audit/financial_period/4242").json()
    assert body["total"] == 0
