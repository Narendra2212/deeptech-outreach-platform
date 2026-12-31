"""Thin FastAPI Router for Unified Agent Orchestration (/api/v2/agents/*).

Follows Postiz's strict layering:
    DTO >> PoliciesGuard (require_policy) >> AgentServiceClient (Circuit Breaker) >> AgentOrchestrator

Attaches authoritative FinancialFacts from Core Platform's deterministic
FinancialService when requested (so apps/agent_service never touches SQLAlchemy).
"""

from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from packages.contracts.agents import (
    AgentRunRequest,
    AgentRunResponse,
    FinancialFactsDTO,
)
from src.config.constants import FinancialBasis
from src.dashboard.backend.deps import Session
from src.platform.errors import ValidationError
from src.platform.fx.container import PlatformContainer
from src.platform.security.policies import Action, CurrentActor, Section, require_policy

router = APIRouter(prefix="/api/v2/agents", tags=["agents-v2"])


def _container(request: Request) -> PlatformContainer:
    return request.app.state.platform_container


class RunAgentDTO(BaseModel):
    goal: str = Field(min_length=2, max_length=6000)
    character: str | None = None
    skill: str | None = None
    pack: str | None = None
    opening_cash: str | None = None
    basis: FinancialBasis = FinancialBasis.ACTUAL
    for_external_use: bool = False
    extra_context: dict[str, Any] = Field(default_factory=dict)
    max_steps: int = Field(default=6, ge=1, le=12)


class PersonasListResponse(BaseModel):
    total: int
    items: list[dict[str, Any]] = Field(default_factory=list)


class SkillsListResponse(BaseModel):
    packs: list[str] = Field(default_factory=list)
    total: int = 0
    items: list[dict[str, Any]] = Field(default_factory=list)


class ToolsListResponse(BaseModel):
    total: int = 0
    items: list[dict[str, Any]] = Field(default_factory=list)


class ProvidersListResponse(BaseModel):
    active: dict[str, Any] = Field(default_factory=dict)
    providers: list[dict[str, Any]] = Field(default_factory=list)


@router.get(
    "/personas",
    response_model=PersonasListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.AGENTS))],
)
async def list_personas(request: Request) -> PersonasListResponse:
    items = await _container(request).agent_client.list_characters()
    return PersonasListResponse(total=len(items), items=[c.model_dump() for c in items])


@router.get(
    "/skills",
    response_model=SkillsListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.AGENTS))],
)
async def list_skills(
    request: Request,
    pack: str | None = Query(default=None),
) -> SkillsListResponse:
    data = await _container(request).agent_client.list_skills(pack=pack)
    return SkillsListResponse(**data)


@router.get(
    "/tools",
    response_model=ToolsListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.AGENTS))],
)
async def list_tools(request: Request) -> ToolsListResponse:
    data = await _container(request).agent_client.list_tools()
    return ToolsListResponse(**data)


@router.get(
    "/providers",
    response_model=ProvidersListResponse,
    dependencies=[Depends(require_policy(Action.READ, Section.AGENTS))],
)
async def list_providers(request: Request) -> ProvidersListResponse:
    data = await _container(request).agent_client.list_providers()
    return ProvidersListResponse(**data)


@router.post(
    "/run",
    response_model=AgentRunResponse,
    dependencies=[Depends(require_policy(Action.AI_RUN, Section.AGENTS))],
)
async def run_agent(
    dto: RunAgentDTO,
    request: Request,
    actor: CurrentActor,
) -> AgentRunResponse:
    """Invoke the decoupled AgentOrchestrator without holding a DB transaction open during LLM calls."""
    facts_dto: FinancialFactsDTO | None = None
    if dto.opening_cash is not None:
        try:
            opening_cash = Decimal(dto.opening_cash)
        except InvalidOperation as exc:
            raise ValidationError(f"opening_cash is not a valid decimal: {dto.opening_cash!r}") from exc

        from src.ai_engine.skills.context import _facts_from_metrics
        from src.finance.service import FinancialService

        # Short-lived read session: strictly closed BEFORE calling external agent-service HTTP.
        async with request.app.state.session_maker() as session:
            fin_service = FinancialService(session)
            metrics = await fin_service.latest_metrics(
                opening_cash=opening_cash,
                basis=dto.basis,
                approved_only=dto.for_external_use,
            )
        if metrics is not None:
            facts = _facts_from_metrics(
                metrics,
                basis=dto.basis,
                approved_only=dto.for_external_use,
                currency="INR",
            )
            facts_dto = FinancialFactsDTO(
                as_of_month=facts.as_of_month,
                basis=str(facts.basis),
                approved_only=facts.approved_only,
                currency=facts.currency,
                is_publishable=facts.is_publishable,
                figures=dict(facts.figures),
            )

    req = AgentRunRequest(
        trace_id=getattr(request.state, "request_id", None) or uuid.uuid4().hex,
        goal=dto.goal,
        character=dto.character,
        skill=dto.skill,
        pack=dto.pack,
        caller_actor=actor.actor_id,
        caller_permissions=sorted(actor.permissions),
        financial_facts=facts_dto,
        extra_context=dto.extra_context,
        for_external_use=dto.for_external_use,
        max_steps=dto.max_steps,
    )
    container = _container(request)
    from src.platform.guardrails.pipeline import ActionPolicy

    perm = next(
        (p for p in ("agents.run", "sales.write", "fundraising.write", "finance.read") if actor.can(p)),
        "agents.run",
    )
    container.guardrails.check_pre(
        actor=actor,
        policy=ActionPolicy(
            action="agents.run",
            required_permission=perm,
            allow_agent=True,
        ),
        estimated_tokens=max(800, dto.max_steps * 400),
    )
    resp = await container.agent_client.run_agent(req)
    container.guardrails.record_tokens(resp.tokens_used)
    return resp
