"""Resilient client adapter for the decoupled apps/agent_service microservice.

Implements microservices-patterns:
- Port abstraction (OutreachAgentPort) for DIP
- Circuit Breaker (fail fast after consecutive failures)
- Exponential Backoff Retry on transient transport/5xx errors
- Strict timeouts & X-Service-Token / X-Request-Id propagation
"""

from __future__ import annotations

import asyncio
import os
import random
import time
from typing import Any, Protocol

import httpx

from packages.contracts.agents import (
    AgentRunRequest,
    AgentRunResponse,
    LLMCompleteRequest,
    LLMCompleteResponse,
)
from packages.contracts.outreach import (
    CharacterInfo,
    DraftSequenceRequest,
    DraftSequenceResponse,
    RewriteEmailRequest,
    RewriteEmailResponse,
    ScrapeDiscoverRequest,
    ScrapeDiscoverResponse,
    SuggestNoteRequest,
    SuggestNoteResponse,
)
from src.platform.errors import ExternalServiceError


class OutreachAgentPort(Protocol):
    async def list_characters(self) -> list[CharacterInfo]: ...
    async def draft_sequence(self, req: DraftSequenceRequest) -> DraftSequenceResponse: ...
    async def rewrite_email(self, req: RewriteEmailRequest) -> RewriteEmailResponse: ...
    async def suggest_note(self, req: SuggestNoteRequest) -> SuggestNoteResponse: ...
    async def discover_prospects(self, req: ScrapeDiscoverRequest) -> ScrapeDiscoverResponse: ...
    async def run_agent(self, req: AgentRunRequest) -> AgentRunResponse: ...
    async def complete_llm(self, req: LLMCompleteRequest) -> LLMCompleteResponse: ...
    async def list_skills(self, pack: str | None = None) -> dict[str, Any]: ...
    async def list_tools(self) -> dict[str, Any]: ...
    async def list_providers(self) -> dict[str, Any]: ...


class CircuitBreaker:
    """Three-state circuit breaker (CLOSED -> OPEN -> single-probe HALF_OPEN)."""

    def __init__(
        self,
        *,
        failure_threshold: int = 5,
        recovery_timeout_s: float = 30.0,
        dependency: str = "agent_service",
    ) -> None:
        self._threshold = failure_threshold
        self._recovery_s = recovery_timeout_s
        self._dependency = dependency
        self._failures = 0
        self._opened_at: float | None = None
        self._half_open_in_flight = False

    def _emit_state(self, code: int) -> None:
        try:
            from src.platform.observability.metrics import CIRCUIT_BREAKER_STATE

            CIRCUIT_BREAKER_STATE.labels(dependency=self._dependency).set(code)
        except Exception:  # noqa: BLE001 - metrics must never break calls
            pass

    @property
    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        if self._half_open_in_flight:
            return True
        if time.monotonic() - self._opened_at >= self._recovery_s:
            return False
        return True

    def allow_request(self) -> bool:
        """Return True if a request may proceed; admits ONLY ONE probe in half-open."""
        if self._opened_at is None:
            return True
        if self._half_open_in_flight:
            return False
        if time.monotonic() - self._opened_at >= self._recovery_s:
            self._half_open_in_flight = True
            self._emit_state(2)
            return True
        return False

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._half_open_in_flight = False
        self._emit_state(0)

    def record_failure(self) -> None:
        self._failures += 1
        if self._half_open_in_flight or self._failures >= self._threshold:
            self._opened_at = time.monotonic()
            self._half_open_in_flight = False
            self._emit_state(1)


