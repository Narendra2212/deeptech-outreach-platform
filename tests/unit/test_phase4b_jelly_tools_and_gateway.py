"""Phase 4B TDD suite: Jelly workspace tools, scoped /internal/v1/* gateway, and HITL safety."""

from __future__ import annotations

import pathlib

import httpx
import pytest
from fastapi import FastAPI

from apps.agent_service.characters.registry import CharacterRegistry
from apps.agent_service.fx.container import build_agent_container
from apps.agent_service.ports.llm import LLMResult, LLMToolTurn, ToolCallRequest
from apps.agent_service.tools.platform_tools import HttpPlatformBridge
from packages.contracts.agents import AgentRunRequest
from src.platform.middleware.error_handler import install_platform_middleware
from src.platform.modules.internal.router import router as internal_router


class _ScriptedToolLLM:
    """Deterministic fake LLM that invokes a scripted tool sequence then summarizes."""

    model_name = "fake-jelly-llm"
    provider_name = "fake"

    def __init__(self, calls: list[ToolCallRequest], final_answer: str) -> None:
        self._calls = list(calls)
        self._final_answer = final_answer
        self.turns = 0

    async def complete(self, **kwargs) -> LLMResult:
        return LLMResult(text=self._final_answer, tokens_used=20, model=self.model_name)

    async def complete_with_tools(self, **kwargs) -> LLMToolTurn:
        self.turns += 1
        if self.turns == 1 and self._calls:
            return LLMToolTurn(
                text="",
                tool_calls=self._calls,
                tokens_used=50,
                model=self.model_name,
            )
        return LLMToolTurn(
            text=self._final_answer,
            tool_calls=[],
            tokens_used=40,
            model=self.model_name,
        )


def _build_internal_app() -> FastAPI:
    app = FastAPI()
    install_platform_middleware(app)
    app.include_router(internal_router)
    return app


# ---------------------------------------------------------------------------
# Task 1: Scoped /internal/v1/* workspace, campaigns, CRM & investors gateway
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_internal_gateway_exposes_workspace_campaigns_crm_and_investors_fail_closed(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "jelly-internal-secret")
    app = _build_internal_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Fail closed without service token
        for path in (
            "/internal/v1/workspace/snapshot",
            "/internal/v1/campaigns",
            "/internal/v1/crm/search?q=aerora",
            "/internal/v1/investors/search?q=seed",
        ):
            unauth = await client.get(path)
            assert unauth.status_code == 401, f"{path} must reject missing token"

        # 2. Caller without sales.read cannot search CRM; caller without fundraising.read cannot search investors
        no_perm_headers = {
            "X-Service-Token": "jelly-internal-secret",
            "X-Caller-Actor": "viewer@aerora.in",
            "X-Caller-Permissions": "finance.read",
        }
        assert (await client.get("/internal/v1/crm/search?q=drone", headers=no_perm_headers)).status_code == 403
        assert (await client.get("/internal/v1/investors/search?q=vc", headers=no_perm_headers)).status_code == 403
        assert (await client.get("/internal/v1/campaigns", headers=no_perm_headers)).status_code == 403

        # 3. Authorized caller succeeds with structured JSON
        ok_headers = {
            "X-Service-Token": "jelly-internal-secret",
            "X-Caller-Actor": "founder@aerora.in",
            "X-Caller-Permissions": "sales.read,fundraising.read,finance.read,agents.read",
        }
        snap = await client.get("/internal/v1/workspace/snapshot", headers=ok_headers)
        assert snap.status_code == 200
        body = snap.json()
        assert "mail_readiness" in body
        assert "campaigns" in body
        assert "permissions_applied" in body

        camps = await client.get("/internal/v1/campaigns", headers=ok_headers)
        assert camps.status_code == 200
        assert "items" in camps.json()

        crm = await client.get("/internal/v1/crm/search?q=aerora", headers=ok_headers)
        assert crm.status_code == 200
        assert "accounts" in crm.json() and "contacts" in crm.json()

        inv = await client.get("/internal/v1/investors/search?q=vc", headers=ok_headers)
        assert inv.status_code == 200
        assert "firms" in inv.json() and "people" in inv.json()


# ---------------------------------------------------------------------------
# Task 2: Jelly persona power-up & standalone agent_service HTTP bridge tools
# ---------------------------------------------------------------------------


