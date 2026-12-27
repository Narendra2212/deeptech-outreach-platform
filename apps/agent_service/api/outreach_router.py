"""HTTP router for apps/agent_service — thin transport boundary only."""

from __future__ import annotations

from fastapi import APIRouter, Request

from apps.agent_service.fx.container import AgentServiceContainer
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

router = APIRouter(prefix="/v1", tags=["agent-service"])


def _container(request: Request) -> AgentServiceContainer:
    return request.app.state.container


@router.get("/characters", response_model=list[CharacterInfo])
async def list_characters(request: Request) -> list[CharacterInfo]:
    return _container(request).characters.list_all()


@router.get("/providers")
async def list_llm_providers(request: Request) -> dict[str, object]:
    """Postiz IntegrationManager-style polymorphic provider inventory (non-secret)."""
    mgr = _container(request).llm_manager
    return {
        "active": mgr.describe_active(),
        "providers": mgr.list_providers(),
    }


@router.post("/outreach/draft", response_model=DraftSequenceResponse)
async def draft_sequence(payload: DraftSequenceRequest, request: Request) -> DraftSequenceResponse:
    return await _container(request).outreach_service.draft_sequence(payload)


@router.post("/outreach/rewrite", response_model=RewriteEmailResponse)
async def rewrite_email(payload: RewriteEmailRequest, request: Request) -> RewriteEmailResponse:
    return await _container(request).outreach_service.rewrite_email(payload)


@router.post("/outreach/suggest-note", response_model=SuggestNoteResponse)
async def suggest_note(payload: SuggestNoteRequest, request: Request) -> SuggestNoteResponse:
    return await _container(request).outreach_service.suggest_note(payload)


@router.post("/outreach/discover", response_model=ScrapeDiscoverResponse)
async def discover_prospects(
    payload: ScrapeDiscoverRequest, request: Request
) -> ScrapeDiscoverResponse:
    return await _container(request).discovery_service.discover(payload)
