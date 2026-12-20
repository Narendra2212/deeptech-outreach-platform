"""Tests for the agent runs API and the model providers.

No test here makes a network call. The provider dependency is overridden with a
stub, and the OpenAI adapter is only exercised for its configuration and error
handling, never for a live request.
"""

import asyncio
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.ai_engine.agents.providers import (
    ModelNotConfiguredError,
    OpenAIModel,
    RefusingModel,
    get_default_model,
)
from src.config.constants import FinancialBasis, ReviewStatus
from src.dashboard.backend.routers.agents import get_model, get_session, router
from src.database.connection import Base
from src.database.models import FinancialPeriod

D = Decimal

TABLES = [
    Base.metadata.tables[name]
    for name in (
        "financial_periods",
        "financial_evidence",
        "financial_audit_entries",
        "cap_table_stakeholders",
        "safe_instruments",
        "agent_runs",
    )
]


class StubModel:
    def __init__(self, reply="Draft cash analysis."):
        self.reply = reply
        self.calls = 0

    async def complete(self, prompt, *, system=None):
        self.calls += 1
        return self.reply


class FailingModel:
    def __init__(self, exc):
        self.exc = exc

    async def complete(self, prompt, *, system=None):
        raise self.exc


@pytest.fixture
def make_client(tmp_path):
    """Builds a test client bound to a throwaway SQLite file."""

    def _build(model=None):
        db_path = tmp_path / "agents-test.sqlite"
        url = f"sqlite+aiosqlite:///{db_path.as_posix()}"

        async def _create():
            engine = create_async_engine(url)
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all, tables=TABLES)
            await engine.dispose()

        if not db_path.exists():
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
        app.dependency_overrides[get_model] = lambda: model or StubModel()

        client = TestClient(app)
        client.db_url = url
        return client

    return _build


@pytest.fixture
def client(make_client):
    with make_client() as c:
        yield c


