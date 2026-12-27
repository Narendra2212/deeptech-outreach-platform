"""Shared typed contracts between core API and decoupled services."""

from packages.contracts.outreach import (
    CampaignBriefDTO,
    CharacterInfo,
    CompanyFactDTO,
    DraftedEmailDTO,
    DraftSequenceRequest,
    DraftSequenceResponse,
    GuardrailIssueDTO,
    JellySignalDTO,
    ProspectContextDTO,
    RewriteEmailRequest,
    RewriteEmailResponse,
    ScrapeDiscoverRequest,
    ScrapeDiscoverResponse,
    ScrapedProspectDTO,
    SuggestNoteRequest,
    SuggestNoteResponse,
)

__all__ = [
    "CampaignBriefDTO",
    "CharacterInfo",
    "CompanyFactDTO",
    "DraftedEmailDTO",
    "DraftSequenceRequest",
    "DraftSequenceResponse",
    "GuardrailIssueDTO",
    "JellySignalDTO",
    "ProspectContextDTO",
    "RewriteEmailRequest",
    "RewriteEmailResponse",
    "ScrapeDiscoverRequest",
    "ScrapeDiscoverResponse",
    "ScrapedProspectDTO",
    "SuggestNoteRequest",
    "SuggestNoteResponse",
]
