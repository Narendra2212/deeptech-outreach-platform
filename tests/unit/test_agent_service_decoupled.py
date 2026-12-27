"""Tests verifying apps/agent_service is 100% decoupled from Postgres/ORM and enforces guardrails."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from apps.agent_service.fx.container import build_agent_container
from apps.agent_service.main import create_agent_app
from apps.agent_service.ports.llm import LLMResult


class _HallucinatingLLM:
    model_name = "test-bad-llm"

    async def complete(self, *, system_prompt: str, user_prompt: str, max_tokens: int = 800, temperature: float = 0.2) -> LLMResult:
        return LLMResult(
            text="Hi {{first_name}}, our existing clients saw massive cost savings! See https://fake.example.com",
            tokens_used=120,
            model=self.model_name,
        )


def test_agent_service_has_zero_sqlalchemy_or_backend_orm_imports():
    root = Path(__file__).resolve().parents[2] / "apps" / "agent_service"
    for py_file in root.rglob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert "sqlalchemy" not in src, f"Forbidden SQLAlchemy import in {py_file}"
        assert "from src." not in src, f"Forbidden core backend import in {py_file}"
        assert "import src." not in src, f"Forbidden core backend import in {py_file}"


@pytest.mark.asyncio
async def test_agent_service_auth_and_characters():
    app = create_agent_app(service_token="secret-svc-token")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://agent") as client:
        # Health is public
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json()["service"] == "agent-service"

        # Missing token rejected
        denied = await client.get("/v1/characters")
        assert denied.status_code == 401

        # Valid token succeeds
        ok = await client.get("/v1/characters", headers={"X-Service-Token": "secret-svc-token"})
        assert ok.status_code == 200
        ids = {c["id"] for c in ok.json()}
        assert {"jelly", "scout", "ledger", "atlas"} <= ids


@pytest.mark.asyncio
async def test_agent_service_guardrails_flag_hallucinations_and_placeholders():
    container = build_agent_container(llm=_HallucinatingLLM())
    app = create_agent_app(container=container, service_token="tok")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://agent") as client:
        resp = await client.post(
            "/v1/outreach/draft",
            headers={"X-Service-Token": "tok"},
            json={
                "trace_id": "trace-1",
                "campaign_id": 42,
                "character": "scout",
                "brief": {
                    "topic": "Industrial inspection drones",
                    "ask": "15-min technical review",
                    "sender_name": "Rudresh",
                    "audience": "customers",
                    "steps_count": 1,
                },
                "prospects": [
                    {
                        "recipient_id": 10,
                        "full_name": "Ananya Rao",
                        "organization": "Apex Infra",
                        "email": "ananya@apexinfra.in",
                    }
                ],
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        draft = body["drafts"][0]
        assert draft["passed_guardrails"] is False
        rules = {i["rule"] for i in draft["issues"]}
        assert {"untrue_claims", "placeholder_leak", "unverified_link"} <= rules
        assert body["jelly"]["expression"] == "alert"


class _FakeWebFetcher:
    async def search_urls(self, query: str, *, max_results: int) -> list[str]:
        return ["https://deeptechfund.example.org"]

    async def fetch_html(self, url: str) -> tuple[str, str]:
        return (
            url,
            """
            <html>
              <head>
                <title>DeepTech Fund | Early-Stage Aerospace & Robotics VC</title>
                <meta name="description" content="We back seed-stage autonomous drone, robotics, and aerospace founders across India." />
              </head>
              <body>
                <p>Send your technical pitch deck to pitch@deeptechfund.example.org or careers@deeptechfund.example.org.</p>
              </body>
            </html>
            """,
        )


@pytest.mark.asyncio
async def test_agent_service_web_scraper_extracts_vc_and_blocks_ssrf():
    container = build_agent_container(fetcher=_FakeWebFetcher())
    app = create_agent_app(container=container, service_token="tok")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://agent") as client:
        resp = await client.post(
            "/v1/outreach/discover",
            headers={"X-Service-Token": "tok"},
            json={
                "trace_id": "trace-scrape-1",
                "query": "DeepTech drone seed VC",
                "audience": "investors",
                "geography": "India",
                "max_results": 5,
                "seed_urls": ["http://127.0.0.1:8000/admin", "http://169.254.169.254/latest/meta-data"],
                "character": "atlas",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        # Private/loopback SSRF URLs blocked
        assert len(body["skipped_sites"]) == 2
        assert all("SSRF" in s["reason"] for s in body["skipped_sites"])
        # Public VC site scraped, careers@ filtered out, pitch@ selected, thesis fact grounded
        assert len(body["prospects"]) == 1
        vc = body["prospects"][0]
        assert vc["organization"] == "DeepTech Fund"
        assert vc["email"] == "pitch@deeptechfund.example.org"
        assert "autonomous drone" in vc["note"].lower()
        assert body["jelly"]["expression"] == "excited"


@pytest.mark.asyncio
async def test_gemini_adapter_calls_interactions_v1_and_parses_steps():
    import json
    from apps.agent_service.providers.llm_adapters import GeminiAdapter

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("x-goog-api-key")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "int_123",
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {"type": "text", "text": "Hi Maya,\n\nWould you be open to a 15-min call?"},
                        ],
                    }
                ],
                "usage": {
                    "total_input_tokens": 42,
                    "total_output_tokens": 18,
                },
            },
        )

    adapter = GeminiAdapter(
        api_key="AIza-free-test-key",
        model="gemini-helium",
        transport=httpx.MockTransport(handler),
    )
    result = await adapter.complete(
        system_prompt="Write concise honest outreach.",
        user_prompt="Write step 1/1 email to Maya at DeepTech Fund.",
        max_tokens=600,
        temperature=0.3,
    )

    assert captured["url"] == "https://generativelanguage.googleapis.com/v1/interactions"
    assert captured["api_key"] == "AIza-free-test-key"
    body = captured["body"]
    assert isinstance(body, dict)
    assert body["model"] == "gemini-helium"
    assert body["system_instruction"] == "Write concise honest outreach."
    assert body["store"] is False
    assert body["generation_config"] == {"max_output_tokens": 600}
    assert "temperature" not in body["generation_config"]
    assert result.text.startswith("Hi Maya,")
    assert result.tokens_used == 60
    assert result.model == "gemini-helium"


def test_build_default_llm_provider_prefers_free_gemini_key_and_respects_override(monkeypatch):
    from apps.agent_service.providers.llm_adapters import (
        DeterministicTemplateAdapter,
        GeminiAdapter,
        OpenAIAdapter,
        build_default_llm_provider,
    )

    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert isinstance(build_default_llm_provider(), DeterministicTemplateAdapter)

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert isinstance(build_default_llm_provider(), OpenAIAdapter)

    monkeypatch.setenv("GEMINI_API_KEY", "AIza-free-key")
    provider = build_default_llm_provider()
    assert isinstance(provider, GeminiAdapter)
    assert provider.model_name == "gemini-helium"

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    assert isinstance(build_default_llm_provider(), OpenAIAdapter)

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    lite_provider = build_default_llm_provider()
    assert isinstance(lite_provider, GeminiAdapter)
    assert lite_provider.model_name == "gemini-3.5-flash-lite"
