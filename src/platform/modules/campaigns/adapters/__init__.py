"""Anti-corruption adapters connecting Campaigns to CRM and Fundraising contexts."""

from src.platform.modules.campaigns.adapters.crm_directory_adapter import (
    SqlAlchemyCrmDirectoryAdapter,
)
from src.platform.modules.campaigns.adapters.investor_directory_adapter import (
    SqlAlchemyInvestorDirectoryAdapter,
)

__all__ = [
    "SqlAlchemyCrmDirectoryAdapter",
    "SqlAlchemyInvestorDirectoryAdapter",
]
