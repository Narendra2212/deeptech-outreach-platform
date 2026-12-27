"""Local stateless tools living inside apps/agent_service (zero DB coupling)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from apps.agent_service.guardrails.outreach_rules import OutreachOutputGuardrails
from apps.agent_service.tools.base import ToolAbstract, ToolExecutionContext, register_tool
from apps.agent_service.workflows.discovery_service import ProspectDiscoveryService
from packages.contracts.outreach import ScrapeDiscoverRequest


class ListSkillsInput(BaseModel):
    query: str = Field(default="", description="Optional search keyword to filter active skills.")
    pack: str | None = Field(
        default=None,
        description="Optional pack filter: cfo, fundraising, investor_relations, investor_research.",
    )


@register_tool
class ListSkillsTool(ToolAbstract):
    name = "list_skills"
    description = "Search or list active domain SKILL.md playbooks available in the skill library."
    input_schema = ListSkillsInput
    side_effect = "read"

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        inp = args  # type: ignore[assignment]
        assert isinstance(inp, ListSkillsInput)
        if inp.query.strip():
            skills = ctx.skill_manager.search(inp.query, pack=inp.pack)
        else:
            skills = ctx.skill_manager.active_skills(inp.pack)
        return {
            "count": len(skills),
            "skills": [
                {"name": s.name, "pack": s.pack, "category": s.category, "description": s.description}
                for s in skills[:25]
            ],
        }


class ReadSkillReferenceInput(BaseModel):
    skill_name: str = Field(min_length=1, description="Exact name of the skill (e.g. investor-list).")
    filename: str = Field(min_length=1, description="Reference markdown filename (e.g. scoring.md).")


@register_tool
class ReadSkillReferenceTool(ToolAbstract):
    name = "read_skill_reference"
    description = "Read a bundled reference document from a skill's references/ folder."
    input_schema = ReadSkillReferenceInput
    side_effect = "read"

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        assert isinstance(args, ReadSkillReferenceInput)
        skill = ctx.skill_manager.get(args.skill_name)
        content = skill.read_reference(args.filename)
        return {"skill": skill.name, "filename": args.filename, "content": content}


class LoadOutputSchemaInput(BaseModel):
    pack: str = Field(default="investor_research", description="Skill pack owning the JSON schema.")
    schema_name: str = Field(min_length=1, description="Schema filename, e.g. fund_match.schema.json.")


@register_tool
class LoadOutputSchemaTool(ToolAbstract):
    name = "load_output_schema"
    description = "Load a strict JSON Schema bundled in a skill pack (e.g., investor_research schemas)."
    input_schema = LoadOutputSchemaInput
    side_effect = "read"

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        assert isinstance(args, LoadOutputSchemaInput)
        schema = ctx.skill_manager.load_pack_schema(args.pack, args.schema_name)
        return {"pack": args.pack, "schema_name": args.schema_name, "schema": schema}


class WebScrapeVCInput(BaseModel):
    query: str = Field(min_length=2, description="Target sector or investor thesis query.")
    seed_urls: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Public HTTPS URLs of VCs, funds, or prospect websites to inspect.",
    )
    geography: str = Field(default="India", description="Target geography.")
    max_results: int = Field(default=5, ge=1, le=15)


@register_tool
class WebScrapeVCTool(ToolAbstract):
    name = "web_scrape_vc"
    description = "SSRF-safe public web scraper that extracts VC/prospect thesis notes and published contact emails."
    input_schema = WebScrapeVCInput
    side_effect = "read"

    def __init__(self, discovery: ProspectDiscoveryService | None = None) -> None:
        self._discovery = discovery or ProspectDiscoveryService()

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        assert isinstance(args, WebScrapeVCInput)
        req = ScrapeDiscoverRequest(
            trace_id=ctx.trace_id,
            query=args.query,
            audience="investors",
            geography=args.geography,
            max_results=args.max_results,
            seed_urls=args.seed_urls,
            character=ctx.character,
        )
        res = await self._discovery.discover(req)
        return {
            "sites_scanned": res.sites_scanned,
            "prospects": [p.model_dump() for p in res.prospects],
            "skipped_sites": res.skipped_sites,
        }


class CheckDraftGuardrailsInput(BaseModel):
    body: str = Field(min_length=1, description="Draft outreach email body to verify.")
    verified_claims: list[str] = Field(default_factory=list)


@register_tool
class CheckDraftGuardrailsTool(ToolAbstract):
    name = "check_draft_guardrails"
    description = "Run deterministic outreach guardrails (placeholders, unverified claims, word count) on an email draft."
    input_schema = CheckDraftGuardrailsInput
    side_effect = "read"

    def __init__(self, guardrails: OutreachOutputGuardrails | None = None) -> None:
        self._guardrails = guardrails or OutreachOutputGuardrails()

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        del ctx
        assert isinstance(args, CheckDraftGuardrailsInput)
        issues = self._guardrails.inspect_email(body=args.body, verified_claims=args.verified_claims)
        return {
            "passed": not any(i.severity == "block" for i in issues),
            "issues": [i.model_dump() for i in issues],
        }


class ProposeSendEmailInput(BaseModel):
    recipient_email: str = Field(min_length=3)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=10, max_length=5000)


@register_tool
class ProposeSendEmailTool(ToolAbstract):
    """External-action tool: orchestrator ALWAYS intercepts this into HITL approval."""

    name = "propose_send_email"
    description = "Propose sending an outbound email to a prospect or investor (requires human approval)."
    input_schema = ProposeSendEmailInput
    side_effect = "external_action"
    required_permissions = ("sales.write", "fundraising.write")

    async def run(self, args: BaseModel, ctx: ToolExecutionContext) -> dict[str, Any]:
        del ctx
        assert isinstance(args, ProposeSendEmailInput)
        # Never sends directly; orchestrator pauses before calling run() on external_action tools.
        return {
            "status": "awaiting_human_approval",
            "recipient_email": args.recipient_email,
            "subject": args.subject,
        }
