"""Controller-Layer AI Agent Guardrail Pipeline (Policy Enforcement Point).

Enforces deterministic, fast, zero-LLM safety checks at the Controller boundary:
1. Principal & Capability Allow-List (Human vs Agent callers — agents can NEVER approve/send).
2. Batch Size, Daily Token Budget & In-Flight Concurrency Locks.
3. Post-Flight Output Verification (unverified claims, placeholders, DNC suppression check).
4. Forced Human-in-the-Loop (HITL) state downgrade on agent writes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from packages.contracts.outreach import DraftedEmailDTO, GuardrailIssueDTO
from src.platform.errors import BudgetExceededError, ForbiddenError, GuardrailViolationError
from src.platform.guardrails.store import GuardrailStorePort, InMemoryGuardrailStore
from src.platform.utils.domain import normalize_domain, normalize_email

_PLACEHOLDER_RE = re.compile(r"\{\{[^}]+\}\}|\[[A-Z][^\]]{1,40}\]|<[A-Z][^>]{1,30}>")


@dataclass(frozen=True, slots=True)
class ActorContext:
    """Normalized caller identity distinguishing human operators from AI agents."""

    actor_id: str
    kind: Literal["human", "agent"] = "human"
    permissions: frozenset[str] = field(default_factory=frozenset)
    agent_id: str | None = None
    on_behalf_of: str | None = None

    def can(self, permission: str) -> bool:
        return permission in self.permissions


@dataclass(frozen=True, slots=True)
class ActionPolicy:
    """Declarative guardrail policy attached to a controller action."""

    action: str
    required_permission: str
    allow_agent: bool = False
    max_batch_size: int = 25
    force_draft_for_agent: bool = True


class AgentGuardrailPipeline:
    """Composable controller guardrail pipeline injected via fx."""

    def __init__(
        self,
        *,
        daily_token_limit: int = 500_000,
        store: GuardrailStorePort | None = None,
    ) -> None:
        self._daily_token_limit = daily_token_limit
        self._store: GuardrailStorePort = store or InMemoryGuardrailStore()

    @staticmethod
    def _today_key() -> str:
        return date.today().isoformat()

    def check_pre(
        self,
        *,
        actor: ActorContext,
        policy: ActionPolicy,
        batch_size: int = 1,
        estimated_tokens: int = 0,
        lock_key: str | None = None,
    ) -> None:
        """Run pre-flight deterministic checks before calling any service or agent-service."""
        # 1. RBAC permission check
        if not actor.can(policy.required_permission):
            raise ForbiddenError(
                f"Action '{policy.action}' requires permission '{policy.required_permission}'."
            )

        # 2. Agent capability allow-list (prompt-injection defense)
        if actor.kind == "agent" and not policy.allow_agent:
            raise ForbiddenError(
                f"AI agent '{actor.agent_id or actor.actor_id}' is prohibited from executing "
                f"human-only action '{policy.action}'."
            )

        # 3. Batch size ceiling
        if batch_size > policy.max_batch_size:
            raise GuardrailViolationError(
                f"Batch size {batch_size} exceeds guardrail limit of {policy.max_batch_size} "
                f"for '{policy.action}'."
            )

        # 4. Daily token budget gate (shared across replicas when backed by Redis)
        if estimated_tokens > 0:
            used = self._store.get_tokens_used(self._today_key())
            if used + estimated_tokens > self._daily_token_limit:
                raise BudgetExceededError(
                    f"Daily AI token budget ({self._daily_token_limit}) would be exceeded."
                )

        # 5. Concurrency lock (prevents runaway agent retry loops on same resource)
        if lock_key:
            if not self._store.acquire_lock(lock_key):
                raise GuardrailViolationError(
                    f"Concurrent AI workflow already running for '{lock_key}'."
                )

    def release_lock(self, lock_key: str | None) -> None:
        if lock_key:
            self._store.release_lock(lock_key)

    def record_tokens(self, tokens: int) -> None:
        self._store.add_tokens(self._today_key(), max(0, tokens))

    def check_outreach_drafts(
        self,
        *,
        drafts: list[DraftedEmailDTO],
        recipient_emails: dict[int, str],
        suppressed_emails: set[str],
        suppressed_domains: set[str],
        strict: bool = False,
    ) -> list[DraftedEmailDTO]:
        """Post-flight deterministic verification before persisting AI-generated drafts."""
        checked: list[DraftedEmailDTO] = []
        blocking_violations: list[dict[str, str]] = []

        for draft in drafts:
            issues = list(draft.issues)
            email = normalize_email(recipient_emails.get(draft.recipient_id, ""))
            domain = normalize_domain(email.split("@")[-1]) if "@" in email else ""

            if email and (email in suppressed_emails or (domain and domain in suppressed_domains)):
                issues.append(
                    GuardrailIssueDTO(
                        rule="suppression_list",
                        severity="block",
                        detail=f"Recipient '{email}' is on the Do-Not-Contact suppression list.",
                    )
                )

            combined = f"{draft.subject or ''}\n{draft.body}"
            leaks = _PLACEHOLDER_RE.findall(combined)
            if leaks and not any(i.rule == "placeholder_leak" for i in issues):
                issues.append(
                    GuardrailIssueDTO(
                        rule="placeholder_leak",
                        severity="block",
                        detail=f"Unresolved placeholder(s): {', '.join(leaks[:3])}",
                    )
                )

            passed = not any(i.severity == "block" for i in issues)
            if not passed:
                for i in issues:
                    if i.severity == "block":
                        blocking_violations.append(
                            {"recipient_id": str(draft.recipient_id), "rule": i.rule, "detail": i.detail}
                        )

            checked.append(
                draft.model_copy(update={"passed_guardrails": passed, "issues": issues})
            )

        if strict and blocking_violations:
            raise GuardrailViolationError(
                "AI output blocked by controller guardrails.",
                details=blocking_violations,
            )

        return checked

    @staticmethod
    def enforce_hitl_state(actor: ActorContext, requested_state: str, policy: ActionPolicy) -> str:
        """Agents can never self-approve or activate campaigns."""
        if actor.kind == "agent" and policy.force_draft_for_agent and requested_state != "draft":
            raise ForbiddenError(
                f"AI agent '{actor.agent_id or actor.actor_id}' may only create 'draft' records "
                f"(attempted '{requested_state}'). Human approval is required."
            )
        return requested_state
