"""Resilient client adapter for the decoupled apps/agent_service microservice.

Implements microservices-patterns:
- Port abstraction (OutreachAgentPort) for DIP
- Circuit Breaker (fail fast after consecutive failures)
- Exponential Backoff Retry on transient transport/5xx errors
- Strict timeouts & X-Service-Token / X-Request-Id propagation
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Protocol

import httpx

from apps.agent_service.fx.container import AgentServiceContainer, build_agent_container
from packages.contracts.agents import AgentRunRequest, AgentRunResponse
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
    async def list_skills(self, pack: str | None = None) -> dict[str, Any]: ...
    async def list_tools(self) -> dict[str, Any]: ...
    async def list_providers(self) -> dict[str, Any]: ...


class CircuitBreaker:
    """Minimal thread-safe-in-event-loop circuit breaker."""

    def __init__(self, *, failure_threshold: int = 5, recovery_timeout_s: float = 30.0) -> None:
        self._threshold = failure_threshold
        self._recovery_s = recovery_timeout_s
        self._failures = 0
        self._opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        if time.monotonic() - self._opened_at >= self._recovery_s:
            # Half-open probe allowed
            return False
        return True

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self._threshold:
            self._opened_at = time.monotonic()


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
        if self._breaker.is_open:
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
                    await asyncio.sleep(0.15 * (2**attempt))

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


class InProcessAgentAdapter:
    """Dev/single-container adapter calling the decoupled agent-service strictly via contracts.

    Still enforces 100% contract isolation (no shared DB session or ORM objects).
    """

    def __init__(self, container: AgentServiceContainer | None = None) -> None:
        self._container = container or build_agent_container()

    async def list_characters(self) -> list[CharacterInfo]:
        return self._container.characters.list_all()

    async def draft_sequence(self, req: DraftSequenceRequest) -> DraftSequenceResponse:
        return await self._container.outreach_service.draft_sequence(req)

    async def rewrite_email(self, req: RewriteEmailRequest) -> RewriteEmailResponse:
        return await self._container.outreach_service.rewrite_email(req)

    async def suggest_note(self, req: SuggestNoteRequest) -> SuggestNoteResponse:
        return await self._container.outreach_service.suggest_note(req)

    async def discover_prospects(self, req: ScrapeDiscoverRequest) -> ScrapeDiscoverResponse:
        return await self._container.discovery_service.discover(req)

    async def run_agent(self, req: AgentRunRequest) -> AgentRunResponse:
        return await self._container.orchestrator.run(req)

    async def list_skills(self, pack: str | None = None) -> dict[str, Any]:
        items = self._container.skills.manifest(pack=pack)
        return {"packs": list(self._container.skills.packs), "total": len(items), "items": items}

    async def list_tools(self) -> dict[str, Any]:
        items = self._container.tools.list_all()
        return {"total": len(items), "items": items}

    async def list_providers(self) -> dict[str, Any]:
        return {
            "active": self._container.llm_manager.describe_active(),
            "providers": self._container.llm_manager.list_providers(),
        }
