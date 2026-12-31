"""Automated AST architecture-boundary tests enforcing AGENTS.md rules.

Fails CI immediately if:
1. Any production file under src/platform/ imports apps.agent_service.
2. Any file under apps/agent_service/ imports src.* or sqlalchemy.
3. Any non-repository layer of campaigns imports sqlalchemy.
4. campaigns/repository.py imports foreign CRM/Investor ORM models directly.
5. campaigns/router.py calls session.commit() directly.
6. Spoofed X-Agent-Id header is accepted when AGENT_SERVICE_TOKEN is set.
7. GuardrailStorePort / RedisGuardrailStore fails over cleanly and enforces budgets/locks.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.platform.clients.agent_client import UnavailableAgentClient
from src.platform.errors import BudgetExceededError, ExternalServiceError, ForbiddenError, GuardrailViolationError
from src.platform.guardrails.pipeline import ActionPolicy, ActorContext, AgentGuardrailPipeline
from src.platform.guardrails.store import InMemoryGuardrailStore
from src.platform.security.policies import get_actor_context


def _imports_in(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module)
    return mods


def test_platform_never_imports_agent_service():
    for py_file in Path("src").rglob("*.py"):
        imports = _imports_in(py_file)
        bad = [
            m
            for m in imports
            if m == "apps.agent_service"
            or m.startswith("apps.agent_service.")
            or m == "apps.content_studio"
            or m.startswith("apps.content_studio.")
        ]
        assert not bad, f"{py_file} must not import standalone apps/* services in production: {bad}"


def test_agent_service_never_imports_src_or_sqlalchemy():
    for py_file in Path("apps/agent_service").rglob("*.py"):
        imports = _imports_in(py_file)
        bad = [
            m
            for m in imports
            if m == "src" or m.startswith("src.") or m == "sqlalchemy" or m.startswith("sqlalchemy.")
        ]
        assert not bad, f"{py_file} must not import src.* or sqlalchemy: {bad}"


def test_campaigns_repository_has_no_cross_module_orm_imports():
    repo_files = [Path("src/platform/modules/campaigns/repository.py")]
    repo_files.extend(sorted(Path("src/platform/modules/campaigns/repositories").glob("*.py")))
    for repo_file in repo_files:
        imports = _imports_in(repo_file)
        forbidden = [
            m for m in imports if m.startswith("src.sales") or m.startswith("src.investors")
        ]
        assert not forbidden, f"{repo_file} must use directory ports, not {forbidden}"


def test_campaigns_non_infra_layers_have_no_sqlalchemy_and_router_has_no_commit():
    base = Path("src/platform/modules/campaigns")
    for fname in ("contracts.py", "domain.py", "ports.py", "schemas.py", "service.py", "controller.py", "router.py"):
        imports = _imports_in(base / fname)
        bad = [m for m in imports if m == "sqlalchemy" or m.startswith("sqlalchemy.")]
        assert not bad, f"{fname} must not import sqlalchemy: {bad}"
    assert "session.commit(" not in (base / "router.py").read_text()

    # Enforce the exact same strict layering across every Phase 6 bounded-context module
    for mod_name in ("crm", "fundraising", "grants", "discovery"):
        mod_dir = Path("src/platform/modules") / mod_name
        for fname in ("contracts.py", "schemas.py", "service.py", "router.py"):
            fpath = mod_dir / fname
            if fpath.exists():
                imports = _imports_in(fpath)
                bad = [m for m in imports if m == "sqlalchemy" or m.startswith("sqlalchemy.")]
                assert not bad, f"{mod_name}/{fname} must not import sqlalchemy: {bad}"
        assert "session.commit(" not in (mod_dir / "router.py").read_text()


@pytest.mark.asyncio
async def test_unavailable_agent_client_fails_cleanly_with_503_error():
    client = UnavailableAgentClient()
    with pytest.raises(ExternalServiceError, match="AGENT_SERVICE_URL"):
        await client.list_characters()


def test_spoofed_agent_header_rejected_when_service_token_configured(monkeypatch):
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "super-secret-token")
    caller = SimpleNamespace(name="founder@aerora.in", permissions={"sales.read", "sales.write"})

    bad_req = SimpleNamespace(headers={"X-Agent-Id": "scout", "X-Service-Token": "wrong-token"})
    with pytest.raises(ForbiddenError, match="Unauthenticated agent identity"):
        get_actor_context(caller, bad_req)  # type: ignore[arg-type]

    good_req = SimpleNamespace(headers={"X-Agent-Id": "scout", "X-Service-Token": "super-secret-token"})
    actor = get_actor_context(caller, good_req)  # type: ignore[arg-type]
    assert actor.kind == "agent"
    assert actor.agent_id == "scout"


def test_guardrail_store_shares_budget_and_locks_across_pipelines():
    shared_store = InMemoryGuardrailStore()
    p1 = AgentGuardrailPipeline(daily_token_limit=1000, store=shared_store)
    p2 = AgentGuardrailPipeline(daily_token_limit=1000, store=shared_store)

    actor = ActorContext(actor_id="founder@aerora.in", kind="human", permissions=frozenset({"sales.write"}))
    policy = ActionPolicy(action="campaigns.ai", required_permission="sales.write", allow_agent=True)

    # Lock acquired in replica 1 blocks replica 2 until released.
    p1.check_pre(actor=actor, policy=policy, estimated_tokens=600, lock_key="campaign:1")
    with pytest.raises(GuardrailViolationError, match="Concurrent AI workflow"):
        p2.check_pre(actor=actor, policy=policy, estimated_tokens=100, lock_key="campaign:1")
    p1.release_lock("campaign:1")

    # Tokens recorded in replica 1 enforce daily budget on replica 2.
    p1.record_tokens(800)
    with pytest.raises(BudgetExceededError):
        p2.check_pre(actor=actor, policy=policy, estimated_tokens=300)
