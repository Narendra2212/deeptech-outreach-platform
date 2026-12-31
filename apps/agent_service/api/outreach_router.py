"""HTTP router for apps/agent_service — thin transport boundary only."""

from __future__ import annotations

import os

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from apps.agent_service.fx.container import AgentServiceContainer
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

router = APIRouter(prefix="/v1", tags=["agent-service"])


def _container(request: Request) -> AgentServiceContainer:
    return request.app.state.container


@router.get("/characters", response_model=list[CharacterInfo])
async def list_characters(request: Request) -> list[CharacterInfo]:
    return _container(request).characters.list_all()


@router.get("/providers")
async def list_llm_providers(request: Request) -> dict[str, object]:
    """Postiz IntegrationManager-style polymorphic LLM provider inventory (non-secret)."""
    mgr = _container(request).llm_manager
    return {
        "active": mgr.describe_active(),
        "providers": mgr.list_providers(),
    }


@router.get("/skills")
async def list_skills(
    request: Request,
    pack: str | None = Query(default=None),
) -> dict[str, object]:
    """Return all 70 SKILL.md playbooks across cfo, fundraising, investor_relations, investor_research."""
    mgr = _container(request).skills
    items = mgr.manifest(pack=pack)
    return {
        "packs": list(mgr.packs),
        "total": len(items),
        "items": items,
    }


@router.get("/tools")
async def list_tools(request: Request) -> dict[str, object]:
    """Return polymorphic ToolManager inventory (schemas, side effects, required permissions)."""
    tools = _container(request).tools.list_all()
    return {"total": len(tools), "items": tools}


@router.post("/agent/run", response_model=AgentRunResponse)
async def run_orchestrated_agent(
    payload: AgentRunRequest, request: Request
) -> AgentRunResponse:
    """Unified StateGraph + Tool-Calling entry point for Jelly / Scout / Ledger / Atlas."""
    return await _container(request).orchestrator.run(payload)


@router.post("/llm/complete", response_model=LLMCompleteResponse)
async def complete_llm(
    payload: LLMCompleteRequest, request: Request
) -> LLMCompleteResponse:
    """Stateless LLM gateway so legacy callers use LLMProviderManager (Gemini / OpenAI / etc.)."""
    llm = _container(request).llm
    res = await llm.complete(
        system_prompt=payload.system_prompt,
        user_prompt=payload.user_prompt,
        max_tokens=payload.max_tokens,
        temperature=payload.temperature,
    )
    return LLMCompleteResponse(
        trace_id=payload.trace_id,
        text=res.text,
        tokens_used=res.tokens_used,
        provider=getattr(llm, "provider_name", "custom"),
        model=res.model,
    )


_SYNCABLE_CREDENTIAL_KEYS = frozenset(
    {
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "XAI_API_KEY",
        "OPENAI_API_KEY",
        "TAVILY_API_KEY",
        "SERPAPI_KEY",
        "LLM_PROVIDER",
    }
)


class CredentialsSyncRequest(BaseModel):
    credentials: dict[str, str] = Field(default_factory=dict)


@router.post("/internal/credentials-sync")
async def sync_credentials(payload: CredentialsSyncRequest) -> dict[str, object]:
    """Receive allow-listed AI/search credentials synced from Core Platform Settings UI."""
    applied: list[str] = []
    cleared: list[str] = []
    for key, val in payload.credentials.items():
        if key not in _SYNCABLE_CREDENTIAL_KEYS:
            continue
        clean = (val or "").strip()
        if clean:
            os.environ[key] = clean
            applied.append(key)
        elif key in os.environ:
            os.environ.pop(key, None)
            cleared.append(key)
    return {"applied": sorted(applied), "cleared": sorted(cleared)}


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
