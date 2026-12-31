"""Platform HTTP Proxy Tools — fetch authoritative workspace/CRM/finance data without SQLAlchemy.

In standalone microservice mode, these call Core Platform's internal API
(``/internal/v1/*``) with ``X-Service-Token`` and forwarded caller permissions.
If authoritative facts were already attached to the run request, they serve them
directly with zero extra round-trip.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
from pydantic import BaseModel, Field

from apps.agent_service.tools.base import (
    PlatformBridgePort,
    ToolAbstract,
    ToolExecutionContext,
    register_tool,
)


class HttpPlatformBridge:
    """HTTP implementation of :class:`PlatformBridgePort` talking to Core Platform."""

    def __init__(
        self,
        base_url: str | None = None,
        service_token: str | None = None,
        timeout_s: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = (base_url or os.getenv("CORE_API_URL", "http://api:8000")).rstrip("/")
        self._token = service_token if service_token is not None else os.getenv("AGENT_SERVICE_TOKEN", "")
        self._timeout_s = timeout_s
        self._transport = transport

    def _headers(
        self,
        caller_actor: str,
        caller_permissions: list[str],
        trace_id: str | None = None,
    ) -> dict[str, str]:
        headers = {
            "X-Caller-Actor": caller_actor,
            "X-Caller-Permissions": ",".join(caller_permissions),
        }
        if self._token:
            headers["X-Service-Token"] = self._token
        if trace_id:
            headers["X-Request-Id"] = trace_id
        return headers

    async def get_workspace_snapshot(
        self,
        *,
        caller_actor: str,
        caller_permissions: list[str],
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self._timeout_s, transport=self._transport) as client:
            resp = await client.get(
                f"{self._base_url}/internal/v1/workspace/snapshot",
                headers=self._headers(caller_actor, caller_permissions),
            )
            resp.raise_for_status()
            return resp.json()

    async def list_campaigns(
        self,
        *,
        caller_actor: str,
        caller_permissions: list[str],
        limit: int = 15,
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self._timeout_s, transport=self._transport) as client:
            resp = await client.get(
                f"{self._base_url}/internal/v1/campaigns",
                params={"limit": limit},
                headers=self._headers(caller_actor, caller_permissions),
            )
            resp.raise_for_status()
            return resp.json()

    async def search_crm(
        self,
        *,
        query: str,
        caller_actor: str,
        caller_permissions: list[str],
        limit: int = 10,
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self._timeout_s, transport=self._transport) as client:
            resp = await client.get(
                f"{self._base_url}/internal/v1/crm/search",
                params={"q": query, "limit": limit},
                headers=self._headers(caller_actor, caller_permissions),
            )
            resp.raise_for_status()
            return resp.json()

    async def search_investors(
        self,
        *,
        query: str,
        caller_actor: str,
        caller_permissions: list[str],
        limit: int = 10,
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self._timeout_s, transport=self._transport) as client:
            resp = await client.get(
                f"{self._base_url}/internal/v1/investors/search",
                params={"q": query, "limit": limit},
                headers=self._headers(caller_actor, caller_permissions),
            )
            resp.raise_for_status()
            return resp.json()

    async def get_financial_facts(
        self,
        *,
        caller_actor: str,
        caller_permissions: list[str],
        basis: str = "actual",
        for_external_use: bool = False,
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self._timeout_s, transport=self._transport) as client:
            resp = await client.get(
                f"{self._base_url}/internal/v1/finance/facts",
                params={"basis": basis, "for_external_use": str(for_external_use).lower()},
                headers=self._headers(caller_actor, caller_permissions),
            )
            resp.raise_for_status()
            return resp.json()

    async def get_company_profile(
        self,
        *,
        caller_actor: str,
        caller_permissions: list[str],
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self._timeout_s, transport=self._transport) as client:
            resp = await client.get(
                f"{self._base_url}/internal/v1/company/profile",
                headers=self._headers(caller_actor, caller_permissions),
            )
            resp.raise_for_status()
            return resp.json()

    async def get_campaign_summary(
        self,
        *,
        campaign_id: int,
        caller_actor: str,
        caller_permissions: list[str],
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self._timeout_s, transport=self._transport) as client:
            resp = await client.get(
                f"{self._base_url}/internal/v1/campaigns/{campaign_id}/summary",
                headers=self._headers(caller_actor, caller_permissions),
            )
            resp.raise_for_status()
            return resp.json()


class GetWorkspaceSnapshotInput(BaseModel):
    include_campaigns: bool = Field(
        default=True,
        description="Include live campaign status, mail readiness, CRM & investor counts.",
    )


@register_tool
class GetWorkspaceSnapshotTool(ToolAbstract):
    name = "get_workspace_snapshot"
    description = (
        "Fetch a live overview of the user's Aerora workspace: outbound mail readiness, "
        "active campaigns, and CRM/investor pipeline counts (scoped to caller permissions)."
    )
    input_schema = GetWorkspaceSnapshotInput
    side_effect = "read"

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        del args
        if ctx.platform_bridge is not None:
            return await ctx.platform_bridge.get_workspace_snapshot(
                caller_actor=ctx.caller_actor,
                caller_permissions=sorted(ctx.caller_permissions),
            )
        return {
            "company_name": "Aerora Dynamics Private Limited",
            "available": False,
            "note": "Platform bridge not configured.",
        }


class ListCampaignsInput(BaseModel):
    limit: int = Field(default=10, ge=1, le=50, description="Max recent campaigns to list.")


@register_tool
class ListCampaignsTool(ToolAbstract):
    name = "list_campaigns"
    description = "List recent email outreach campaigns with ID, name, audience, state, and daily cap."
    input_schema = ListCampaignsInput
    side_effect = "read"
    required_permissions = ("sales.read", "fundraising.read")

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        assert isinstance(args, ListCampaignsInput)
        if ctx.platform_bridge is not None:
            return await ctx.platform_bridge.list_campaigns(
                caller_actor=ctx.caller_actor,
                caller_permissions=sorted(ctx.caller_permissions),
                limit=args.limit,
            )
        return {"total": 0, "items": []}


class SearchCrmInput(BaseModel):
    query: str = Field(min_length=1, max_length=120, description="Account name, domain, contact name, or email.")
    limit: int = Field(default=10, ge=1, le=20)


@register_tool
class SearchCrmTool(ToolAbstract):
    name = "search_crm"
    description = "Search B2B sales accounts and contacts in the CRM database."
    input_schema = SearchCrmInput
    side_effect = "read"
    required_permissions = ("sales.read",)

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        assert isinstance(args, SearchCrmInput)
        if ctx.platform_bridge is not None:
            return await ctx.platform_bridge.search_crm(
                query=args.query,
                caller_actor=ctx.caller_actor,
                caller_permissions=sorted(ctx.caller_permissions),
                limit=args.limit,
            )
        return {"query": args.query, "accounts": [], "contacts": []}


class SearchInvestorsInput(BaseModel):
    query: str = Field(min_length=1, max_length=120, description="VC firm name, website, partner name, or email.")
    limit: int = Field(default=10, ge=1, le=20)


@register_tool
class SearchInvestorsTool(ToolAbstract):
    name = "search_investors"
    description = "Search venture capital firms and investor contacts in the fundraising database."
    input_schema = SearchInvestorsInput
    side_effect = "read"
    required_permissions = ("fundraising.read",)

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        assert isinstance(args, SearchInvestorsInput)
        if ctx.platform_bridge is not None:
            return await ctx.platform_bridge.search_investors(
                query=args.query,
                caller_actor=ctx.caller_actor,
                caller_permissions=sorted(ctx.caller_permissions),
                limit=args.limit,
            )
        return {"query": args.query, "firms": [], "people": []}


class GetFinancialFactsInput(BaseModel):
    basis: str = Field(default="actual", description="Financial basis: actual, forecast, or budget.")
    for_external_use: bool = Field(
        default=False,
        description="Set true when preparing investor updates, board packs, or external documents.",
    )


@register_tool
class GetFinancialFactsTool(ToolAbstract):
    name = "get_financial_facts"
    description = "Fetch authoritative deterministic company financial figures (revenue, burn, cash, runway) with provenance."
    input_schema = GetFinancialFactsInput
    side_effect = "read"
    required_permissions = ("finance.read",)

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        assert isinstance(args, GetFinancialFactsInput)
        if ctx.financial_facts is not None:
            return ctx.financial_facts.model_dump()
        if ctx.platform_bridge is not None:
            return await ctx.platform_bridge.get_financial_facts(
                caller_actor=ctx.caller_actor,
                caller_permissions=sorted(ctx.caller_permissions),
                basis=args.basis,
                for_external_use=args.for_external_use,
            )
        return {
            "available": False,
            "note": "No authoritative financial facts attached or platform bridge configured.",
        }


class GetCompanyProfileInput(BaseModel):
    include_claims: bool = Field(default=True, description="Include verified product claims.")


@register_tool
class GetCompanyProfileTool(ToolAbstract):
    name = "get_company_profile"
    description = "Fetch verified Aerora Dynamics company profile facts, sectors, TRL, and approved claims."
    input_schema = GetCompanyProfileInput
    side_effect = "read"

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        del args
        if "company_profile" in ctx.extra_context:
            return dict(ctx.extra_context["company_profile"])
        if ctx.platform_bridge is not None:
            return await ctx.platform_bridge.get_company_profile(
                caller_actor=ctx.caller_actor,
                caller_permissions=sorted(ctx.caller_permissions),
            )
        return {
            "company_name": "Aerora Dynamics Private Limited",
            "note": "No extended company profile attached to this run.",
        }


class GetCampaignSummaryInput(BaseModel):
    campaign_id: int = Field(ge=1, description="Campaign ID to inspect.")


@register_tool
class GetCampaignSummaryTool(ToolAbstract):
    name = "get_campaign_summary"
    description = "Fetch recipient counts, sent/revert stats, and sequence steps for an email campaign."
    input_schema = GetCampaignSummaryInput
    side_effect = "read"
    required_permissions = ("sales.read", "fundraising.read")

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        assert isinstance(args, GetCampaignSummaryInput)
        if ctx.platform_bridge is not None:
            return await ctx.platform_bridge.get_campaign_summary(
                campaign_id=args.campaign_id,
                caller_actor=ctx.caller_actor,
                caller_permissions=sorted(ctx.caller_permissions),
            )
        return {"campaign_id": args.campaign_id, "available": False}