def test_jelly_persona_has_all_skill_packs_and_workspace_tools() -> None:
    registry = CharacterRegistry()
    jelly = registry.get_spec("jelly")
    for pack in ("cfo", "fundraising", "investor_relations", "investor_research"):
        assert pack in jelly.skill_packs, f"Jelly missing skill pack: {pack}"
    for tool_name in (
        "get_workspace_snapshot",
        "list_campaigns",
        "get_campaign_summary",
        "search_crm",
        "search_investors",
        "get_company_profile",
        "get_financial_facts",
        "web_scrape_vc",
        "check_draft_guardrails",
        "propose_send_email",
    ):
        assert tool_name in jelly.allowed_tools, f"Jelly missing tool: {tool_name}"


@pytest.mark.asyncio
async def test_jelly_runs_workspace_snapshot_tool_over_http_bridge_and_pauses_on_send(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "bridge-secret")
    core_app = _build_internal_app()
    bridge = HttpPlatformBridge(
        base_url="http://core-api",
        service_token="bridge-secret",
        transport=httpx.ASGITransport(app=core_app),
    )

    # 1. Jelly executes get_workspace_snapshot via decoupled HTTP bridge
    llm_read = _ScriptedToolLLM(
        calls=[ToolCallRequest(call_id="c1", name="get_workspace_snapshot", arguments={})],
        final_answer="Workspace is ready: checked campaigns and mail readiness.",
    )
    container = build_agent_container(llm=llm_read, platform_bridge=bridge)
    resp = await container.orchestrator.run(
        AgentRunRequest(
            trace_id="t-jelly-snap",
            goal="Give me a quick workspace briefing",
            character="jelly",
            caller_actor="founder@aerora.in",
            caller_permissions=["sales.read", "fundraising.read", "agents.read"],
        )
    )
    assert resp.status == "completed"
    assert resp.character == "jelly"
    assert any(t.tool_name == "get_workspace_snapshot" and t.ok for t in resp.tool_trace)

    # 2. Jelly attempting propose_send_email MUST pause in awaiting_approval (HITL invariant)
    llm_send = _ScriptedToolLLM(
        calls=[
            ToolCallRequest(
                call_id="c2",
                name="propose_send_email",
                arguments={
                    "recipient_email": "partner@deeptech.vc",
                    "subject": "Aerora Seed Update",
                    "body": "Hi there, sharing our Q1 milestone summary for review.",
                },
            )
        ],
        final_answer="Should not reach here",
    )
    container2 = build_agent_container(llm=llm_send, platform_bridge=bridge)
    resp2 = await container2.orchestrator.run(
        AgentRunRequest(
            trace_id="t-jelly-hitl",
            goal="Send a quick email to partner@deeptech.vc",
            character="jelly",
            caller_actor="founder@aerora.in",
            caller_permissions=["fundraising.write", "fundraising.read"],
        )
    )
    assert resp2.status == "awaiting_approval"
    assert resp2.proposed_action is not None
    assert resp2.proposed_action.tool_name == "propose_send_email"


# ---------------------------------------------------------------------------
# Task 3 & 4: Frontend Jelly Drawer & Campaign UX contract checks
# ---------------------------------------------------------------------------


def test_frontend_jelly_drawer_and_campaigns_ux_controls_present() -> None:
    drawer = pathlib.Path("frontend/src/features/jelly/ui/JellyChatDrawer.tsx")
    assert drawer.exists(), "Missing interactive JellyChatDrawer.tsx"
    drawer_text = drawer.read_text(encoding="utf-8")
    assert "/api/v2/agents/run" in drawer_text
    assert "awaiting_approval" in drawer_text

    jelly_ctx = pathlib.Path("frontend/src/lib/jelly.tsx").read_text(encoding="utf-8")
    assert "setPageContext" in jelly_ctx
    assert "JellyChatDrawer" in jelly_ctx

    camp_text = pathlib.Path("frontend/src/features/growth/CampaignsPage.tsx").read_text(encoding="utf-8")
    assert "/api/v2/campaigns/ready" in camp_text, "CampaignsPage must display live mail channel readiness"
    assert "/resume" in camp_text or "'resume'" in camp_text, "CampaignsPage must expose Resume for paused campaigns"
    assert "/test" in camp_text, "CampaignsPage Email Inspector must expose Send Test to Me"
    assert "ambiguous" in camp_text, "CampaignsPage must handle ambiguous send status visibly"
    assert "/api/v2/sending-modes/" in camp_text, "CampaignsPage Sending modes tab must be editable"
