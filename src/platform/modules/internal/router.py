"""Scoped Internal Tool Gateway (/internal/v1/*) for apps/agent_service.

Security invariants:
1. Fails CLOSED unless ``AGENT_SERVICE_TOKEN`` is configured AND matches ``X-Service-Token``.
2. Enforces forwarded caller permissions (``X-Caller-Permissions``) on every tool endpoint
   so an agent can NEVER escalate beyond the human operator who invoked it.
3. Read-only curated DTOs only — zero raw SQL, zero secrets, zero external send actions.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import hmac
import os
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from src.platform.errors import ForbiddenError, UnauthorizedError, ValidationError
from src.utils.logging import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/internal/v1", tags=["internal-tool-gateway"])


@dataclass(frozen=True, slots=True)
class InternalCallerScope:
    actor: str
    permissions: frozenset[str]

    def require_any(self, *perms: str) -> None:
        if not any(p in self.permissions for p in perms):
            raise ForbiddenError(
                f"Internal tool denied: caller '{self.actor}' lacks required permission.",
                details={"required_any_of": list(perms)},
            )


def verify_internal_service(request: Request) -> InternalCallerScope:
    """Fail-closed service-to-service auth for /internal/v1/*."""
    expected = os.getenv("AGENT_SERVICE_TOKEN", "").strip()
    provided = (request.headers.get("X-Service-Token") or "").strip()
    if not expected or not hmac.compare_digest(provided, expected):
        raise UnauthorizedError("Valid X-Service-Token required for internal tool gateway.")

    actor = (request.headers.get("X-Caller-Actor") or "agent-service").strip() or "agent-service"
    raw_perms = request.headers.get("X-Caller-Permissions") or ""
    perms = frozenset(p.strip() for p in raw_perms.split(",") if p.strip())
    return InternalCallerScope(actor=actor, permissions=perms)


InternalScope = Annotated[InternalCallerScope, Depends(verify_internal_service)]


@router.get("/finance/facts")
async def internal_finance_facts(
    request: Request,
    scope: InternalScope,
    basis: str = Query(default="actual"),
    for_external_use: bool = Query(default=False),
    opening_cash: str = Query(default="0"),
) -> dict[str, Any]:
    """Return deterministic company financial metrics for an authorized caller."""
    scope.require_any("finance.read")
    try:
        opening = Decimal(opening_cash)
    except InvalidOperation as exc:
        raise ValidationError(f"Invalid opening_cash decimal: {opening_cash!r}") from exc

    session_maker = getattr(request.app.state, "session_maker", None)
    if session_maker is None:
        return {"available": False, "figures": {}, "warnings": ["Session maker unavailable"]}

    from src.ai_engine.skills.context import _facts_from_metrics
    from src.finance.service import FinancialService

    async with session_maker() as session:
        fin = FinancialService(session)
        metrics = await fin.latest_metrics(
            opening_cash=opening,
            basis=basis,
            approved_only=for_external_use,
        )
    logger.info(
        "internal.tool.finance_facts",
        actor=scope.actor,
        basis=basis,
        for_external_use=for_external_use,
    )
    if metrics is None:
        return {"available": False, "basis": basis, "figures": {}}

    facts = _facts_from_metrics(
        metrics,
        basis=basis,
        approved_only=for_external_use,
        currency="INR",
    )
    return {
        "available": True,
        "as_of_month": facts.as_of_month,
        "basis": str(facts.basis),
        "approved_only": facts.approved_only,
        "currency": facts.currency,
        "is_publishable": facts.is_publishable,
        "figures": dict(facts.figures),
    }


@router.get("/company/profile")
async def internal_company_profile(
    request: Request,
    scope: InternalScope,
) -> dict[str, Any]:
    """Return curated company profile facts for an authorized caller."""
    scope.require_any("fundraising.read", "sales.read", "agents.read")
    session_maker = getattr(request.app.state, "session_maker", None)
    if session_maker is None:
        return {"company_name": "Aerora Dynamics Private Limited", "facts": []}

    from src.company.service import list_facts

    async with session_maker() as session:
        facts = await list_facts(session)
    logger.info("internal.tool.company_profile", actor=scope.actor, fact_count=len(facts))
    return {
        "company_name": "Aerora Dynamics Private Limited",
        "facts": [
            {
                "key": f.key,
                "label": f.label,
                "value": f.value,
                "status": f.status.value if hasattr(f.status, "value") else str(f.status),
                "as_of": str(f.as_of) if f.as_of else None,
            }
            for f in facts
        ],
    }


@router.get("/campaigns/{campaign_id}/summary")
async def internal_campaign_summary(
    campaign_id: int,
    request: Request,
    scope: InternalScope,
) -> dict[str, Any]:
    """Return curated email campaign summary metrics for an authorized caller."""
    scope.require_any("sales.read", "fundraising.read")
    session_maker = getattr(request.app.state, "session_maker", None)
    if session_maker is None:
        return {"campaign_id": campaign_id, "available": False}

    from src.platform.modules.campaigns.repository import (
        SqlAlchemyCampaignRepository,
        SqlAlchemyCampaignTrackingRepository,
        SqlAlchemySuppressionRepository,
    )
    from src.platform.modules.campaigns.service import (
        CampaignService,
        CampaignTrackingService,
        SuppressionService,
    )

    container = request.app.state.platform_container
    async with session_maker() as session:
        campaigns = CampaignService(SqlAlchemyCampaignRepository(session))
        suppressions = SuppressionService(SqlAlchemySuppressionRepository(session))
        tracking = CampaignTrackingService(
            campaigns=campaigns,
            tracking_repo=SqlAlchemyCampaignTrackingRepository(session),
            suppressions=suppressions,
            mail_sender=container.resolve_mail_sender(),
        )
        analytics = await tracking.get_analytics(campaign_id)
    logger.info("internal.tool.campaign_summary", actor=scope.actor, campaign_id=campaign_id)
    return {
        "campaign_id": analytics["campaign_id"],
        "campaign_name": analytics["campaign_name"],
        "state": analytics["state"],
        "summary": analytics["summary"],
    }
