"""Contact enrichment with explicit provenance tiering."""

from src.investors.enrichment.contacts import (
    ContactEnrichmentService,
    ContactTier,
    EnrichedContact,
    SourceType,
    infer_email_patterns,
)

__all__ = [
    "ContactEnrichmentService",
    "ContactTier",
    "EnrichedContact",
    "SourceType",
    "infer_email_patterns",
]
