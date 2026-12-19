"""Investor research: discovery, profiles and fund matching.

Schema concepts adapted from vc-fundraising-skill @ 04c37723 (MIT),
``schemas/*.schema.json``. See ``licenses/third_party/`` for the licence text.
"""

from src.investors.research.profiles import (
    CompanyProfile,
    FundCandidate,
    InvestorPreferences,
    company_profile_from_round,
)
from src.investors.research.discovery import (
    DiscoveryResult,
    InvestorDiscoveryService,
)

__all__ = [
    "CompanyProfile",
    "DiscoveryResult",
    "FundCandidate",
    "InvestorDiscoveryService",
    "InvestorPreferences",
    "company_profile_from_round",
]
