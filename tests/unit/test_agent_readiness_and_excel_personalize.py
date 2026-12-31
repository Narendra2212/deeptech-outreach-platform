"""TDD suite: dynamic agent client, DB->agent credential sync, readiness diagnostics & deploy.sh."""

from __future__ import annotations

import os
import pathlib

import httpx
import pytest

from apps.agent_service.main import create_agent_app
from src.platform.clients.agent_client import HttpAgentServiceClient
from src.platform.errors import ExternalServiceError
from src.platform.fx.container import build_platform_container


@pytest.mark.asyncio
async def test_dynamic_agent_client_picks_up_agent_service_url_after_startup(monkeypatch) -> None:
    monkeypatch.delenv("AGENT_SERVICE_URL", raising=False)
    monkeypatch.delenv("AGENT_SERVICE_TOKEN", raising=False)

    container = build_platform_container()
    with pytest.raises(ExternalServiceError, match="AGENT_SERVICE_URL"):
        await container.agent_client.list_characters()

    # Once AGENT_SERVICE_URL is present in env, dynamic client resolves without restart
    monkeypatch.setenv("AGENT_SERVICE_URL", "http://agent-service:8100")
    assert getattr(container.agent_client, "configured_url", None) == "http://agent-service:8100"


@pytest.mark.asyncio
async def test_credentials_sync_pushes_llm_and_search_keys_to_agent_service(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", "sync-secret-123")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("SERPAPI_KEY", raising=False)

    agent_app = create_agent_app(service_token="sync-secret-123")
    client = HttpAgentServiceClient(
        base_url="http://agent-service",
        service_token="sync-secret-123",
        transport=httpx.ASGITransport(app=agent_app),
    )

    try:
        synced = await client.sync_credentials(
            {
                "GEMINI_API_KEY": "AIza-fake-test-key",
                "SERPAPI_KEY": "serp-fake-test-key",
                "UNRELATED_SECRET": "must-be-ignored",
            }
        )
        assert synced["applied"] == ["GEMINI_API_KEY", "SERPAPI_KEY"]
        assert os.environ.get("GEMINI_API_KEY") == "AIza-fake-test-key"
        assert os.environ.get("SERPAPI_KEY") == "serp-fake-test-key"
        assert "UNRELATED_SECRET" not in os.environ
    finally:
        os.environ.pop("GEMINI_API_KEY", None)
        os.environ.pop("SERPAPI_KEY", None)


def test_deploy_sh_writes_agent_service_llm_search_and_smtp_env_vars() -> None:
    text = pathlib.Path("infra/aws/templates/deploy.sh").read_text(encoding="utf-8")
    for var in (
        "AGENT_SERVICE_URL=",
        "AGENT_SERVICE_TOKEN=",
        "GEMINI_API_KEY=",
        "GROQ_API_KEY=",
        "XAI_API_KEY=",
        "TAVILY_API_KEY=",
        "SMTP_HOST=",
    ):
        assert var in text, f"deploy.sh must write {var} into EC2 .env"


def test_campaign_readiness_schema_exposes_ai_and_search_warnings() -> None:
    from src.platform.modules.campaigns.schemas import CampaignReadinessResponse

    fields = set(CampaignReadinessResponse.model_fields.keys())
    for name in (
        "agent_service_configured",
        "agent_service_reachable",
        "ai_ready",
        "ai_provider",
        "ai_warning",
        "search_ready",
        "search_providers",
        "search_warning",
    ):
        assert name in fields, f"CampaignReadinessResponse missing {name}"


def test_frontend_campaigns_shows_missing_token_toasts_and_auto_personalizes_excel() -> None:
    camp = pathlib.Path("frontend/src/features/growth/CampaignsPage.tsx").read_text(encoding="utf-8")
    assert "ai_warning" in camp, "CampaignsPage must surface ai_warning from /api/v2/campaigns/ready"
    assert "search_warning" in camp, "CampaignsPage must surface search_warning (SerpAPI/Tavily)"
    assert "deterministic-template-v1" in camp, "CampaignsPage must warn when AI fell back to template mode"
