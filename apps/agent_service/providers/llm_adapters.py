"""Backwards-compatible facade over the Postiz-style LLMProviderManager & provider plugins."""

from __future__ import annotations

from typing import Any

from apps.agent_service.ports.llm import LLMProviderPort, LLMResult, LLMToolTurn
from apps.agent_service.providers.base import (
    LLMProviderAbstract,
    ProviderAuthError,
    ProviderBadBodyError,
    ProviderFailure,
    ProviderRateLimitError,
    register_llm_provider,
)
from apps.agent_service.providers.deterministic_provider import DeterministicProvider
from apps.agent_service.providers.gemini_provider import (
    DEFAULT_GEMINI_BASE_URL,
    DEFAULT_GEMINI_MODEL,
    GeminiProvider,
)
from apps.agent_service.providers.manager import LLMProviderManager
from apps.agent_service.providers.openai_provider import (
    DEFAULT_OPENAI_BASE_URL,
    DEFAULT_OPENAI_MODEL,
    OpenAIProvider,
)

# Aliases kept for backwards compatibility with existing callers/tests
GeminiAdapter = GeminiProvider
OpenAIAdapter = OpenAIProvider
DeterministicTemplateAdapter = DeterministicProvider

_default_manager = LLMProviderManager()


def build_default_llm_provider() -> LLMProviderAbstract:
    """Resolve the active LLM provider polymorphically via :class:`LLMProviderManager`."""
    return _default_manager.resolve_active()


def describe_active_llm() -> dict[str, Any]:
    """Return non-secret active LLM metadata via :class:`LLMProviderManager`."""
    return _default_manager.describe_active()


class DynamicEnvLLMProvider:
    """Runtime-resolving proxy delegating to :class:`LLMProviderManager` on every call.

    Ensures credentials saved in the Settings UI take effect immediately without restart.
    """

    def __init__(self, manager: LLMProviderManager | None = None) -> None:
        self._manager = manager or LLMProviderManager()

    @property
    def provider_name(self) -> str:
        return self._manager.resolve_active().identifier

    @property
    def model_name(self) -> str:
        return self._manager.resolve_active().model_name

    async def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 800,
        temperature: float = 0.2,
    ) -> LLMResult:
        adapter: LLMProviderPort = self._manager.resolve_active()
        return await adapter.complete(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
        )

    async def complete_with_tools(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int = 1200,
    ) -> LLMToolTurn:
        adapter: LLMProviderPort = self._manager.resolve_active()
        return await adapter.complete_with_tools(
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
        )


__all__ = [
    "DEFAULT_GEMINI_BASE_URL",
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_OPENAI_BASE_URL",
    "DEFAULT_OPENAI_MODEL",
    "DeterministicProvider",
    "DeterministicTemplateAdapter",
    "DynamicEnvLLMProvider",
    "GeminiAdapter",
    "GeminiProvider",
    "LLMProviderAbstract",
    "LLMProviderManager",
    "OpenAIAdapter",
    "OpenAIProvider",
    "ProviderAuthError",
    "ProviderBadBodyError",
    "ProviderFailure",
    "ProviderRateLimitError",
    "build_default_llm_provider",
    "describe_active_llm",
    "register_llm_provider",
]
