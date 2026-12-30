"""Phase 2 TDD suite: hard agent-service boundary, /internal/v1/* Tool Gateway & guardrails."""

from __future__ import annotations

import ast
import pathlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.agent_service.fx.container import build_agent_container
from apps.agent_service.main import create_agent_app
from packages.contracts.agents import AgentRunRequest, AgentRunResponse, LLMCompleteRequest
from src.platform.clients.agent_client import HttpAgentServiceClient
from src.platform.core.module import create_default_platform_module
from src.platform.errors import BudgetExceededError, ForbiddenError
from src.platform.fx.container import build_platform_container
from src.platform.guardrails.pipeline import ActorContext, AgentGuardrailPipeline
from src.platform.guardrails.store import InMemoryGuardrailStore


def _imports_in(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module)
    return mods


# ---------------------------------------------------------------------------
# Task 1 & 2: Hard boundary — zero apps.agent_service imports in ALL of src/
# ---------------------------------------------------------------------------


def test_entire_src_tree_never_imports_apps_agent_service() -> None:
    leaks: list[str] = []
    for py_file in pathlib.Path("src").rglob("*.py"):
        imports = _imports_in(py_file)
        bad = [m for m in imports if m == "apps.agent_service" or m.startswith("apps.agent_service.")]
        if bad:
            leaks.append(f"{py_file}: {bad}")
    assert not leaks, f"Core src/ must NEVER import apps.agent_service in production: {leaks}"


def test_ai_engine_never_imports_content_studio() -> None:
    for py_file in pathlib.Path("src/ai_engine").rglob("*.py"):
        imports = _imports_in(py_file)
        bad = [m for m in imports if m == "src.content_studio" or m.startswith("src.content_studio.")]
        assert not bad, f"{py_file} must not import src.content_studio: {bad}"


def test_pyproject_includes_packages_and_apps_and_contracts_exports_agents() -> None:
    pyproject = pathlib.Path("pyproject.toml").read_text(encoding="utf-8")
    assert '"packages*"' in pyproject
    assert '"apps*"' in pyproject

    import packages.contracts as contracts

    assert hasattr(contracts, "AgentRunRequest")
    assert hasattr(contracts, "LLMCompleteRequest")
    assert hasattr(contracts, "describe_active_llm_from_env")


@pytest.mark.asyncio
async def test_http_agent_client_complete_llm_hits_v1_llm_complete() -> None:
    agent_app = create_agent_app(service_token="tok-123")
    transport = httpx.ASGITransport(app=agent_app)
    client = HttpAgentServiceClient(
        base_url="http://agent-service",
        service_token="tok-123",
        transport=transport,
    )
    resp = await client.complete_llm(
        LLMCompleteRequest(
            trace_id="trace-llm-1",
            system_prompt="You are concise.",
            user_prompt="Say hello",
        )
    )
    assert resp.trace_id == "trace-llm-1"
    assert isinstance(resp.text, str) and len(resp.text) > 0


# ---------------------------------------------------------------------------
# Task 3: Scoped Internal Tool Gateway (/internal/v1/*)
# ---------------------------------------------------------------------------


def test_internal_tool_gateway_routes_registered_and_fail_closed(monkeypatch) -> None:
    from src.platform.modules.internal.router import router as internal_router

    app = FastAPI()
    module = create_default_platform_module()
    module.register(app)
    paths = set(app.openapi()["paths"].keys())
    assert "/internal/v1/finance/facts" in paths
    assert "/internal/v1/company/profile" in paths
    assert "/internal/v1/campaigns/{campaign_id}/summary" in paths

    client = TestClient(app)

    # 1) Fails closed when AGENT_SERVICE_TOKEN is unset
    monkeypatch.delenv("AGENT_SERVICE_TOKEN", raising=False)
    r_unset = client.get(
        "/internal/v1/company/profile",
        headers={"X-Service-Token": "any", "X-Caller-Permissions": "fundraising.read"},
    )
    assert r_unset.status_code in {401, 403}

    # 2) Fails closed with wrong token
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "secret-internal-token")
    r_bad = client.get(
        "/internal/v1/company/profile",
        headers={"X-Service-Token": "wrong", "X-Caller-Permissions": "fundraising.read"},
    )
    assert r_bad.status_code in {401, 403}

    # 3) Fails closed when caller lacks finance.read for /internal/v1/finance/facts
    r_perm = client.get(
        "/internal/v1/finance/facts",
        headers={
            "X-Service-Token": "secret-internal-token",
            "X-Caller-Actor": "viewer",
            "X-Caller-Permissions": "sales.read",
        },
    )
    assert r_perm.status_code == 403
    assert internal_router is not None


# ---------------------------------------------------------------------------
# Task 4: Auto-wired HttpPlatformBridge & Guardrails on /api/v2/agents/run
# ---------------------------------------------------------------------------


def test_agent_container_wires_http_platform_bridge_when_core_api_url_set(monkeypatch) -> None:
    monkeypatch.setenv("CORE_API_URL", "http://api:8000")
    container = build_agent_container()
    assert container.orchestrator._bridge is not None


@pytest.mark.asyncio
async def test_v2_agents_run_enforces_daily_token_budget() -> None:
    from src.platform.modules.agents.router import RunAgentDTO, run_agent

    fake_agent = SimpleNamespace(
        run_agent=AsyncMock(
            return_value=AgentRunResponse(
                trace_id="t-1",
                status="completed",
                character="jelly",
                output="ok",
                tokens_used=500,
                provider="deterministic",
                model="test",
            )
        )
    )
    guards = AgentGuardrailPipeline(daily_token_limit=400, store=InMemoryGuardrailStore())
    container = build_platform_container(guardrails=guards, agent_client=fake_agent)

    req = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(platform_container=container)),
        state=SimpleNamespace(request_id="req-budget-1"),
    )
    actor = ActorContext(
        actor_id="founder",
        kind="human",
        permissions=frozenset({"agents.run", "sales.write"}),
    )
    dto = RunAgentDTO(goal="Draft a short summary")

    # First call consumes 500 tokens (limit 400 -> estimated_tokens 800 exceeds 400 immediately!)
    with pytest.raises(BudgetExceededError):
        await run_agent(dto, req, actor)  # type: ignore[arg-type]
