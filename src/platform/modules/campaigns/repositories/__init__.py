"""Focused SQLAlchemy repository adapters for the Campaigns bounded context."""

from src.platform.modules.campaigns.repositories.campaign_repo import SqlAlchemyCampaignRepository
from src.platform.modules.campaigns.repositories.dispatch_job_repo import (
    SqlAlchemyDispatchJobRepository,
)
from src.platform.modules.campaigns.repositories.policy_repo import (
    SqlAlchemySendingPolicyRepository,
)
from src.platform.modules.campaigns.repositories.suppression_repo import (
    SqlAlchemySuppressionRepository,
)
from src.platform.modules.campaigns.repositories.tracking_repo import (
    SqlAlchemyCampaignTrackingRepository,
)

__all__ = [
    "SqlAlchemyCampaignRepository",
    "SqlAlchemyCampaignTrackingRepository",
    "SqlAlchemyDispatchJobRepository",
    "SqlAlchemySendingPolicyRepository",
    "SqlAlchemySuppressionRepository",
]
