"""Strict Pydantic v2 DTOs for Discovery API v2."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class StrictDiscoveryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DiscoveryProviderDTO(BaseModel):
    name: str
    configured: bool
    is_licensed_api: bool
    requires_api_key: bool


class DiscoveryProvidersResponse(BaseModel):
    providers: list[DiscoveryProviderDTO] = Field(default_factory=list)


class DiscoverySearchRequest(StrictDiscoveryDTO):
    query: str = Field(min_length=2, max_length=300)
    num_results: int = Field(default=10, ge=1, le=25)
    sources: list[str] | None = Field(default=None, max_length=5)


class DiscoverySearchHitDTO(BaseModel):
    title: str
    url: str
    snippet: str
    source: str


class DiscoverySearchResponse(BaseModel):
    query: str
    total: int
    hits: list[DiscoverySearchHitDTO] = Field(default_factory=list)
