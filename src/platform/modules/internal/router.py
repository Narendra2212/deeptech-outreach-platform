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

from src.config.settings import get_settings
from src.integrations.mail_client import (
    active_mail_provider,
    configured_sender_address,
    is_mail_configured,
)
from src.platform.errors import ForbiddenError, UnauthorizedError, ValidationError
from src.utils.logging import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/internal/v1", tags=["internal-tool-gateway"])


@dataclass(frozen=True, slots=True)
class InternalCallerScope:
    actor: str
    permissions: frozenset[str]

    def can(self, perm: str) -> bool:
        return perm in self.permissions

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


def _studio_role_for_permissions(perms: frozenset[str]) -> str | None:
    """Map Core Platform RBAC permissions to a Content Studio role (no content_studio import)."""
    if "admin.write" in perms:
        return "owner"
    if "marketing.approve" in perms:
        return "admin" if "settings.write" in perms else "manager"
    if "marketing.write" in perms:
        return "editor"
    return "viewer" if "marketing.read" in perms else None


@router.get("/sessions/{session_id}/studio-role")
async def internal_session_studio_role(
    session_id: int,
    request: Request,
    scope: InternalScope,
) -> dict[str, Any]:
    """Verify a Core Platform session is live and return its effective Content Studio role."""
    session_maker = getattr(request.app.state, "session_maker", None)
    if session_maker is None:
        return {"active": False, "role": None}

    from src.core.identity import IdentityService

    async with session_maker() as session:
        principal = await IdentityService(session).resolve_session(session_id)

    if principal is None or principal.must_add_second_step:
        return {"active": False, "role": None}

    role = _studio_role_for_permissions(frozenset(principal.permissions))
    logger.info(
        "internal.tool.studio_role",
        actor=scope.actor,
        session_id=session_id,
        active=role is not None,
    )
    return {"active": role is not None, "role": role}


@router.get("/workspace/snapshot")
async def internal_workspace_snapshot(
    request: Request,
    scope: InternalScope,
) -> dict[str, Any]:
    """Coarse-grained workspace briefing scoped strictly to the caller's permissions."""
    settings = get_settings()
    mail_ready = is_mail_configured(settings)
    mail_readiness = {
        "ready": mail_ready,
        "provider": active_mail_provider(settings),
        "sender": configured_sender_address(settings) if mail_ready else None,
        "cooldown_days": settings.outreach_cooldown_days,
        "v2_dispatch_enabled": bool(settings.campaigns_v2_dispatch_enabled),
    }

    campaigns_section: dict[str, Any] = {"available": False, "total": 0, "recent": []}
    crm_counts: dict[str, Any] = {"available": False}
    investor_counts: dict[str, Any] = {"available": False}

    session_maker = getattr(request.app.state, "session_maker", None)
    if session_maker is not None:
        from sqlalchemy import func, select

        async with session_maker() as session:
            # 1. Campaigns summary (scoped by audience permission)
            audiences = []
            if scope.can("sales.read"):
                audiences.append("customers")
            if scope.can("fundraising.read"):
                audiences.append("investors")
            if audiences:
                from src.platform.modules.campaigns.repositories import SqlAlchemyCampaignRepository

                repo = SqlAlchemyCampaignRepository(session)
                recent, total = await repo.list_campaigns(audiences=audiences, limit=5)
                campaigns_section = {
                    "available": True,
                    "total": total,
                    "recent": [
                        {
                            "id": c.id,
                            "name": c.name,
                            "audience": c.audience,
                            "state": c.state,
                            "daily_limit": c.daily_limit,
                        }
                        for c in recent
                    ],
                }

            # 2. CRM counts
            if scope.can("sales.read"):
                from src.sales.models import SalesAccount, SalesContact, SalesLead

                acct_n = await session.scalar(select(func.count(SalesAccount.id))) or 0
                contact_n = await session.scalar(select(func.count(SalesContact.id))) or 0
                lead_n = await session.scalar(select(func.count(SalesLead.id))) or 0
                crm_counts = {
                    "available": True,
                    "accounts": int(acct_n),
                    "contacts": int(contact_n),
                    "leads": int(lead_n),
                }

            # 3. Investor counts
            if scope.can("fundraising.read"):
                from src.database.models import InvestorFirm, InvestorPerson, InvestorTarget

                firm_n = await session.scalar(select(func.count(InvestorFirm.id))) or 0
                person_n = await session.scalar(select(func.count(InvestorPerson.id))) or 0
                target_n = await session.scalar(select(func.count(InvestorTarget.id))) or 0
                investor_counts = {
                    "available": True,
                    "firms": int(firm_n),
                    "people": int(person_n),
                    "targets": int(target_n),
                }

    logger.info("internal.tool.workspace_snapshot", actor=scope.actor)
    return {
        "company_name": "Aerora Dynamics Private Limited",
        "permissions_applied": sorted(scope.permissions),
        "mail_readiness": mail_readiness,
        "campaigns": campaigns_section,
        "crm": crm_counts,
        "investors": investor_counts,
    }


