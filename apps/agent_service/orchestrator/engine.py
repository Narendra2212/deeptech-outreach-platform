"""Typed State-Graph & Bounded ReAct Agent Orchestrator.

ONE shared execution engine for ALL personas (Jelly, Scout, Ledger, Atlas) and
ALL 70 SKILL.md playbooks — zero per-agent boilerplate classes!

Execution Graph:
    RoutePersona
      -> SelectSkill & RestrictedSkillGate (hard refuses payroll/tax before LLM)
      -> AuthoritativeFactsGate (enforces FinancialFacts for CFO / IR)
      -> ScopeTools (ToolManager filters by persona + caller permissions)
      -> BoundedReActToolLoop (max_steps <= 6, HITL pause on external_action)
      -> OutputGuardrails & ExecutionTrace + JellySignalDTO
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from apps.agent_service.characters.registry import AgentPersonaSpec, CharacterRegistry
from apps.agent_service.guardrails.outreach_rules import OutreachOutputGuardrails
from apps.agent_service.ports.llm import LLMProviderPort
from apps.agent_service.tools.base import PlatformBridgePort, ToolExecutionContext
from apps.agent_service.tools.manager import ToolManager
from packages.contracts.agents import (
    AgentRunRequest,
    AgentRunResponse,
    FinancialFactsDTO,
    ProposedActionDTO,
    ToolTraceDTO,
)
from packages.contracts.outreach import JellySignalDTO
from packages.skills.loader import Skill, SkillManager, SkillNotFoundError

_FIGURE_DIRECTIVE = (
    "AUTHORITATIVE FIGURES. The values in FINANCIAL FACTS were computed by the "
    "platform's deterministic financial engine from reviewed company records. "
    "Use them exactly as given. Do not recalculate, re-derive, round or "
    "extrapolate them. If a needed figure is absent, name it and stop."
)


def _render_financial_facts(facts: FinancialFactsDTO) -> str:
    lines = [
        "FINANCIAL FACTS",
        f"  as of month   : {facts.as_of_month}",
        f"  basis         : {facts.basis}",
        f"  review state  : {'approved' if facts.approved_only else 'includes unapproved records'}",
        f"  currency      : {facts.currency}",
    ]
    for name, value in facts.figures.items():
        lines.append(f"  {name:<14}: {value}")
    return "\n".join(lines)


@dataclass
class _OrchestratorState:
    request: AgentRunRequest
    persona: AgentPersonaSpec | None = None
    skill: Skill | None = None
    warnings: list[str] = field(default_factory=list)
    tool_trace: list[ToolTraceDTO] = field(default_factory=list)
    tokens_used: int = 0
    model_used: str = "unknown"
    provider_used: str = "unknown"


class AgentOrchestrator:
    """Single generic StateGraph orchestrator cleanly separating Persona, Skill, Tool & LLM."""

    def __init__(
        self,
        *,
        llm: LLMProviderPort,
        characters: CharacterRegistry,
        skills: SkillManager,
        tools: ToolManager,
        guardrails: OutreachOutputGuardrails,
        platform_bridge: PlatformBridgePort | None = None,
    ) -> None:
        self._llm = llm
        self._characters = characters
        self._skills = skills
        self._tools = tools
        self._guardrails = guardrails
        self._bridge = platform_bridge

    async def run(self, req: AgentRunRequest) -> AgentRunResponse:
        state = _OrchestratorState(
            request=req,
            model_used=self._llm.model_name,
            provider_used=getattr(self._llm, "provider_name", "custom"),
        )

        # ── Node 1: Resolve Skill & Persona ─────────────────────────────────
        explicit_skill: Skill | None = None
        if req.skill:
            try:
                explicit_skill = self._skills.get(req.skill)
            except SkillNotFoundError:
                return self._refuse(
                    state,
                    character=req.character or "jelly",
                    reason=f"Skill '{req.skill}' does not exist in the skill registry.",
                )

        effective_pack = req.pack or (explicit_skill.pack if explicit_skill else None)
        persona = self._characters.route_for_request(
            character=req.character,
            pack=effective_pack,
            goal=req.goal,
        )
        state.persona = persona

        if explicit_skill is not None:
            if persona.skill_packs and explicit_skill.pack not in persona.skill_packs and req.character:
                return self._refuse(
                    state,
                    character=persona.info.id,
                    reason=(
                        f"Persona '{persona.info.id}' may only run packs {list(persona.skill_packs)}; "
                        f"skill '{explicit_skill.name}' belongs to '{explicit_skill.pack}'."
                    ),
                )
            state.skill = explicit_skill
        else:
            search_packs = (effective_pack,) if effective_pack else (persona.skill_packs or None)
            state.skill = self._skills.select_skill(req.goal, packs=search_packs)

        # ── Node 2: Restricted Skill Safety Gate (BEFORE any LLM/tool call) ─
        if state.skill is not None and state.skill.restricted:
            return self._refuse(
                state,
                character=persona.info.id,
                reason=state.skill.restriction_reason or f"Skill '{state.skill.name}' is restricted.",
                skill=state.skill,
            )

        # ── Node 3: Authoritative Financial Facts Gate (CFO & IR invariant) ─
        active_pack = state.skill.pack if state.skill else effective_pack
        needs_finance = persona.needs_financial_data(active_pack)
        facts = req.financial_facts

        if needs_finance and facts is None:
            if self._bridge is not None and "finance.read" in set(req.caller_permissions):
                raw_facts = await self._bridge.get_financial_facts(
                    caller_actor=req.caller_actor,
                    caller_permissions=req.caller_permissions,
                    for_external_use=req.for_external_use,
                )
                if raw_facts.get("as_of_month"):
                    facts = FinancialFactsDTO.model_validate(raw_facts)

        if needs_finance and facts is None:
            return self._refuse(
                state,
                character=persona.info.id,
                reason=(
                    f"Running '{state.skill.name if state.skill else persona.info.id}' requires "
                    "authoritative FinancialFacts from the deterministic finance engine."
                ),
                skill=state.skill,
            )

        if facts is not None:
            state.warnings.extend(facts.warnings)
            if req.for_external_use and not facts.is_publishable:
                return self._refuse(
                    state,
                    character=persona.info.id,
                    reason="External use requested, but supplied figures are not approved actuals.",
                    skill=state.skill,
                )
            if not facts.approved_only:
                state.warnings.append(
                    "Provisional figures: includes records that have not completed financial review."
                )
            if facts.basis != "actual":
                state.warnings.append(
                    f"Projection figures ({facts.basis}): label clearly as forecast, never actuals."
                )

        # ── Node 4: Assemble Prompt & Scoped Tools ──────────────────────────
        scoped_tools = self._tools.tools_for_persona(
            allowed_tool_names=persona.allowed_tools,
            caller_permissions=frozenset(req.caller_permissions),
        )
        allowed_tool_map = {t.name: t for t in scoped_tools}
        tool_declarations = [t.to_declaration() for t in scoped_tools]

        system_prompt = self._build_system_prompt(persona, state.skill)
        user_payload = self._build_user_payload(req, state.skill, facts, state.warnings)
        messages: list[dict[str, Any]] = [{"role": "user", "content": user_payload}]

        tool_ctx = ToolExecutionContext(
            trace_id=req.trace_id,
            character=persona.info.id,
            caller_actor=req.caller_actor,
            caller_permissions=frozenset(req.caller_permissions),
            skill_manager=self._skills,
            platform_bridge=self._bridge,
            financial_facts=facts,
            extra_context=dict(req.extra_context),
        )

        # ── Node 5: Bounded ReAct Tool-Calling Loop ─────────────────────────
        final_text = ""
        for step_num in range(1, req.max_steps + 1):
            turn = await self._llm.complete_with_tools(
                system_prompt=system_prompt,
                messages=messages,
                tools=tool_declarations,
                max_tokens=req.max_tokens,
            )
            state.tokens_used += turn.tokens_used
            state.model_used = turn.model

            if not turn.tool_calls:
                final_text = turn.text.strip()
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": turn.text,
                    "tool_calls": [
                        {"call_id": c.call_id, "name": c.name, "arguments": c.arguments}
                        for c in turn.tool_calls
                    ],
                    "raw_steps": turn.raw_provider_steps,
                }
            )

            for call in turn.tool_calls:
                tool = allowed_tool_map.get(call.name)
                if tool is None:
                    state.tool_trace.append(
                        ToolTraceDTO(
                            step=step_num,
                            tool_name=call.name,
                            side_effect="read",
                            arguments=call.arguments,
                            ok=False,
                            error=f"Tool '{call.name}' is not permitted for persona '{persona.info.id}'.",
                        )
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "call_id": call.call_id,
                            "name": call.name,
                            "content": '{"ok": false, "error": "Tool not allowed for this persona"}',
                        }
                    )
                    continue

                # HARD HITL GATE: Any external_action tool pauses immediately for human approval
                if tool.side_effect == "external_action":
                    state.tool_trace.append(
                        ToolTraceDTO(
                            step=step_num,
                            tool_name=call.name,
                            side_effect="external_action",
                            arguments=call.arguments,
                            ok=True,
                            output_preview="Paused for human-in-the-loop approval.",
                        )
                    )
                    return AgentRunResponse(
                        trace_id=req.trace_id,
                        status="awaiting_approval",
                        character=persona.info.id,
                        skill_used=state.skill.name if state.skill else None,
                        pack_used=active_pack,
                        output=turn.text or f"Proposed action '{call.name}' requires human approval.",
                        proposed_action=ProposedActionDTO(
                            tool_name=call.name,
                            arguments=call.arguments,
                        ),
                        tool_trace=state.tool_trace,
                        warnings=state.warnings,
                        is_publishable=False,
                        tokens_used=state.tokens_used,
                        provider=state.provider_used,
                        model=state.model_used,
                        jelly=JellySignalDTO(
                            character=persona.info.id,
                            expression="alert",
                            message=f"Paused before '{call.name}' — awaiting your approval.",
                        ),
                    )

                result = await self._tools.execute(call.name, call.arguments, tool_ctx)
                state.tool_trace.append(
                    ToolTraceDTO(
                        step=step_num,
                        tool_name=call.name,
                        side_effect=tool.side_effect,
                        arguments=call.arguments,
                        ok=result.ok,
                        output_preview=result.preview(),
                        error=result.error,
                        duration_ms=result.duration_ms,
                    )
                )
                messages.append(
                    {
                        "role": "tool",
                        "call_id": call.call_id,
                        "name": call.name,
                        "content": result.to_json_text(),
                    }
                )
        else:
            state.warnings.append(f"Reached max orchestration steps ({req.max_steps}).")

        # ── Node 6: Deterministic Post-Flight Guardrails ────────────────────
        issues = []
        if final_text and (
            persona.info.id == "scout"
            or (state.skill and "outreach" in state.skill.name)
        ):
            issues = self._guardrails.inspect_email(body=final_text, verified_claims=[])

        has_blockers = any(i.severity == "block" for i in issues)
        return AgentRunResponse(
            trace_id=req.trace_id,
            status="completed",
            character=persona.info.id,
            skill_used=state.skill.name if state.skill else None,
            pack_used=active_pack,
            output=final_text,
            tool_trace=state.tool_trace,
            warnings=state.warnings,
            guardrail_issues=issues,
            is_publishable=False,  # Always DRAFT pending human review
            tokens_used=state.tokens_used,
            provider=state.provider_used,
            model=state.model_used,
            jelly=JellySignalDTO(
                character=persona.info.id,
                expression="alert" if has_blockers else "proud",
                message=(
                    f"{persona.info.name} finished with {len(issues)} guardrail note(s)."
                    if issues
                    else f"{persona.info.name} completed using {state.skill.name if state.skill else 'general reasoning'}."
                ),
            ),
        )

    @staticmethod
    def _build_system_prompt(persona: AgentPersonaSpec, skill: Skill | None) -> str:
        parts = [persona.system_rules]
        if skill is not None:
            parts.append(
                f"Active Skill: {skill.name} (pack: {skill.pack}). Follow the skill instructions strictly."
            )
        return "\n\n".join(parts)

    @staticmethod
    def _build_user_payload(
        req: AgentRunRequest,
        skill: Skill | None,
        facts: FinancialFactsDTO | None,
        warnings: list[str],
    ) -> str:
        blocks: list[str] = []
        if warnings:
            blocks.append("\n".join(f"WARNING: {w}" for w in warnings))
        if facts is not None:
            blocks.append(_FIGURE_DIRECTIVE)
            blocks.append(_render_financial_facts(facts))
        if skill is not None:
            blocks.append(f"## SKILL INSTRUCTIONS ({skill.name})\n\n{skill.instructions()}")
        if req.extra_context:
            blocks.append(f"## EXTRA CONTEXT\n{req.extra_context}")
        blocks.append(f"## USER REQUEST\n{req.goal}")
        return "\n\n".join(blocks)

    def _refuse(
        self,
        state: _OrchestratorState,
        *,
        character: str,
        reason: str,
        skill: Skill | None = None,
    ) -> AgentRunResponse:
        return AgentRunResponse(
            trace_id=state.request.trace_id,
            status="refused",
            character=character,
            skill_used=skill.name if skill else None,
            pack_used=skill.pack if skill else state.request.pack,
            refusal_reason=reason,
            warnings=state.warnings,
            is_publishable=False,
            tokens_used=0,
            provider=state.provider_used,
            model=state.model_used,
            jelly=JellySignalDTO(
                character=character,
                expression="alert",
                message=reason,
            ),
        )
