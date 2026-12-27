"""Versioned Pydantic v2 contracts for the Unified Agent Orchestrator, Skills & Tools.

Pure data contracts only — ZERO SQLAlchemy, ZERO FastAPI imports.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from packages.contracts.outreach import GuardrailIssueDTO, JellySignalDTO, StrictContract


class FinancialFactsDTO(StrictContract):
    """Authoritative financial figures computed by the core platform's deterministic engine."""

    as_of_month: str
    basis: str = "actual"
    approved_only: bool = True
    currency: str = "INR"
    is_publishable: bool = False
    figures: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class ToolTraceDTO(StrictContract):
    """One recorded tool invocation inside an orchestrated agent run."""

    step: int
    tool_name: str
    side_effect: Literal["read", "draft_write", "external_action"] = "read"
    arguments: dict[str, Any] = Field(default_factory=dict)
    ok: bool = True
    output_preview: str = ""
    error: str | None = None
    duration_ms: int = 0


class ProposedActionDTO(StrictContract):
    """Emitted when an agent requests an external_action tool — pauses for HITL approval."""

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    reason: str = "Requires explicit human approval before executing external side effects."


class AgentRunRequest(StrictContract):
    """Unified request to invoke ANY persona + skill + tool loop via AgentOrchestrator."""

    trace_id: str = Field(min_length=1, max_length=128)
    goal: str = Field(min_length=2, max_length=6000)
    character: str | None = None  # Auto-routed to jelly/scout/ledger/atlas when omitted
    skill: str | None = None  # Explicitly requested skill name, or auto-selected
    pack: str | None = None  # Optional pack constraint ("cfo", "fundraising", "investor_relations", "investor_research")
    caller_actor: str = "operator"
    caller_permissions: list[str] = Field(default_factory=list)
    financial_facts: FinancialFactsDTO | None = None
    extra_context: dict[str, Any] = Field(default_factory=dict)
    for_external_use: bool = False
    max_steps: int = Field(default=6, ge=1, le=12)
    max_tokens: int = Field(default=1600, ge=128, le=8000)


class AgentRunResponse(StrictContract):
    """Full traceable response returned by AgentOrchestrator."""

    trace_id: str
    status: Literal["completed", "refused", "awaiting_approval", "error"]
    character: str
    skill_used: str | None = None
    pack_used: str | None = None
    output: str = ""
    refusal_reason: str | None = None
    proposed_action: ProposedActionDTO | None = None
    tool_trace: list[ToolTraceDTO] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    guardrail_issues: list[GuardrailIssueDTO] = Field(default_factory=list)
    is_publishable: bool = False  # Always False on fresh draft (HITL required)
    tokens_used: int = 0
    provider: str = "unknown"
    model: str = "unknown"
    jelly: JellySignalDTO = Field(default_factory=JellySignalDTO)


class LLMCompleteRequest(StrictContract):
    """Stateless completion bridge so legacy agents route through LLMProviderManager."""

    trace_id: str = Field(min_length=1, max_length=128)
    system_prompt: str = ""
    user_prompt: str = Field(min_length=1, max_length=60_000)
    max_tokens: int = Field(default=2000, ge=64, le=8000)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)


class LLMCompleteResponse(StrictContract):
    trace_id: str
    text: str
    tokens_used: int = 0
    provider: str
    model: str
