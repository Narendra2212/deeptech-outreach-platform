"""Google Gemini Interactions API provider plugin (supports free-tier AI Studio keys)."""

from __future__ import annotations

import os
from typing import Any

import httpx

from apps.agent_service.ports.llm import LLMResult
from apps.agent_service.providers.base import (
    LLMProviderAbstract,
    ProviderBadBodyError,
    register_llm_provider,
)

DEFAULT_GEMINI_MODEL = "gemini-helium"
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1"


def _extract_gemini_text(data: dict[str, Any]) -> str:
    """Extract final assistant text from a Gemini Interactions API response."""
    direct = data.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()

    steps = data.get("steps")
    if isinstance(steps, list):
        trailing_texts: list[str] = []
        for step in reversed(steps):
            if not isinstance(step, dict):
                continue
            step_type = str(step.get("type", "")).lower()
            if step_type in ("model_output", "model", ""):
                parts = step.get("content") or step.get("parts") or []
                step_chunks: list[str] = []
                for part in parts:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        if part.get("type") in (None, "text"):
                            step_chunks.append(part["text"])
                if step_chunks:
                    trailing_texts.append("".join(step_chunks))
            elif trailing_texts:
                break
        if trailing_texts:
            return "\n".join(reversed(trailing_texts)).strip()

    outputs = data.get("outputs")
    if isinstance(outputs, list):
        chunks = [
            item["text"]
            for item in outputs
            if isinstance(item, dict)
            and isinstance(item.get("text"), str)
            and item.get("type") in (None, "text")
        ]
        if chunks:
            return "\n".join(chunks).strip()

    raise ProviderBadBodyError("gemini", "Gemini Interactions response contained no text output")


def _extract_gemini_tokens(data: dict[str, Any]) -> int:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return 0
    if usage.get("total_tokens") is not None:
        return int(usage["total_tokens"])
    in_tok = int(usage.get("total_input_tokens") or usage.get("input_tokens") or 0)
    out_tok = int(usage.get("total_output_tokens") or usage.get("output_tokens") or 0)
    return in_tok + out_tok


def _read_gemini_key() -> str:
    return (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_GEMINI_API_KEY") or "").strip()


@register_llm_provider
class GeminiProvider(LLMProviderAbstract):
    """Concrete provider for Google Gemini Interactions v1 API (free tier supported)."""

    identifier = "gemini"
    display_name = "Google Gemini (Free Tier Supported)"
    default_model = DEFAULT_GEMINI_MODEL
    free_tier_supported = True
    priority = 10
    required_env_vars = ("GEMINI_API_KEY",)
    docs_url = "https://aistudio.google.com/apikey"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_GEMINI_MODEL,
        base_url: str = DEFAULT_GEMINI_BASE_URL,
        timeout_s: float = 30.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            model=model,
            timeout_s=timeout_s,
            max_retries=max_retries,
            transport=transport,
        )
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")

    @classmethod
    def is_configured(cls) -> bool:
        return bool(_read_gemini_key())

    @classmethod
    def from_env(cls) -> GeminiProvider:
        return cls(
            api_key=_read_gemini_key(),
            model=os.getenv("GEMINI_MODEL", cls.default_model),
            base_url=os.getenv("GEMINI_BASE_URL", DEFAULT_GEMINI_BASE_URL),
        )

    async def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 800,
        temperature: float = 0.2,
    ) -> LLMResult:
        # Gemini 4 / Helium Interactions API omits deprecated sampling parameters.
        del temperature
        payload: dict[str, Any] = {
            "model": self._model,
            "input": user_prompt,
            "store": False,
            "generation_config": {
                "max_output_tokens": max_tokens,
            },
        }
        if system_prompt.strip():
            payload["system_instruction"] = system_prompt

        data = await self._post_json_with_retry(
            f"{self._base_url}/interactions",
            headers={
                "x-goog-api-key": self._api_key,
                "Content-Type": "application/json",
            },
            payload=payload,
        )
        return LLMResult(
            text=_extract_gemini_text(data),
            tokens_used=_extract_gemini_tokens(data),
            model=self._model,
        )
