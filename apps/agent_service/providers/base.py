"""Postiz-inspired Abstract Provider base class, registry decorator, and bounded error hierarchy.

Mirrors Postiz's ``SocialAbstract`` + ``PaymentProviderAbstract`` design:
- Every LLM provider inherits from :class:`LLMProviderAbstract` and registers via
  ``@register_llm_provider``.
- Shared HTTP retry, transient backoff, and bounded error truncation live ONCE
  in the abstract base class.
- Generic orchestration code NEVER checks ``if provider == "gemini"``; it asks
  :class:`LLMProviderManager` polymorphically.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import Any, ClassVar, TypeVar

import httpx

from apps.agent_service.ports.llm import LLMResult, LLMToolTurn

MAX_FAILURE_MESSAGE = 1_500
MAX_FAILURE_BODY = 3_000


def truncate_error(value: Any, limit: int = MAX_FAILURE_MESSAGE) -> str:
    """Cap upstream error strings so oversized HTML/JSON bodies never flood logs or frames."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    if len(text) <= limit:
        return text
    return f"{text[:limit]}… [truncated {len(text) - limit} chars]"


class ProviderFailure(RuntimeError):
    """Base structured failure for upstream LLM providers."""

    def __init__(
        self,
        identifier: str,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
        body: str = "",
    ) -> None:
        self.identifier = identifier
        self.status_code = status_code
        self.retryable = retryable
        self.body = truncate_error(body, MAX_FAILURE_BODY)
        super().__init__(f"[{identifier}] {truncate_error(message, MAX_FAILURE_MESSAGE)}")


class ProviderAuthError(ProviderFailure):
    """Upstream rejected the API key (401/403) — non-retryable."""

    def __init__(self, identifier: str, message: str, *, status_code: int = 401, body: str = "") -> None:
        super().__init__(identifier, message, status_code=status_code, retryable=False, body=body)


class ProviderRateLimitError(ProviderFailure):
    """Upstream rate-limited the request (429) — retryable with backoff."""

    def __init__(self, identifier: str, message: str, *, status_code: int = 429, body: str = "") -> None:
        super().__init__(identifier, message, status_code=status_code, retryable=True, body=body)


class ProviderBadBodyError(ProviderFailure):
    """Upstream returned malformed/empty output or rejected payload (400/422)."""

    def __init__(self, identifier: str, message: str, *, status_code: int = 400, body: str = "") -> None:
        super().__init__(identifier, message, status_code=status_code, retryable=False, body=body)


