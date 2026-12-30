"""xAI Grok LLM provider plugin (OpenAI-compatible API)."""

from __future__ import annotations

import os

import httpx

from apps.agent_service.providers.base import register_llm_provider
from apps.agent_service.providers.openai_provider import OpenAIProvider

DEFAULT_GROK_MODEL = "grok-3-mini"
DEFAULT_GROK_BASE_URL = "https://api.x.ai/v1"


@register_llm_provider
class GrokProvider(OpenAIProvider):
    """xAI Grok chat completions endpoint (`https://api.x.ai/v1`)."""

    identifier = "grok"
    display_name = "xAI Grok"
    default_model = DEFAULT_GROK_MODEL
    free_tier_supported = False
    priority = 15
    required_env_vars = ("XAI_API_KEY",)
    docs_url = "https://console.x.ai"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_GROK_MODEL,
        base_url: str = DEFAULT_GROK_BASE_URL,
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
        return bool(os.getenv("XAI_API_KEY", "").strip())

    @classmethod
    def from_env(cls) -> GrokProvider:
        return cls(
            api_key=os.getenv("XAI_API_KEY", "").strip(),
            model=os.getenv("XAI_MODEL", cls.default_model),
            base_url=os.getenv("XAI_BASE_URL", DEFAULT_GROK_BASE_URL),
        )
