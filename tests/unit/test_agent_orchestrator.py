"""Tests for the Unified Agent Orchestrator, Shared 70-Skill Library, ToolManager & Native Tool Calling."""

from __future__ import annotations

import ast
import json
import pathlib

import httpx
import pytest
from fastapi import FastAPI

from apps.agent_service.fx.container import build_agent_container
from apps.agent_service.main import create_agent_app
from apps.agent_service.ports.llm import LLMResult, LLMToolTurn, ToolCallRequest
from apps.agent_service.providers.gemini_provider import GeminiProvider
from apps.agent_service.tools.manager import ToolManager
from packages.contracts.agents import AgentRunRequest, FinancialFactsDTO
from packages.skills.loader import get_skill_manager
from src.platform.core.module import create_default_platform_module


def test_packages_skills_and_agent_service_have_zero_sqlalchemy_or_src_imports():
    """Architectural invariant: zero DB/ORM coupling in apps/agent_service and packages/."""
    roots = [pathlib.Path("apps/agent_service"), pathlib.Path("packages")]
    forbidden = ("sqlalchemy", "src.database", "src.finance", "src.sales", "src.investors")
    for root in roots:
        for py in root.rglob("*.py"):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert not alias.name.startswith(forbidden), f"{py} imports {alias.name}"
                elif isinstance(node, ast.ImportFrom) and node.module:
                    assert not node.module.startswith(forbidden), f"{py} imports {node.module}"


def test_shared_skill_manager_loads_all_70_skills_and_references():
    mgr = get_skill_manager()
    assert set(mgr.packs) == {"cfo", "fundraising", "investor_relations", "investor_research"}
    assert len(mgr.all_skills()) == 70
    assert len(mgr.all_skills("cfo")) == 36
    assert len(mgr.all_skills("fundraising")) == 15
    assert len(mgr.all_skills("investor_relations")) == 11
    assert len(mgr.all_skills("investor_research")) == 8

    # Progressive disclosure: references & schemas load cleanly
    inv_list = mgr.get("investor-list")
    assert "scoring.md" in inv_list.list_references()
    assert len(inv_list.read_reference("scoring.md")) > 50
    schema = mgr.load_pack_schema("investor_research", "fund_match.schema.json")
    assert isinstance(schema, dict)


def test_tool_manager_polymorphic_scoping_and_zero_hardcoding(monkeypatch):
    mgr_src = pathlib.Path("apps/agent_service/tools/manager.py").read_text(encoding="utf-8")
    assert '"web_scrape_vc"' not in mgr_src
    assert '"get_financial_facts"' not in mgr_src

    mgr = ToolManager()
    ledger_tools_no_perm = mgr.tools_for_persona(
        allowed_tool_names=("get_financial_facts", "list_skills"),
        caller_permissions=frozenset(),
    )
    assert [t.name for t in ledger_tools_no_perm] == ["list_skills"]

    ledger_tools_with_perm = mgr.tools_for_persona(
        allowed_tool_names=("get_financial_facts", "list_skills"),
        caller_permissions=frozenset({"finance.read"}),
    )
    assert {t.name for t in ledger_tools_with_perm} == {"get_financial_facts", "list_skills"}

    monkeypatch.setenv("HIDDEN_AGENT_TOOLS", "list_skills")
    assert mgr.get("list_skills") is None


@pytest.mark.asyncio
async def test_orchestrator_hard_refuses_restricted_skills_and_missing_financial_facts():
    called = {"llm": 0}

    class SpyLLM:
        model_name = "spy-model"
        provider_name = "spy"

        async def complete(self, **kwargs):
            called["llm"] += 1
            return LLMResult(text="should not run", tokens_used=1, model=self.model_name)

        async def complete_with_tools(self, **kwargs):
            called["llm"] += 1
            return LLMToolTurn(text="should not run", tokens_used=1, model=self.model_name)

    container = build_agent_container(llm=SpyLLM())

    # 1. Restricted CFO skill refused BEFORE LLM call
    r1 = await container.orchestrator.run(
        AgentRunRequest(
            trace_id="t-restricted",
            goal="Process monthly payroll for our engineering team",
            character="ledger",
            skill="payroll-processing",
            caller_permissions=["finance.read"],
        )
    )
    assert r1.status == "refused"
    assert "payroll" in (r1.refusal_reason or "").lower()
    assert called["llm"] == 0

    # 2. CFO skill without authoritative FinancialFacts refused BEFORE LLM call
    r2 = await container.orchestrator.run(
        AgentRunRequest(
            trace_id="t-no-facts",
            goal="Analyze our monthly cash burn and runway",
            character="ledger",
            skill="cash-forecasting",
            caller_permissions=["finance.read"],
        )
    )
    assert r2.status == "refused"
    assert "financialfacts" in (r2.refusal_reason or "").lower()
    assert called["llm"] == 0

    # 3. External use with unapproved figures refused BEFORE LLM call
    r3 = await container.orchestrator.run(
        AgentRunRequest(
            trace_id="t-unapproved",
            goal="Draft investor update for Q4",
            character="atlas",
            skill="draft-update",
            for_external_use=True,
            financial_facts=FinancialFactsDTO(
                as_of_month="2026-11",
                basis="actual",
                approved_only=False,
                is_publishable=False,
                figures={"cash": "4200000"},
            ),
            caller_permissions=["finance.read", "fundraising.write"],
        )
    )
    assert r3.status == "refused"
    assert "approved actuals" in (r3.refusal_reason or "").lower()
    assert called["llm"] == 0