class LLMProviderAbstract(ABC):
    """Base contract for every LLM provider plugin (Postiz Abstract Provider pattern)."""

    identifier: ClassVar[str]
    display_name: ClassVar[str]
    default_model: ClassVar[str]
    free_tier_supported: ClassVar[bool] = False
    priority: ClassVar[int] = 100
    required_env_vars: ClassVar[tuple[str, ...]] = ()
    docs_url: ClassVar[str] = ""

    def __init__(
        self,
        *,
        model: str | None = None,
        timeout_s: float = 30.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._model = (model or self.default_model).strip() or self.default_model
        self._timeout_s = timeout_s
        self._max_retries = max(0, max_retries)
        self._transport = transport

    @property
    def provider_name(self) -> str:
        return self.identifier

    @property
    def model_name(self) -> str:
        return self._model

    @classmethod
    @abstractmethod
    def is_configured(cls) -> bool:
        """Return True when this provider has the credentials needed to run."""

    @classmethod
    @abstractmethod
    def from_env(cls) -> LLMProviderAbstract:
        """Construct a configured instance from the current environment."""

    @abstractmethod
    async def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 800,
        temperature: float = 0.2,
    ) -> LLMResult:
        """Execute a single prompt completion and return normalized :class:`LLMResult`."""

    async def complete_with_tools(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int = 1200,
    ) -> LLMToolTurn:
        """Default fallback for simple providers that only implement ``complete()``.

        Providers with native function calling (Gemini, OpenAI, Anthropic) override
        this method while keeping simple custom API-key providers 1-method easy to add.
        """
        del tools
        joined = "\n\n".join(
            f"[{m.get('role', 'user')}] {m.get('content', '')}"
            for m in messages
            if m.get("content")
        )
        res = await self.complete(
            system_prompt=system_prompt,
            user_prompt=joined,
            max_tokens=max_tokens,
        )
        return LLMToolTurn(text=res.text, tool_calls=[], tokens_used=res.tokens_used, model=res.model)

    @classmethod
    def describe_metadata(cls) -> dict[str, Any]:
        """Non-secret provider descriptor returned to admin & UI surfaces."""
        return {
            "identifier": cls.identifier,
            "display_name": cls.display_name,
            "default_model": cls.default_model,
            "free_tier_supported": cls.free_tier_supported,
            "priority": cls.priority,
            "configured": cls.is_configured(),
            "required_env_vars": list(cls.required_env_vars),
            "docs_url": cls.docs_url,
        }

    @staticmethod
    def _retry_delay(attempt: int, retry_after_header: str | None = None) -> float:
        import random

        if retry_after_header:
            try:
                parsed = float(retry_after_header.strip())
                if parsed > 0:
                    return min(parsed, 5.0)
            except ValueError:
                pass
        base = 0.25 * (2**attempt)
        return random.uniform(base * 0.5, base * 1.5)

    async def _post_json_with_retry(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Shared resilient HTTP POST with jittered backoff & Retry-After support."""
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout_s, transport=self._transport
                ) as client:
                    resp = await client.post(url, headers=headers, json=payload)

                if resp.status_code in (401, 403):
                    raise ProviderAuthError(
                        self.identifier,
                        f"Authentication failed (HTTP {resp.status_code})",
                        status_code=resp.status_code,
                        body=resp.text,
                    )
                if resp.status_code == 429:
                    err = ProviderRateLimitError(
                        self.identifier,
                        "Upstream rate limit exceeded (HTTP 429)",
                        status_code=429,
                        body=resp.text,
                    )
                    if attempt < self._max_retries:
                        await asyncio.sleep(self._retry_delay(attempt, resp.headers.get("Retry-After")))
                        last_exc = err
                        continue
                    raise err
                if resp.status_code >= 500:
                    err = ProviderFailure(
                        self.identifier,
                        f"Upstream server error (HTTP {resp.status_code})",
                        status_code=resp.status_code,
                        retryable=True,
                        body=resp.text,
                    )
                    if attempt < self._max_retries:
                        await asyncio.sleep(self._retry_delay(attempt))
                        last_exc = err
                        continue
                    raise err
                if resp.status_code >= 400:
                    raise ProviderBadBodyError(
                        self.identifier,
                        f"Upstream rejected request (HTTP {resp.status_code})",
                        status_code=resp.status_code,
                        body=resp.text,
                    )

                return resp.json()
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = ProviderFailure(
                    self.identifier,
                    f"Transport error: {exc}",
                    retryable=True,
                )
                if attempt < self._max_retries:
                    await asyncio.sleep(self._retry_delay(attempt))
                    continue
                raise last_exc from exc

        assert last_exc is not None
        raise last_exc


_ProviderCls = TypeVar("_ProviderCls", bound=type[LLMProviderAbstract])
_LLM_PROVIDER_REGISTRY: dict[str, type[LLMProviderAbstract]] = {}


def register_llm_provider(cls: _ProviderCls) -> _ProviderCls:
    """Declarative plugin registration decorator (Postiz @PaymentProvider pattern)."""
    ident = getattr(cls, "identifier", "").strip().lower()
    if not ident:
        raise ValueError(f"LLM provider {cls.__name__} must define a non-empty identifier")
    _LLM_PROVIDER_REGISTRY[ident] = cls
    return cls


def get_registered_llm_providers() -> list[type[LLMProviderAbstract]]:
    """Return all registered provider classes sorted by priority (lowest = preferred)."""
    return sorted(_LLM_PROVIDER_REGISTRY.values(), key=lambda c: (c.priority, c.identifier))
