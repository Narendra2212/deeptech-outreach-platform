"""Postiz-style PoliciesGuard & Request Context Extractors for FastAPI.

Mirrors Postiz's ``PoliciesGuard`` (``permissions.guard.ts``) +
``@CheckPolicies(AuthorizationActions, Sections)`` + ``@GetUserFromRequest()``:
- Routes declare their coarse policy requirement right on the endpoint via
  ``dependencies=[Depends(require_policy(Action.READ, Section.CAMPAIGNS))]``.
- Typed ``ActorContext`` is injected cleanly via ``Depends(get_actor_context)``.
- Controllers enforce fine-grained entity & AI guardrail policies on top.
"""

from __future__ import annotations

import hmac
import os
from enum import StrEnum
from typing import Annotated

from fastapi import Depends, Request

from src.dashboard.backend.deps import Caller
from src.platform.errors import ForbiddenError
from src.platform.guardrails.pipeline import ActorContext


class Action(StrEnum):
    READ = "read"
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    APPROVE = "approve"
    DISPATCH = "dispatch"
    AI_RUN = "ai_run"


class Section(StrEnum):
    CAMPAIGNS = "campaigns"
    AGENTS = "agents"
    SETTINGS = "settings"
    SUPPRESSIONS = "suppressions"
    CHANNELS = "channels"
    CRM = "crm"
    FUNDRAISING = "fundraising"
    GRANTS = "grants"
    DISCOVERY = "discovery"


#: Maps each (Section, Action) pair to the set of permissions where ANY match satisfies access.
POLICY_PERMISSION_MAP: dict[tuple[Section, Action], tuple[str, ...]] = {
    (Section.CAMPAIGNS, Action.READ): ("sales.read", "fundraising.read"),
    (Section.CAMPAIGNS, Action.CREATE): ("sales.write", "fundraising.write"),
    (Section.CAMPAIGNS, Action.UPDATE): ("sales.write", "fundraising.write"),
    (Section.CAMPAIGNS, Action.APPROVE): ("sales.approve", "fundraising.approve"),
    (Section.CAMPAIGNS, Action.DISPATCH): ("sales.approve", "fundraising.approve"),
    (Section.CAMPAIGNS, Action.AI_RUN): ("sales.write", "fundraising.write", "agents.run"),
    (Section.SUPPRESSIONS, Action.READ): ("sales.read", "fundraising.read"),
    (Section.SUPPRESSIONS, Action.CREATE): ("sales.write", "fundraising.write"),
    (Section.SUPPRESSIONS, Action.DELETE): ("sales.write", "fundraising.write"),
    (Section.CHANNELS, Action.READ): ("sales.read", "fundraising.read", "settings.read"),
    (Section.AGENTS, Action.READ): ("sales.read", "fundraising.read", "agents.read", "finance.read"),
    (Section.AGENTS, Action.AI_RUN): ("agents.run", "sales.write", "fundraising.write", "finance.read"),
    (Section.SETTINGS, Action.READ): ("settings.read",),
    (Section.SETTINGS, Action.UPDATE): ("settings.write",),
    (Section.CRM, Action.READ): ("sales.read",),
    (Section.CRM, Action.CREATE): ("sales.write",),
    (Section.CRM, Action.UPDATE): ("sales.write",),
    (Section.FUNDRAISING, Action.READ): ("fundraising.read",),
    (Section.FUNDRAISING, Action.CREATE): ("fundraising.write",),
    (Section.FUNDRAISING, Action.UPDATE): ("fundraising.write",),
    (Section.GRANTS, Action.READ): ("fundraising.read",),
    (Section.GRANTS, Action.CREATE): ("fundraising.write",),
    (Section.DISCOVERY, Action.READ): ("sales.read", "fundraising.read"),
    (Section.DISCOVERY, Action.AI_RUN): ("sales.write", "fundraising.write"),
}


def get_actor_context(caller: Caller, request: Request) -> ActorContext:
    """FastAPI equivalent of Postiz's ``@GetUserFromRequest()`` extractor.

    Agent identity (`X-Agent-Id`) is verified against `AGENT_SERVICE_TOKEN`
    via `X-Service-Token` whenever a service token is configured, preventing
    external callers from spoofing agent headers.
    """
    agent_id = (request.headers.get("X-Agent-Id") or "").strip() or None
    if agent_id:
        expected_token = os.getenv("AGENT_SERVICE_TOKEN", "").strip()
        provided_token = (request.headers.get("X-Service-Token") or "").strip()
        if not expected_token or not hmac.compare_digest(provided_token, expected_token):
            raise ForbiddenError(
                "Unauthenticated agent identity header: valid X-Service-Token required."
            )
    return ActorContext(
        actor_id=caller.name,
        kind="agent" if agent_id else "human",
        permissions=frozenset(caller.permissions),
        agent_id=agent_id,
        on_behalf_of=caller.name if agent_id else None,
    )


CurrentActor = Annotated[ActorContext, Depends(get_actor_context)]


def require_policy(
    action: Action,
    section: Section,
    *,
    allow_agent: bool = True,
):
    """FastAPI route dependency equivalent of Postiz's ``@CheckPolicies(action, section)``.

    Usage::

        @router.post(
            "/campaigns/{id}/approve-and-start",
            dependencies=[Depends(require_policy(Action.APPROVE, Section.CAMPAIGNS, allow_agent=False))],
        )
    """

    def _guard(actor: CurrentActor) -> ActorContext:
        if actor.kind == "agent" and not allow_agent:
            raise ForbiddenError(
                f"Policy violation: AI agents are not permitted to perform {section.value}.{action.value}.",
                details={"section": section.value, "action": action.value, "actor_kind": actor.kind},
            )
        allowed_perms = POLICY_PERMISSION_MAP.get((section, action), ())
        if allowed_perms and not any(actor.can(p) for p in allowed_perms):
            raise ForbiddenError(
                f"Policy violation: missing permission for {section.value}.{action.value}.",
                details={
                    "section": section.value,
                    "action": action.value,
                    "required_any_of": list(allowed_perms),
                },
            )
        return actor

    return _guard
