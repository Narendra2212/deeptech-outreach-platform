"""Pure Outreach AI workflow service (SRP + DIP — zero FastAPI, zero DB imports)."""

from __future__ import annotations

from apps.agent_service.characters.registry import CharacterRegistry
from apps.agent_service.guardrails.outreach_rules import OutreachOutputGuardrails
from apps.agent_service.ports.llm import LLMProviderPort
from packages.contracts.outreach import (
    DraftedEmailDTO,
    DraftSequenceRequest,
    DraftSequenceResponse,
    JellySignalDTO,
    RewriteEmailRequest,
    RewriteEmailResponse,
    SuggestNoteRequest,
    SuggestNoteResponse,
)


class OutreachAgentService:
    """Executes outreach drafting, rewriting, and personalization using injected ports."""

    def __init__(
        self,
        llm: LLMProviderPort,
        guardrails: OutreachOutputGuardrails,
        characters: CharacterRegistry,
    ) -> None:
        self._llm = llm
        self._guardrails = guardrails
        self._characters = characters

    async def draft_sequence(self, req: DraftSequenceRequest) -> DraftSequenceResponse:
        persona = self._characters.get(req.character)
        drafts: list[DraftedEmailDTO] = []
        total_tokens = 0
        flagged_count = 0

        about_block = "\n".join(f"- {line}" for line in req.brief.about_us) or (
            "- We are developing prototype deep-tech systems; never claim existing customers or proven savings."
        )

        for prospect in req.prospects:
            facts_block = "\n".join(f"- {f.quote} ({f.url})" for f in prospect.facts[:5]) or "- No public facts supplied."
            for step in range(1, req.brief.steps_count + 1):
                system_prompt = (
                    f"You are {persona.name} ({persona.role}). {persona.system_tone}\n"
                    f"Verified facts about us:\n{about_block}\n"
                    "Never invent customers, metrics, URLs, or template placeholders like {{name}}."
                )
                extra_block = (
                    "\n".join(f"- {k}: {v}" for k, v in prospect.extra_fields.items())
                    if prospect.extra_fields
                    else "- None"
                )
                user_prompt = (
                    f"Write step {step}/{req.brief.steps_count} email to {prospect.full_name} "
                    f"({prospect.role or 'Team'}) at {prospect.organization}.\n"
                    f"Topic: {req.brief.topic}\nAsk: {req.brief.ask}\n"
                    f"Sender: {req.brief.sender_name}\n"
                    f"Personal note / sheet context: {prospect.note or 'None'}\n"
                    f"Additional sheet columns:\n{extra_block}\n"
                    f"Verified prospect facts:\n{facts_block}"
                )
                result = await self._llm.complete(system_prompt=system_prompt, user_prompt=user_prompt)
                total_tokens += result.tokens_used

                subject = (
                    f"{req.brief.topic} — {prospect.organization}" if step == 1 else None
                )
                combined_text = f"{subject or ''}\n{result.text}"
                issues = self._guardrails.check(
                    combined_text, verified_claims=req.brief.verified_claims
                )
                passed = self._guardrails.is_passing(issues)
                if not passed:
                    flagged_count += 1

                drafts.append(
                    DraftedEmailDTO(
                        recipient_id=prospect.recipient_id,
                        step_position=step,
                        subject=subject,
                        body=result.text,
                        passed_guardrails=passed,
                        issues=issues,
                    )
                )

        active_model = self._llm.model_name
        is_fallback = active_model == "deterministic-template-v1"
        if is_fallback:
            jelly_msg = (
                f"Drafted {len(drafts)} email(s) with template fallback — add GEMINI_API_KEY, "
                "GROQ_API_KEY, XAI_API_KEY, or OPENAI_API_KEY in Settings for full AI personalization."
            )
            jelly_expr = "alert"
        elif flagged_count:
            jelly_msg = f"Drafted {len(drafts)} email(s); {flagged_count} flagged by guardrails for review."
            jelly_expr = "alert"
        else:
            jelly_msg = f"Drafted {len(drafts)} grounded email(s) ready for human approval."
            jelly_expr = "proud"

        jelly = JellySignalDTO(
            character=persona.id,
            expression=jelly_expr,
            message=jelly_msg,
        )
        return DraftSequenceResponse(
            trace_id=req.trace_id,
            campaign_id=req.campaign_id,
            drafts=drafts,
            tokens_used=total_tokens,
            model=active_model,
            jelly=jelly,
        )

    async def rewrite_email(self, req: RewriteEmailRequest) -> RewriteEmailResponse:
        persona = self._characters.get(req.character)
        result = await self._llm.complete(
            system_prompt=(
                f"You are {persona.name}. {persona.system_tone} "
                "Apply the operator's edit instruction without adding unverified claims or placeholders."
            ),
            user_prompt=(
                f"Instruction: {req.instruction}\n\n"
                f"Subject: {req.subject or '(keep thread)'}\n"
                f"Original body:\n{req.body}"
            ),
        )
        issues = self._guardrails.check(result.text, verified_claims=req.verified_claims)
        passed = self._guardrails.is_passing(issues)
        return RewriteEmailResponse(
            trace_id=req.trace_id,
            subject=req.subject,
            body=result.text,
            passed_guardrails=passed,
            issues=issues,
            tokens_used=result.tokens_used,
            jelly=JellySignalDTO(
                character=persona.id,
                expression="happy" if passed else "alert",
                message="Draft rewritten for review." if passed else "Rewrite flagged by guardrails.",
            ),
        )

    async def suggest_note(self, req: SuggestNoteRequest) -> SuggestNoteResponse:
        persona = self._characters.get(req.character)
        facts_block = "\n".join(f"- {f.quote}" for f in req.prospect.facts[:3]) or "- None"
        result = await self._llm.complete(
            system_prompt=(
                f"You are {persona.name}. Write ONE concise, factual opening sentence (max 25 words) "
                "connecting the prospect's real facts to our topic. No flattery, no placeholders."
            ),
            user_prompt=(
                f"Recipient: {req.prospect.full_name} at {req.prospect.organization}\n"
                f"Topic: {req.topic}\nFacts:\n{facts_block}"
            ),
            max_tokens=120,
        )
        issues = self._guardrails.check(result.text)
        passed = self._guardrails.is_passing(issues)
        return SuggestNoteResponse(
            trace_id=req.trace_id,
            note=result.text,
            passed_guardrails=passed,
            issues=issues,
            tokens_used=result.tokens_used,
            jelly=JellySignalDTO(character=persona.id, expression="happy" if passed else "thinking"),
        )
