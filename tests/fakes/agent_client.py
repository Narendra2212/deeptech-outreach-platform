"""Test-only in-process adapter for apps/agent_service.

Production code under src/ MUST NOT import apps.agent_service directly;
it calls the standalone agent-service over HTTP via HttpAgentServiceClient.
"""

from __future__ import annotations

from typing import Any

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


class InProcessAgentAdapter:
    """In-memory test double calling agent-service strictly via contracts."""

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
