"""Postiz-style Polymorphic LLMProviderManager.

Mirrors Postiz's ``IntegrationManager`` & ``PaymentProviderManager``:
- Zero provider-specific ``if`` checks anywhere in the manager.
- Automatically discovers every class registered with ``@register_llm_provider``.
- Supports ``HIDDEN_LLM_PROVIDERS`` (env CSV) and ``LLM_PROVIDER`` preference.
"""

from __future__ import annotations

import os
from typing import Any

# Ensure built-in provider plugins are imported & registered on manager load.
from apps.agent_service.providers import (  # noqa: F401
    deterministic_provider,
    gemini_provider,
    grok_provider,
    groq_provider,
    openai_provider,
)
from apps.agent_service.providers.base import (
    LLMProviderAbstract,
    get_registered_llm_providers,
)


class LLMProviderManager:
    """Polymorphic registry and resolver for LLM providers."""

    def is_hidden(self, identifier: str) -> bool:
        raw = os.getenv("HIDDEN_LLM_PROVIDERS", "")
        hidden = {p.strip().lower() for p in raw.split(",") if p.strip()}
        return identifier.lower() in hidden

    def visible_provider_classes(self) -> list[type[LLMProviderAbstract]]:
        return [
            cls for cls in get_registered_llm_providers() if not self.is_hidden(cls.identifier)
        ]

    def get_provider(self, identifier: str) -> LLMProviderAbstract:
        target = identifier.strip().lower()
        for cls in self.visible_provider_classes():
            if cls.identifier == target:
                if not cls.is_configured():
                    raise ValueError(f"LLM provider '{target}' is not configured")
                return cls.from_env()
        raise KeyError(f"LLM provider '{identifier}' not found")

    def resolve_active(self) -> LLMProviderAbstract:
        """Select the highest-priority configured provider (respecting LLM_PROVIDER)."""
        visible = self.visible_provider_classes()
        preference = os.getenv("LLM_PROVIDER", "auto").strip().lower()

        if preference and preference != "auto":
            for cls in visible:
                if cls.identifier == preference and cls.is_configured():
                    return cls.from_env()

        for cls in visible:
            if cls.is_configured():
                return cls.from_env()

        # Guaranteed fallback even if all external providers were hidden
        return deterministic_provider.DeterministicProvider()

    def list_providers(self) -> list[dict[str, Any]]:
        """Return non-secret metadata for all visible providers."""
        active = self.resolve_active()
        out: list[dict[str, Any]] = []
        for cls in self.visible_provider_classes():
            meta = cls.describe_metadata()
            meta["active"] = cls.identifier == active.identifier
            out.append(meta)
        return out

    def describe_active(self) -> dict[str, Any]:
        """Return non-secret status summary for UI & health checks."""
        active = self.resolve_active()
        configured = [
            cls.identifier
            for cls in self.visible_provider_classes()
            if cls.is_configured() and cls.required_env_vars
        ]
        return {
            "provider": active.identifier,
            "display_name": active.display_name,
            "model": active.model_name,
            "free_tier_supported": active.free_tier_supported,
            "configured_providers": configured,
            "has_external_llm": bool(configured),
        }
