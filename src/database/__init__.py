"""Database module for DeepTech Outreach Platform."""

# Registers every domain's tables on Base.metadata. Any import of
# ``src.database`` therefore sees the whole schema, which create_all, Alembic
# and foreign keys between domains all depend on.
import src.automation.models  # noqa: F401, E402, I001
import src.banking.models  # noqa: F401, E402
import src.company.models  # noqa: F401, E402
import src.compliance.models  # noqa: F401, E402
import src.core.models  # noqa: F401, E402
import src.crm.models  # noqa: F401, E402
import src.documents.models  # noqa: F401, E402
import src.erp.models  # noqa: F401, E402
import src.funding.models  # noqa: F401, E402
import src.grants.models  # noqa: F401, E402
import src.investors.models  # noqa: F401, E402
import src.marketing.models  # noqa: F401, E402
import src.outreach.models  # noqa: F401, E402
import src.platform.outbox.models  # noqa: F401, E402
import src.prepared.models  # noqa: F401, E402
import src.projects.models  # noqa: F401, E402
import src.reports.models  # noqa: F401, E402
import src.sales.models  # noqa: F401, E402
import src.spending.models  # noqa: F401, E402
import src.tasks.models  # noqa: F401, E402
import src.tax.models  # noqa: F401, E402
import src.workflows.models  # noqa: F401, E402
from src.database.connection import AsyncSessionLocal, engine, get_db
from src.database.models import Base

__all__ = ["get_db", "engine", "AsyncSessionLocal", "Base"]
