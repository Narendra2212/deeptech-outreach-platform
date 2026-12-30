"""Tests for Postiz-inspired backend patterns:
- Polymorphic LLMProviderManager & MailChannelManager (zero provider-specific `if` in generic code)
- Abstract Provider retry & bounded error truncation (SocialAbstract pattern)
- Declarative PoliciesGuard (`require_policy`) & PlatformModule composition
- Non-throwing `safe_fetch_replies` external sync contract
"""

from __future__ import annotations

import pathlib

import httpx
import pytest
from fastapi import FastAPI

from apps.agent_service.main import create_agent_app
from apps.agent_service.providers.base import ProviderAuthError, truncate_error
from apps.agent_service.providers.gemini_provider import GeminiProvider
from apps.agent_service.providers.manager import LLMProviderManager
from src.platform.core.module import create_default_platform_module
from src.platform.errors import ForbiddenError
from src.platform.guardrails.pipeline import ActorContext
from src.platform.providers.mail.base import InboundReplyRecord, MailChannelAbstract, MailSendReceipt
from src.platform.providers.mail.manager import MailChannelManager
from src.platform.security.policies import Action, Section, require_policy


def test_managers_have_zero_provider_specific_hardcoding():
    """Postiz CLAUDE.md invariant: generic manager files never branch on provider names."""
    llm_mgr_src = pathlib.Path("apps/agent_service/providers/manager.py").read_text(encoding="utf-8")
    mail_mgr_src = pathlib.Path("src/platform/providers/mail/manager.py").read_text(encoding="utf-8")
    assert '"gemini"' not in llm_mgr_src and "'gemini'" not in llm_mgr_src
    assert '"openai"' not in llm_mgr_src and "'openai'" not in llm_mgr_src
    assert '"gmail"' not in mail_mgr_src and "'gmail'" not in mail_mgr_src


def test_llm_provider_manager_supports_hidden_providers_and_inventory(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-free-key")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-paid-key")
    monkeypatch.delenv("HIDDEN_LLM_PROVIDERS", raising=False)

    mgr = LLMProviderManager()
    assert mgr.resolve_active().identifier == "gemini"
    names = [p["identifier"] for p in mgr.list_providers()]
    assert names == ["gemini", "groq", "grok", "openai", "deterministic"]

    # Postiz HIDDEN_PROVIDERS pattern: hiding gemini seamlessly promotes openai
    monkeypatch.setenv("HIDDEN_LLM_PROVIDERS", "gemini")
    assert mgr.resolve_active().identifier == "openai"
    assert "gemini" not in [p["identifier"] for p in mgr.list_providers()]


@pytest.mark.asyncio
async def test_abstract_provider_retries_5xx_and_fails_fast_on_401():
    attempts = {"count": 0}

    def flaky_handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, text="upstream temporarily unavailable")
        return httpx.Response(200, json={"output_text": "Recovered cleanly", "usage": {"total_tokens": 12}})

    gemini = GeminiProvider(
        api_key="AIza-test",
        max_retries=2,
        transport=httpx.MockTransport(flaky_handler),
    )
    res = await gemini.complete(system_prompt="sys", user_prompt="hello")
    assert attempts["count"] == 2
    assert res.text == "Recovered cleanly"
    assert res.tokens_used == 12

    auth_attempts = {"count": 0}

    def auth_fail_handler(request: httpx.Request) -> httpx.Response:
        auth_attempts["count"] += 1
        return httpx.Response(401, text="X" * 5000)

    bad_gemini = GeminiProvider(
        api_key="AIza-invalid",
        max_retries=2,
        transport=httpx.MockTransport(auth_fail_handler),
    )
    with pytest.raises(ProviderAuthError) as exc_info:
        await bad_gemini.complete(system_prompt="sys", user_prompt="hello")
    assert auth_attempts["count"] == 1  # No retry on 401
    assert "truncated" in exc_info.value.body  # Bounded error payload (Postiz SocialAbstract)
    assert len(truncate_error("A" * 5000, limit=100)) < 140


@pytest.mark.asyncio
async def test_agent_service_exposes_polymorphic_providers_endpoint(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-free-key")
    monkeypatch.delenv("HIDDEN_LLM_PROVIDERS", raising=False)
    app = create_agent_app(service_token="tok")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://agent") as client:
        resp = await client.get("/v1/providers", headers={"X-Service-Token": "tok"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["active"]["provider"] == "gemini"
        assert body["active"]["free_tier_supported"] is True
        assert any(p["identifier"] == "gemini" and p["active"] is True for p in body["providers"])


@pytest.mark.asyncio
async def test_mail_channel_manager_and_non_throwing_safe_sync(monkeypatch):
    monkeypatch.delenv("HIDDEN_MAIL_CHANNELS", raising=False)
    monkeypatch.delenv("DEFAULT_MAIL_CHANNEL", raising=False)

    mgr = MailChannelManager()
    ids = [c["identifier"] for c in mgr.list_channels()]
    assert "gmail" in ids and "gmail_dry_run" in ids
    assert mgr.resolve_default(prefer_live=True).identifier == "gmail"

    monkeypatch.setenv("HIDDEN_MAIL_CHANNELS", "gmail,smtp")
    assert mgr.resolve_default(prefer_live=True).identifier == "gmail_dry_run"

    class BrokenChannel(MailChannelAbstract):
        identifier = "broken_test"
        display_name = "Broken"

        @classmethod
        def is_configured(cls) -> bool:
            return True

        async def send(self, *, recipient: str, subject: str, body_text: str, thread_id: str | None = None) -> MailSendReceipt:
            raise RuntimeError("boom")

        async def fetch_replies(self, threads: set[str], *, days: int = 30) -> list[InboundReplyRecord]:
            raise RuntimeError("gmail api 502 timeout")

    replies, err = await BrokenChannel().safe_fetch_replies({"thr-1"})
    assert replies == []
    assert err == "gmail api 502 timeout"


def test_policies_guard_enforces_permissions_and_blocks_agents_from_approvals():
    approve_guard = require_policy(Action.APPROVE, Section.CAMPAIGNS, allow_agent=False)
    read_guard = require_policy(Action.READ, Section.CAMPAIGNS)

    human_approver = ActorContext(
        actor_id="founder",
        kind="human",
        permissions=frozenset({"sales.read", "sales.write", "sales.approve"}),
    )
    assert approve_guard(human_approver) is human_approver

    human_writer_only = ActorContext(
        actor_id="writer",
        kind="human",
        permissions=frozenset({"sales.read", "sales.write"}),
    )
    with pytest.raises(ForbiddenError):
        approve_guard(human_writer_only)

    ai_agent = ActorContext(
        actor_id="founder",
        kind="agent",
        agent_id="jelly-1",
        permissions=frozenset({"sales.read", "sales.write", "sales.approve"}),
    )
    with pytest.raises(ForbiddenError):
        approve_guard(ai_agent)

    no_perms_user = ActorContext(actor_id="guest", kind="human", permissions=frozenset())
    with pytest.raises(ForbiddenError):
        read_guard(no_perms_user)


def test_platform_module_declarative_registration():
    app = FastAPI()
    module = create_default_platform_module()
    container = module.register(app)
    assert app.state.platform_container is container
    openapi_paths = set(app.openapi()["paths"].keys())
    assert "/api/v2/campaigns" in openapi_paths
    assert "/api/v2/channels" in openapi_paths