@router.get("/campaigns")
async def internal_list_campaigns(
    request: Request,
    scope: InternalScope,
    limit: int = Query(default=15, ge=1, le=50),
) -> dict[str, Any]:
    """List recent campaigns visible to the caller's audience permissions."""
    scope.require_any("sales.read", "fundraising.read")
    audiences = []
    if scope.can("sales.read"):
        audiences.append("customers")
    if scope.can("fundraising.read"):
        audiences.append("investors")

    session_maker = getattr(request.app.state, "session_maker", None)
    if session_maker is None:
        return {"total": 0, "items": []}

    from src.platform.modules.campaigns.repositories import SqlAlchemyCampaignRepository

    async with session_maker() as session:
        repo = SqlAlchemyCampaignRepository(session)
        items, total = await repo.list_campaigns(audiences=audiences, limit=limit)

    logger.info("internal.tool.list_campaigns", actor=scope.actor, total=total)
    return {
        "total": total,
        "items": [
            {
                "id": c.id,
                "name": c.name,
                "audience": c.audience,
                "state": c.state,
                "sender_name": c.sender_name,
                "daily_limit": c.daily_limit,
                "steps_count": len(c.steps),
            }
            for c in items
        ],
    }


@router.get("/crm/search")
async def internal_search_crm(
    request: Request,
    scope: InternalScope,
    q: str = Query(min_length=1, max_length=120),
    limit: int = Query(default=10, ge=1, le=20),
) -> dict[str, Any]:
    """Search Sales accounts & contacts for callers holding sales.read."""
    scope.require_any("sales.read")
    session_maker = getattr(request.app.state, "session_maker", None)
    if session_maker is None:
        return {"query": q, "accounts": [], "contacts": []}

    from sqlalchemy import or_, select
    from src.sales.models import SalesAccount, SalesContact

    needle = f"%{q.strip().lower()}%"
    async with session_maker() as session:
        accts = (
            await session.scalars(
                select(SalesAccount)
                .where(
                    or_(
                        SalesAccount.normalized_name.like(needle),
                        SalesAccount.domain.ilike(needle),
                        SalesAccount.industry.ilike(needle),
                    )
                )
                .limit(limit)
            )
        ).all()
        contacts = (
            await session.scalars(
                select(SalesContact)
                .where(
                    or_(
                        SalesContact.full_name.ilike(needle),
                        SalesContact.email.ilike(needle),
                        SalesContact.title.ilike(needle),
                    )
                )
                .limit(limit)
            )
        ).all()

    logger.info("internal.tool.crm_search", actor=scope.actor, matches=len(accts) + len(contacts))
    return {
        "query": q,
        "accounts": [
            {
                "id": a.id,
                "name": a.name,
                "domain": a.domain,
                "industry": a.industry,
                "city": a.city,
                "kind": a.kind.value if hasattr(a.kind, "value") else str(a.kind),
            }
            for a in accts
        ],
        "contacts": [
            {
                "id": c.id,
                "account_id": c.account_id,
                "full_name": c.full_name,
                "title": c.title,
                "email": c.email,
            }
            for c in contacts
        ],
    }


@router.get("/investors/search")
async def internal_search_investors(
    request: Request,
    scope: InternalScope,
    q: str = Query(min_length=1, max_length=120),
    limit: int = Query(default=10, ge=1, le=20),
) -> dict[str, Any]:
    """Search Investor firms & people for callers holding fundraising.read."""
    scope.require_any("fundraising.read")
    session_maker = getattr(request.app.state, "session_maker", None)
    if session_maker is None:
        return {"query": q, "firms": [], "people": []}

    from sqlalchemy import or_, select
    from src.database.models import InvestorFirm, InvestorPerson

    needle = f"%{q.strip().lower()}%"
    async with session_maker() as session:
        firms = (
            await session.scalars(
                select(InvestorFirm)
                .where(
                    or_(
                        InvestorFirm.normalized_name.like(needle),
                        InvestorFirm.website.ilike(needle),
                        InvestorFirm.headquarters.ilike(needle),
                        InvestorFirm.description.ilike(needle),
                    )
                )
                .limit(limit)
            )
        ).all()
        people = (
            await session.scalars(
                select(InvestorPerson)
                .where(
                    or_(
                        InvestorPerson.normalized_name.like(needle),
                        InvestorPerson.work_email.ilike(needle),
                        InvestorPerson.title.ilike(needle),
                    )
                )
                .limit(limit)
            )
        ).all()

    logger.info(
        "internal.tool.investors_search",
        actor=scope.actor,
        matches=len(firms) + len(people),
    )
    return {
        "query": q,
        "firms": [
            {
                "id": f.id,
                "name": f.name,
                "website": f.website,
                "investor_type": f.investor_type,
                "headquarters": f.headquarters,
            }
            for f in firms
        ],
        "people": [
            {
                "id": p.id,
                "firm_id": p.firm_id,
                "full_name": p.full_name,
                "title": p.title,
                "email": p.work_email,
                "city": p.city,
            }
            for p in people
        ],
    }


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