@pytest.mark.asyncio
async def test_gemini_native_stateless_tool_calling_loop_end_to_end():
    """Verifies Gemini Interactions v1 tool calling: Turn 1 function_call -> ToolManager -> Turn 2 answer."""
    requests_seen: list[dict] = []

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        requests_seen.append(body)
        if len(requests_seen) == 1:
            return httpx.Response(
                200,
                json={
                    "id": "int_turn1",
                    "status": "completed",
                    "steps": [
                        {
                            "type": "function_call",
                            "id": "fc_1",
                            "name": "read_skill_reference",
                            "arguments": {"skill_name": "investor-list", "filename": "scoring.md"},
                        }
                    ],
                    "usage": {"total_tokens": 55},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "int_turn2",
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {"type": "text", "text": "Scored 3 target deep-tech seed VCs using scoring.md."}
                        ],
                    }
                ],
                "usage": {"total_tokens": 45},
            },
        )

    gemini = GeminiProvider(
        api_key="AIza-free-key",
        model="gemini-helium",
        transport=httpx.MockTransport(gemini_handler),
    )
    container = build_agent_container(llm=gemini)

    res = await container.orchestrator.run(
        AgentRunRequest(
            trace_id="t-gemini-tools",
            goal="Build an investor scoring rubric from investor-list",
            character="atlas",
            skill="investor-list",
            caller_permissions=["fundraising.read"],
        )
    )

    assert res.status == "completed"
    assert res.character == "atlas"
    assert res.skill_used == "investor-list"
    assert res.pack_used == "fundraising"
    assert res.tokens_used == 100
    assert res.is_publishable is False
    assert len(res.tool_trace) == 1
    assert res.tool_trace[0].tool_name == "read_skill_reference"
    assert res.tool_trace[0].ok is True
    assert "scoring.md" in res.output

    # Verify stateless Gemini Interactions v1 wire contract on Turn 2
    assert len(requests_seen) == 2
    assert requests_seen[0]["store"] is False
    assert any(t["name"] == "read_skill_reference" for t in requests_seen[0]["tools"])
    turn2_input = requests_seen[1]["input"]
    assert any(step.get("type") == "function_call" and step.get("id") == "fc_1" for step in turn2_input)
    assert any(step.get("type") == "function_result" and step.get("call_id") == "fc_1" for step in turn2_input)


@pytest.mark.asyncio
async def test_orchestrator_pauses_for_hitl_on_external_action_tool():
    class ExternalActionLLM:
        model_name = "mock-llm"
        provider_name = "mock"

        async def complete(self, **kwargs):
            return LLMResult(text="ok", tokens_used=1, model=self.model_name)

        async def complete_with_tools(self, **kwargs):
            return LLMToolTurn(
                text="Ready to send outreach email.",
                tool_calls=[
                    ToolCallRequest(
                        call_id="fc_send",
                        name="propose_send_email",
                        arguments={
                            "recipient_email": "partner@vc.example.com",
                            "subject": "Aerora seed intro",
                            "body": "Hi, sharing our autonomous drone prototype brief.",
                        },
                    )
                ],
                tokens_used=20,
                model=self.model_name,
            )

    container = build_agent_container(llm=ExternalActionLLM())
    res = await container.orchestrator.run(
        AgentRunRequest(
            trace_id="t-hitl",
            goal="Send cold email to partner@vc.example.com",
            character="scout",
            caller_permissions=["sales.write", "fundraising.write"],
        )
    )

    assert res.status == "awaiting_approval"
    assert res.proposed_action is not None
    assert res.proposed_action.tool_name == "propose_send_email"
    assert res.jelly.expression == "alert"
    assert res.is_publishable is False


@pytest.mark.asyncio
async def test_agent_service_http_skills_tools_and_v2_openapi():
    app = create_agent_app(service_token="tok")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://agent") as client:
        skills_resp = await client.get("/v1/skills", headers={"X-Service-Token": "tok"})
        assert skills_resp.status_code == 200
        assert skills_resp.json()["total"] == 70

        tools_resp = await client.get("/v1/tools", headers={"X-Service-Token": "tok"})
        assert tools_resp.status_code == 200
        tool_names = {t["name"] for t in tools_resp.json()["items"]}
        assert {"web_scrape_vc", "get_financial_facts", "read_skill_reference", "propose_send_email"} <= tool_names

    core_app = FastAPI()
    create_default_platform_module().register(core_app)
    paths = set(core_app.openapi()["paths"].keys())
    assert "/api/v2/agents/run" in paths
    assert "/api/v2/agents/skills" in paths
    assert "/api/v2/agents/tools" in paths
    assert "/api/v2/agents/personas" in paths


def test_legacy_get_default_model_uses_free_gemini_key_via_provider_manager(monkeypatch):
    from src.ai_engine.agents.providers import AgentServiceModel, RefusingModel, get_default_model

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert isinstance(get_default_model(), RefusingModel)

    monkeypatch.setenv("GEMINI_API_KEY", "AIza-free-tier-key")
    model = get_default_model()
    assert isinstance(model, AgentServiceModel)
    assert model.provider == "gemini"
    assert model.model == "gemini-helium"
