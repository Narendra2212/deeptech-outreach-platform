"""LinkedIn integration, constrained by policy.

This package never contacts LinkedIn. Discovery reads search-engine metadata;
contact details come from the firm's own site. See ``policy.py``.
"""

from src.integrations.linkedin.discovery import (
    LinkedInDiscoveryResult,
    LinkedInSearchService,
)
from src.integrations.linkedin.policy import (
    LINKEDIN_HOSTS,
    LinkedInPolicyError,
    LinkedInReference,
    assert_not_linkedin_fetch,
    is_linkedin_url,
    parse_linkedin_reference,
)

__all__ = [
    "LINKEDIN_HOSTS",
    "LinkedInDiscoveryResult",
    "LinkedInPolicyError",
    "LinkedInReference",
    "LinkedInSearchService",
    "assert_not_linkedin_fetch",
    "is_linkedin_url",
    "parse_linkedin_reference",
]