def _seed(client, objects):
    async def _insert():
        engine = create_async_engine(client.db_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            session.add_all(objects)
            await session.commit()
        await engine.dispose()

    asyncio.run(_insert())


def _period(
    month="2026-01", *, payroll="10000", status=ReviewStatus.APPROVED, basis=FinancialBasis.ACTUAL
):
    return FinancialPeriod(month=month, basis=basis, review_status=status, payroll=D(payroll))


# --------------------------------------------------------------------------
# Providers
# --------------------------------------------------------------------------


async def test_refusing_model_raises_rather_than_returning_text():
    """A missing provider must not look like an empty answer."""
    with pytest.raises(ModelNotConfiguredError):
        await RefusingModel().complete("anything")


def test_openai_model_requires_a_key(monkeypatch):
    monkeypatch.setattr(
        "src.ai_engine.agents.providers.get_settings",
        lambda: type("S", (), {"openai_api_key": None, "openai_model": "x"})(),
    )

    with pytest.raises(ModelNotConfiguredError, match="OPENAI_API_KEY"):
        OpenAIModel()


def test_default_model_falls_back_to_refusing(monkeypatch):
    """An unconfigured deployment must still import and start."""
    monkeypatch.setattr(
        "src.ai_engine.agents.providers.get_settings",
        lambda: type("S", (), {"openai_api_key": None, "openai_model": "x"})(),
    )

    assert isinstance(get_default_model(), RefusingModel)


def test_openai_model_defaults_to_zero_temperature(monkeypatch):
    """Output describing company finances should not vary run to run."""
    monkeypatch.setattr(
        "src.ai_engine.agents.providers.get_settings",
        lambda: type("S", (), {"openai_api_key": "test-key", "openai_model": "gpt-test"})(),
    )

    model = OpenAIModel()

    assert model.temperature == 0.0
    assert model.model == "gpt-test"


# --------------------------------------------------------------------------
# Running a skill
# --------------------------------------------------------------------------


def test_run_records_a_draft(client):
    _seed(client, [_period()])

    response = client.post(
        "/api/agents/cfo/run",
        json={
            "request": "What is our cash position?",
            "actor": "cfo@aerora.test",
            "opening_cash": "100000",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["agent_name"] == "cfo-agent"
    assert body["skill_name"] == "cash-monitoring"
    assert body["review_status"] == ReviewStatus.DRAFT
    assert body["is_publishable"] is False
    assert body["figures_used"]["cash"] == "90000.00"
    assert body["output"] == "Draft cash analysis."


def test_run_selects_a_skill_when_none_given(client):
    _seed(client, [_period()])

    body = client.post(
        "/api/agents/cfo/run",
        json={
            "request": "model our cap table dilution",
            "actor": "a",
            "opening_cash": "100000",
        },
    ).json()

    assert body["skill_name"] == "cap-table-management"


def test_run_422_when_nothing_matches(client):
    _seed(client, [_period()])

    response = client.post(
        "/api/agents/cfo/run",
        json={"request": "zzzzz", "actor": "a", "opening_cash": "100000"},
    )

    assert response.status_code == 422
    assert "No CFO skill matched" in response.json()["detail"]


def test_run_403_on_restricted_skill(client):
    _seed(client, [_period()])

    response = client.post(
        "/api/agents/cfo/run",
        json={
            "request": "run payroll",
            "actor": "a",
            "opening_cash": "100000",
            "skill": "payroll-processing",
        },
    )

    assert response.status_code == 403
    assert "restricted" in response.json()["detail"]


def test_run_403_on_another_packs_skill(client):
    _seed(client, [_period()])

    response = client.post(
        "/api/agents/cfo/run",
        json={
            "request": "build a deck",
            "actor": "a",
            "opening_cash": "100000",
            "skill": "deck",
        },
    )

    assert response.status_code == 403


def test_run_409_when_external_use_lacks_approved_data(client):
    _seed(client, [_period(status=ReviewStatus.DRAFT)])

    response = client.post(
        "/api/agents/cfo/run",
        json={
            "request": "cash position for the investor update",
            "actor": "a",
            "opening_cash": "100000",
            "for_external_use": True,
        },
    )

    assert response.status_code == 409


def test_run_422_on_bad_opening_cash(client):
    response = client.post(
        "/api/agents/cfo/run",
        json={"request": "cash position", "actor": "a", "opening_cash": "lots"},
    )
    assert response.status_code == 422


def test_run_503_when_no_provider_configured(make_client):
    with make_client(RefusingModel()) as client:
        _seed(client, [_period()])

        response = client.post(
            "/api/agents/cfo/run",
            json={"request": "cash position", "actor": "a", "opening_cash": "100000"},
        )

        assert response.status_code == 503


def test_run_502_when_provider_call_fails(make_client):
    from src.ai_engine.agents.providers import ModelCallError

    with make_client(FailingModel(ModelCallError("upstream exploded"))) as client:
        _seed(client, [_period()])

        response = client.post(
            "/api/agents/cfo/run",
            json={"request": "cash position", "actor": "a", "opening_cash": "100000"},
        )

        assert response.status_code == 502


def test_cfo_skill_list_excludes_restricted(client):
    body = client.get("/api/agents/cfo/skills").json()

    assert body["pack"] == "cfo"
    assert len(body["items"]) == 34
    assert "payroll-processing" not in body["items"]


# --------------------------------------------------------------------------
# Listing and review
# --------------------------------------------------------------------------


def test_list_and_filter_runs(client):
    _seed(client, [_period()])
    client.post(
        "/api/agents/cfo/run",
        json={"request": "cash position", "actor": "a", "opening_cash": "100000"},
    )

    assert client.get("/api/agents/runs").json()["total"] == 1
    assert client.get("/api/agents/runs", params={"agent_name": "cfo-agent"}).json()["total"] == 1
    assert client.get("/api/agents/runs", params={"agent_name": "nope"}).json()["total"] == 0
    assert client.get("/api/agents/runs", params={"review_status": "draft"}).json()["total"] == 1
    assert client.get("/api/agents/runs", params={"review_status": "approved"}).json()["total"] == 0


def test_get_single_run_and_404(client):
    _seed(client, [_period()])
    created = client.post(
        "/api/agents/cfo/run",
        json={"request": "cash position", "actor": "a", "opening_cash": "100000"},
    ).json()

    assert client.get(f"/api/agents/runs/{created['id']}").status_code == 200
    assert client.get("/api/agents/runs/9999").status_code == 404


def test_approving_a_run_does_not_make_draft_figures_publishable(client):
    """Approving the write-up must not launder provisional numbers."""
    _seed(client, [_period(status=ReviewStatus.DRAFT)])
    created = client.post(
        "/api/agents/cfo/run",
        json={"request": "cash position", "actor": "a", "opening_cash": "100000"},
    ).json()
    assert created["figures_approved"] is False

    approved = client.post(
        f"/api/agents/runs/{created['id']}/approve", json={"actor": "cfo@aerora.test"}
    )

    assert approved.status_code == 200
    body = approved.json()
    assert body["review_status"] == ReviewStatus.APPROVED
    assert body["is_publishable"] is False


def test_approved_run_on_approved_actuals_is_publishable(client):
    _seed(client, [_period()])
    created = client.post(
        "/api/agents/cfo/run",
        json={
            "request": "cash position",
            "actor": "a",
            "opening_cash": "100000",
            "for_external_use": True,
        },
    ).json()

    body = client.post(
        f"/api/agents/runs/{created['id']}/approve", json={"actor": "cfo@aerora.test"}
    ).json()

    assert body["figures_approved"] is True
    assert body["is_publishable"] is True


def test_double_approval_conflicts(client):
    _seed(client, [_period()])
    created = client.post(
        "/api/agents/cfo/run",
        json={"request": "cash position", "actor": "a", "opening_cash": "100000"},
    ).json()
    client.post(f"/api/agents/runs/{created['id']}/approve", json={"actor": "cfo"})

    again = client.post(f"/api/agents/runs/{created['id']}/approve", json={"actor": "cfo"})

    assert again.status_code == 409


def test_rejection_requires_a_reason(client):
    _seed(client, [_period()])
    created = client.post(
        "/api/agents/cfo/run",
        json={"request": "cash position", "actor": "a", "opening_cash": "100000"},
    ).json()

    response = client.post(f"/api/agents/runs/{created['id']}/reject", json={"actor": "cfo"})

    assert response.status_code == 422


def test_review_is_written_to_the_financial_audit_trail(client):
    """Agent output quoting finances is a financial representation."""
    _seed(client, [_period()])
    created = client.post(
        "/api/agents/cfo/run",
        json={"request": "cash position", "actor": "a", "opening_cash": "100000"},
    ).json()

    client.post(
        f"/api/agents/runs/{created['id']}/reject",
        json={"actor": "auditor@aerora.test", "reason": "Overstates the runway"},
    )

    async def _read():
        from sqlalchemy import select

        from src.database.models import FinancialAuditEntry

        engine = create_async_engine(client.db_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            rows = (
                (
                    await session.execute(
                        select(FinancialAuditEntry).where(
                            FinancialAuditEntry.entity_type == "agent_run"
                        )
                    )
                )
                .scalars()
                .all()
            )
            result = [(r.action, r.actor, r.reason) for r in rows]
        await engine.dispose()
        return result

    entries = asyncio.run(_read())

    assert len(entries) == 1
    assert entries[0][1] == "auditor@aerora.test"
    assert entries[0][2] == "Overstates the runway"
