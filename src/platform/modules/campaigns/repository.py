"""Backward-compatible facade re-exporting focused Campaign SQLAlchemy repositories.

All SQLAlchemy persistence lives in ``src/platform/modules/campaigns/repositories/``.
Existing imports (`from src.platform.modules.campaigns.repository import ...`) remain
fully supported without change.
"""

from src.platform.modules.campaigns.repositories import (
    SqlAlchemyCampaignRepository,
    SqlAlchemyCampaignTrackingRepository,
    SqlAlchemyDispatchJobRepository,
    SqlAlchemySendingPolicyRepository,
    SqlAlchemySuppressionRepository,
)

__all__ = [
    "SqlAlchemyCampaignRepository",
    "SqlAlchemyCampaignTrackingRepository",
    "SqlAlchemyDispatchJobRepository",
    "SqlAlchemySendingPolicyRepository",
    "SqlAlchemySuppressionRepository",
]