class HttpAgentServiceClient:
    """HTTP adapter communicating with standalone apps/agent_service container."""

    def __init__(
        self,
        *,
        base_url: str,
        service_token: str = "",
        timeout_s: float = 30.0,
        max_retries: int = 2,
        breaker: CircuitBreaker | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._service_token = service_token
        self._timeout_s = timeout_s
        self._max_retries = max_retries
        self._breaker = breaker or CircuitBreaker()
        self._transport = transport

    async def _request(self, method: str, path: str, *, payload: dict | None = None, trace_id: str = "") -> dict | list:
        if not self._breaker.allow_request():
            raise ExternalServiceError("Agent service circuit breaker is open; try again shortly.")

        headers = {"Accept": "application/json"}
        if self._service_token:
            headers["X-Service-Token"] = self._service_token
        if trace_id:
            headers["X-Request-Id"] = trace_id

        last_err: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    base_url=self._base_url,
                    timeout=self._timeout_s,
                    transport=self._transport,
                ) as client:
                    resp = await client.request(method, path, json=payload, headers=headers)
                if resp.status_code >= 500:
                    raise httpx.HTTPStatusError("Upstream 5xx", request=resp.request, response=resp)
                if resp.status_code >= 400:
                    raise ExternalServiceError(f"Agent service rejected request ({resp.status_code}): {resp.text}")
                self._breaker.record_success()
                return resp.json()
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                last_err = exc
                self._breaker.record_failure()
                if attempt < self._max_retries:
                    jitter = random.uniform(0.0, 0.15)
                    await asyncio.sleep(0.15 * (2**attempt) + jitter)

        raise ExternalServiceError(f"Agent service unavailable after retries: {last_err}")

    async def list_characters(self) -> list[CharacterInfo]:
        raw = await self._request("GET", "/v1/characters")
        return [CharacterInfo.model_validate(item) for item in raw]

    async def draft_sequence(self, req: DraftSequenceRequest) -> DraftSequenceResponse:
        raw = await self._request("POST", "/v1/outreach/draft", payload=req.model_dump(), trace_id=req.trace_id)
        return DraftSequenceResponse.model_validate(raw)

    async def rewrite_email(self, req: RewriteEmailRequest) -> RewriteEmailResponse:
        raw = await self._request("POST", "/v1/outreach/rewrite", payload=req.model_dump(), trace_id=req.trace_id)
        return RewriteEmailResponse.model_validate(raw)

    async def suggest_note(self, req: SuggestNoteRequest) -> SuggestNoteResponse:
        raw = await self._request("POST", "/v1/outreach/suggest-note", payload=req.model_dump(), trace_id=req.trace_id)
        return SuggestNoteResponse.model_validate(raw)

    async def discover_prospects(self, req: ScrapeDiscoverRequest) -> ScrapeDiscoverResponse:
        raw = await self._request("POST", "/v1/outreach/discover", payload=req.model_dump(), trace_id=req.trace_id)
        return ScrapeDiscoverResponse.model_validate(raw)

    async def run_agent(self, req: AgentRunRequest) -> AgentRunResponse:
        raw = await self._request("POST", "/v1/agent/run", payload=req.model_dump(), trace_id=req.trace_id)
        return AgentRunResponse.model_validate(raw)

    async def complete_llm(self, req: LLMCompleteRequest) -> LLMCompleteResponse:
        raw = await self._request("POST", "/v1/llm/complete", payload=req.model_dump(), trace_id=req.trace_id)
        return LLMCompleteResponse.model_validate(raw)

    async def list_skills(self, pack: str | None = None) -> dict[str, Any]:
        path = f"/v1/skills?pack={pack}" if pack else "/v1/skills"
        raw = await self._request("GET", path)
        return dict(raw) if isinstance(raw, dict) else {"items": raw}

    async def list_tools(self) -> dict[str, Any]:
        raw = await self._request("GET", "/v1/tools")
        return dict(raw) if isinstance(raw, dict) else {"items": raw}

    async def list_providers(self) -> dict[str, Any]:
        raw = await self._request("GET", "/v1/providers")
        return dict(raw) if isinstance(raw, dict) else {"providers": raw}

    async def sync_credentials(self, credentials: dict[str, str]) -> dict[str, Any]:
        raw = await self._request(
            "POST",
            "/v1/internal/credentials-sync",
            payload={"credentials": credentials},
        )
        return dict(raw) if isinstance(raw, dict) else {}


class UnavailableAgentClient:
    """Fail-closed production placeholder when AGENT_SERVICE_URL is not configured.

    Core services never import apps.agent_service in production paths. When
    AGENT_SERVICE_URL is unset, AI routes return a clean 503 ExternalServiceError
    while non-AI email campaign workflows continue operating normally.
    """

    def _fail(self) -> Any:
        raise ExternalServiceError(
            "Agent service is not configured. Set AGENT_SERVICE_URL "
            "(e.g. http://agent-service:8100) and AGENT_SERVICE_TOKEN."
        )

    async def list_characters(self) -> list[CharacterInfo]:
        return self._fail()

    async def draft_sequence(self, req: DraftSequenceRequest) -> DraftSequenceResponse:
        return self._fail()

    async def rewrite_email(self, req: RewriteEmailRequest) -> RewriteEmailResponse:
        return self._fail()

    async def suggest_note(self, req: SuggestNoteRequest) -> SuggestNoteResponse:
        return self._fail()

    async def discover_prospects(self, req: ScrapeDiscoverRequest) -> ScrapeDiscoverResponse:
        return self._fail()

    async def run_agent(self, req: AgentRunRequest) -> AgentRunResponse:
        return self._fail()

    async def complete_llm(self, req: LLMCompleteRequest) -> LLMCompleteResponse:
        return self._fail()

    async def list_skills(self, pack: str | None = None) -> dict[str, Any]:
        return self._fail()

    async def list_tools(self) -> dict[str, Any]:
        return self._fail()

    async def list_providers(self) -> dict[str, Any]:
        return self._fail()

    async def sync_credentials(self, credentials: dict[str, str]) -> dict[str, Any]:
        del credentials
        return {"applied": [], "cleared": []}


