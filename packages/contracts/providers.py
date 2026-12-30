"""Zero-DB shared LLM provider metadata contracts used by Core API and Agent Service.

Core services use this declarative catalog for Settings readiness and non-secret
status reporting without ever importing ``apps.agent_service`` internals.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any


@dataclass(frozen=True, slots=True)
class LLMProviderSpec:
    identifier: str
    display_name: str
    required_env_vars: tuple[str, ...]
    model_env_var: str | None
    default_model: str
    priority: int
    free_tier_supported: bool = False


LLM_PROVIDER_SPECS: tuple[LLMProviderSpec, ...] = (
    LLMProviderSpec(
        identifier="gemini",
        display_name="Google Gemini",
        required_env_vars=("GEMINI_API_KEY",),
        model_env_var="GEMINI_MODEL",
        default_model="gemini-helium",
        priority=10,
        free_tier_supported=True,
    ),
    LLMProviderSpec(
        identifier="groq",
        display_name="Groq (Llama 3.3)",
        required_env_vars=("GROQ_API_KEY",),
        model_env_var="GROQ_MODEL",
        default_model="llama-3.3-70b-versatile",
        priority=15,
        free_tier_supported=True,
    ),
    LLMProviderSpec(
        identifier="grok",
        display_name="xAI Grok",
        required_env_vars=("XAI_API_KEY",),
        model_env_var="XAI_MODEL",
        default_model="grok-3-mini",
        priority=18,
        free_tier_supported=False,
    ),
    LLMProviderSpec(
        identifier="openai",
        display_name="OpenAI",
        required_env_vars=("OPENAI_API_KEY",),
        model_env_var="OPENAI_MODEL",
        default_model="gpt-4o-mini",
        priority=20,
        free_tier_supported=False,
    ),
    LLMProviderSpec(
        identifier="deterministic",
        display_name="Deterministic Fallback",
        required_env_vars=(),
        model_env_var=None,
        default_model="deterministic-template-v1",
        priority=999,
        free_tier_supported=True,
    ),
)


def _hidden_ids() -> set[str]:
    raw = os.getenv("HIDDEN_LLM_PROVIDERS", "")
    return {item.strip().lower() for item in raw.split(",") if item.strip()}


def visible_llm_specs() -> list[LLMProviderSpec]:
    hidden = _hidden_ids()
    return [s for s in LLM_PROVIDER_SPECS if s.identifier not in hidden]


def visible_llm_secret_groups() -> list[tuple[str, ...]]:
    return [s.required_env_vars for s in visible_llm_specs() if s.required_env_vars]


def _is_spec_configured(spec: LLMProviderSpec) -> bool:
    if not spec.required_env_vars:
        return True
    return all(bool(os.getenv(k, "").strip()) for k in spec.required_env_vars)


def _model_for_spec(spec: LLMProviderSpec) -> str:
    if spec.model_env_var:
        val = os.getenv(spec.model_env_var, "").strip()
        if val:
            return val
    return spec.default_model


def resolve_active_llm_spec() -> LLMProviderSpec:
    specs = visible_llm_specs()
    preferred = os.getenv("LLM_PROVIDER", "").strip().lower()
    if preferred and preferred != "auto":
        for s in specs:
            if s.identifier == preferred and _is_spec_configured(s):
                return s
    for s in sorted(specs, key=lambda item: item.priority):
        if _is_spec_configured(s):
            return s
    return LLM_PROVIDER_SPECS[-1]


def describe_active_llm_from_env() -> dict[str, Any]:
    active = resolve_active_llm_spec()
    return {
        "provider": active.identifier,
        "display_name": active.display_name,
        "model": _model_for_spec(active),
        "free_tier_supported": active.free_tier_supported,
        "has_external_llm": bool(active.required_env_vars),
    }


def list_llm_providers_from_env() -> list[dict[str, Any]]:
    active = resolve_active_llm_spec()
    return [
        {
            "identifier": s.identifier,
            "display_name": s.display_name,
            "model": _model_for_spec(s),
            "configured": _is_spec_configured(s),
            "active": s.identifier == active.identifier,
            "free_tier_supported": s.free_tier_supported,
            "required_env_vars": list(s.required_env_vars),
        }
        for s in sorted(visible_llm_specs(), key=lambda item: item.priority)
    ]
