"""Groq Cloud LLM provider plugin (OpenAI-compatible, fast free tier)."""

from __future__ import annotations

import os

import httpx

from apps.agent_service.providers.base import register_llm_provider
from apps.agent_service.providers.openai_provider import OpenAIProvider

DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"
DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"


@register_llm_provider
class GroqProvider(OpenAIProvider):
    """Groq Cloud inference endpoint (free tier, OpenAI-compatible API)."""

    identifier = "groq"
    display_name = "Groq Cloud (Free Tier)"
    default_model = DEFAULT_GROQ_MODEL
    free_tier_supported = True
    priority = 12
    required_env_vars = ("GROQ_API_KEY",)
    docs_url = "https://console.groq.com/keys"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_GROQ_MODEL,
        base_url: str = DEFAULT_GROQ_BASE_URL,
        timeout_s: float = 30.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            api_key=api_key,
            model=model,
            base_url=base_url,
            timeout_s=timeout_s,
            max_retries=max_retries,
            transport=transport,
        )

    @classmethod
    def is_configured(cls) -> bool:
        return bool(os.getenv("GROQ_API_KEY", "").strip())

    @classmethod
    def from_env(cls) -> GroqProvider:
        return cls(
            api_key=os.getenv("GROQ_API_KEY", "").strip(),
            model=os.getenv("GROQ_MODEL", cls.default_model),
            base_url=os.getenv("GROQ_BASE_URL", DEFAULT_GROQ_BASE_URL),
        )
