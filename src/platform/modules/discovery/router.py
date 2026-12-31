"""Thin FastAPI Router for Layered Discovery API v2 (/api/v2/discovery/*).

External web search NEVER holds a PostgreSQL session open.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from src.platform.modules.discovery.schemas import (
    DiscoveryProviderDTO,
    DiscoveryProvidersResponse,
    DiscoverySearchHitDTO,
    DiscoverySearchRequest,
    DiscoverySearchResponse,
)
from src.platform.modules.discovery.service import DiscoveryService
from src.platform.security.policies import Action, Section, require_policy

router = APIRouter(prefix="/api/v2/discovery", tags=["discovery-v2"])


@router.get(
    "/providers",
    response_model=DiscoveryProvidersResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.DISCOVERY))],
)
async def list_discovery_providers() -> DiscoveryProvidersResponse:
    providers = DiscoveryService().list_providers()
    return DiscoveryProvidersResponse(
        providers=[DiscoveryProviderDTO(**p.__dict__) for p in providers]
    )


@router.post(
    "/search",
    response_model=DiscoverySearchResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.DISCOVERY))],
)
async def search_discovery(dto: DiscoverySearchRequest) -> DiscoverySearchResponse:
    hits = await DiscoveryService().search(
        query=dto.query, num_results=dto.num_results, sources=dto.sources
    )
    return DiscoverySearchResponse(
        query=dto.query,
        total=len(hits),
        hits=[DiscoverySearchHitDTO(**h.__dict__) for h in hits],
    )