_AGENT_SYNC_KEYS = (
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "XAI_API_KEY",
    "OPENAI_API_KEY",
    "TAVILY_API_KEY",
    "SERPAPI_KEY",
    "LLM_PROVIDER",
)


class DynamicAgentServiceClient:
    """Resolves AGENT_SERVICE_URL & AGENT_SERVICE_TOKEN dynamically on each call.

    Avoids freezing UnavailableAgentClient() at module import time before .env
    or runtime env vars are populated, while preserving a persistent CircuitBreaker
    per (url, token) pair.
    """

    def __init__(self) -> None:
        self._cached_key: tuple[str, str] | None = None
        self._cached_client: HttpAgentServiceClient | None = None
        self._unavailable = UnavailableAgentClient()

    @property
    def configured_url(self) -> str:
        url = os.getenv("AGENT_SERVICE_URL", "").strip()
        if url:
            return url
        try:
            from src.config.settings import get_settings

            return (get_settings().agent_service_url or "").strip()
        except Exception:  # noqa: BLE001
            return ""

    @property
    def configured_token(self) -> str:
        tok = os.getenv("AGENT_SERVICE_TOKEN", "").strip()
        if tok:
            return tok
        try:
            from src.config.settings import get_settings

            return (get_settings().agent_service_token or "").strip()
        except Exception:  # noqa: BLE001
            return ""

    def _resolve(self) -> HttpAgentServiceClient | UnavailableAgentClient:
        url = self.configured_url
        if not url:
            return self._unavailable
        token = self.configured_token
        key = (url, token)
        if self._cached_client is None or self._cached_key != key:
            self._cached_client = HttpAgentServiceClient(base_url=url, service_token=token)
            self._cached_key = key
        return self._cached_client

    async def list_characters(self) -> list[CharacterInfo]:
        return await self._resolve().list_characters()

    async def draft_sequence(self, req: DraftSequenceRequest) -> DraftSequenceResponse:
        return await self._resolve().draft_sequence(req)

    async def rewrite_email(self, req: RewriteEmailRequest) -> RewriteEmailResponse:
        return await self._resolve().rewrite_email(req)

    async def suggest_note(self, req: SuggestNoteRequest) -> SuggestNoteResponse:
        return await self._resolve().suggest_note(req)

    async def discover_prospects(self, req: ScrapeDiscoverRequest) -> ScrapeDiscoverResponse:
        return await self._resolve().discover_prospects(req)

    async def run_agent(self, req: AgentRunRequest) -> AgentRunResponse:
        return await self._resolve().run_agent(req)

    async def complete_llm(self, req: LLMCompleteRequest) -> LLMCompleteResponse:
        return await self._resolve().complete_llm(req)

    async def list_skills(self, pack: str | None = None) -> dict[str, Any]:
        return await self._resolve().list_skills(pack=pack)

    async def list_tools(self) -> dict[str, Any]:
        return await self._resolve().list_tools()

    async def list_providers(self) -> dict[str, Any]:
        return await self._resolve().list_providers()

    async def sync_credentials(self, credentials: dict[str, str]) -> dict[str, Any]:
        return await self._resolve().sync_credentials(credentials)


async def sync_agent_credentials_from_env(agent_client: Any) -> dict[str, Any]:
    """Best-effort push of stored AI/search credentials from Core API to standalone agent-service."""
    if not hasattr(agent_client, "sync_credentials"):
        return {"applied": [], "cleared": []}
    payload = {key: os.environ.get(key, "") for key in _AGENT_SYNC_KEYS}
    try:
        return await agent_client.sync_credentials(payload)
    except Exception:  # noqa: BLE001 - startup/settings save must never fail if agent-service is booting
        return {"applied": [], "cleared": []}
