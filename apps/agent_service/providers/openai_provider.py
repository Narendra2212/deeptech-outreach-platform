"""OpenAI Chat Completions provider plugin."""

from __future__ import annotations

import json
import os
from typing import Any

import httpx

from apps.agent_service.ports.llm import LLMResult, LLMToolTurn, ToolCallRequest
from apps.agent_service.providers.base import (
    LLMProviderAbstract,
    ProviderBadBodyError,
    register_llm_provider,
)

DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"


@register_llm_provider
class OpenAIProvider(LLMProviderAbstract):
    """Concrete provider for OpenAI-compatible chat completions endpoints."""

    identifier = "openai"
    display_name = "OpenAI Chat Completions"
    default_model = DEFAULT_OPENAI_MODEL
    free_tier_supported = False
    priority = 20
    required_env_vars = ("OPENAI_API_KEY",)
    docs_url = "https://platform.openai.com/api-keys"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_OPENAI_MODEL,
        base_url: str = DEFAULT_OPENAI_BASE_URL,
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
        return bool(os.getenv("OPENAI_API_KEY", "").strip())

    @classmethod
    def from_env(cls) -> OpenAIProvider:
        return cls(
            api_key=os.getenv("OPENAI_API_KEY", "").strip(),
            model=os.getenv("OPENAI_MODEL", cls.default_model),
            base_url=os.getenv("OPENAI_BASE_URL", DEFAULT_OPENAI_BASE_URL),
        )

    async def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 800,
        temperature: float = 0.2,
    ) -> LLMResult:
        payload: dict[str, Any] = {
            "model": self._model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        data = await self._post_json_with_retry(
            f"{self._base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self._api_key}"},
            payload=payload,
        )
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0].get("message", {}).get("content"), str):
            raise ProviderBadBodyError("openai", "OpenAI response contained no message content")
        text = choices[0]["message"]["content"].strip()
        tokens = int(data.get("usage", {}).get("total_tokens", 0))
        return LLMResult(text=text, tokens_used=tokens, model=self._model)

    async def complete_with_tools(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int = 1200,
    ) -> LLMToolTurn:
        oai_messages: list[dict[str, Any]] = []
        if system_prompt.strip():
            oai_messages.append({"role": "system", "content": system_prompt})
        for msg in messages:
            role = msg.get("role", "user")
            if role == "tool":
                oai_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(msg.get("call_id", "")),
                        "content": str(msg.get("content", "")),
                    }
                )
            elif role == "assistant" and msg.get("tool_calls"):
                oai_messages.append(
                    {
                        "role": "assistant",
                        "content": msg.get("content") or "",
                        "tool_calls": [
                            {
                                "id": tc["call_id"],
                                "type": "function",
                                "function": {
                                    "name": tc["name"],
                                    "arguments": json.dumps(tc.get("arguments") or {}),
                                },
                            }
                            for tc in msg["tool_calls"]
                        ],
                    }
                )
            else:
                oai_messages.append({"role": role, "content": str(msg.get("content", ""))})

        payload: dict[str, Any] = {
            "model": self._model,
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "messages": oai_messages,
        }
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
            payload["tool_choice"] = "auto"

        data = await self._post_json_with_retry(
            f"{self._base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self._api_key}"},
            payload=payload,
        )
        choices = data.get("choices") or []
        if not choices:
            raise ProviderBadBodyError("openai", "OpenAI tool turn returned no choices")
        message = choices[0].get("message") or {}
        raw_calls = message.get("tool_calls") or []
        calls: list[ToolCallRequest] = []
        for idx, tc in enumerate(raw_calls):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                parsed_args = {}
            calls.append(
                ToolCallRequest(
                    call_id=str(tc.get("id") or f"call_{idx + 1}"),
                    name=str(fn.get("name", "")),
                    arguments=parsed_args,
                )
            )
        text = str(message.get("content") or "").strip()
        tokens = int(data.get("usage", {}).get("total_tokens", 0))
        return LLMToolTurn(text=text, tool_calls=calls, tokens_used=tokens, model=self._model)
