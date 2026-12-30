# DeepTech Outreach Platform — Agent Rules

Read the active migration plan first:
`docs_rs/11_SERVICE_ARCHITECTURE_MIGRATION_PLAN.md`.

Architecture, system-design, and engineering workflow skills live under `.agents/skills/`
(gitignored local skills including `obra/superpowers` methodology). Read the relevant
skill before designing or implementing a backend slice:

- Methodology / planning / TDD / verification: `.agents/skills/superpowers/` (`using-superpowers`, `brainstorming`, `writing-plans`, `test-driven-development`, `systematic-debugging`, `verification-before-completion`)
- Boundaries / service split: `.agents/skills/service-decomposition/SKILL.md`
- API contracts / idempotency: `.agents/skills/api-design/SKILL.md`
- Transactions / outbox / consistency: `.agents/skills/consistency-coordination/SKILL.md`
- Queues / delivery guarantees: `.agents/skills/messaging-streaming/SKILL.md`
- Scheduling / workers: `.agents/skills/task-scheduling/SKILL.md`
- Schema / migrations: `.agents/skills/data-storage/SKILL.md`
- Failure handling: `.agents/skills/resilience-failure/SKILL.md`
- Metrics / traces: `.agents/skills/observability/SKILL.md`
- Cache / scaling: `.agents/skills/caching/SKILL.md`, `.agents/skills/scaling-evolution/SKILL.md`
- Scope discipline: `.agents/skills/requirements-scoping/SKILL.md`

## Current priority: working, reliable email campaigns

Until the Phase 1 exit criteria in the plan are met, do **not** start broad frontend
redesigns, content-studio extraction, or new domain services. Move the email-campaign
vertical slice onto the target architecture first (approval gate, outbox + worker,
reserve-before-send ledger, provider-agnostic mail port, reply/suppression handling,
tests). Leave seams for the later phases; do not build them early.

## Non-negotiables for new/changed backend code

- **Module boundaries:** a module may import another module only through its public
  `contracts.py`. Never import another module's `repository.py`, ORM models, or
  internal helpers, and never write another module's tables.
- **Layering:** Router == HTTP only (validate, call controller/use case, map errors).
  Controller == policy/guardrails + DTO mapping. Service/use case == domain workflow
  and transaction ownership. Repository == SQL/ORM only. No SQLAlchemy or FastAPI
  imports in domain or application services.
- **Transactions:** use one request-scoped session/unit-of-work that commits on
  success and rolls back on error. Do not sprinkle `await session.commit()` in
  routers. Never call an external provider (LLM, SMTP, Gmail, HTTP) while holding a
  database transaction open.
- **Side effects:** any state change that triggers async work or an external call
  writes an outbox row in the same transaction. Workers consume idempotently;
  provider sends reserve a durable ledger row before the provider call and
  distinguish SENT / FAILED_PRE_DISPATCH / AMBIGUOUS. Never auto-retry AMBIGUOUS.
- **Approval / HITL:** AI agents can never approve, start, dispatch, lift suppression,
  or change sending policy. Approval binds to a content hash of the exact message.
- **Providers:** SMTP, Gmail, and LLM providers sit behind typed ports/managers.
  Generic code must not branch on provider identifiers. Provider capability flags
  are explicit (e.g. SMTP cannot fetch replies unless an IMAP source is configured).
- **Agent service boundary:** `apps/agent_service` must not import SQLAlchemy,
  `src.*`, or the core DB. Core services must not import `apps.agent_service` in
  production paths; call it over HTTP contracts with auth, timeouts, retries, and a
  circuit breaker. Test-only in-memory adapters live under `tests/`, not production.
- **DB:** PostgreSQL is the source of truth; Redis is cache/queue/locks only. Keep one
  session lifecycle and one schema migrator (Alembic) for the core schema. Never
  edit an applied migration; add expand/contract migrations.
- **API:** `/api/v2` is the canonical API. Keep DTOs strict, versioned and
  documented. Long-running actions return `202` plus a job/run resource; mutating
  external actions accept an idempotency key. Add RBAC permission rules for every
  new route (deny-by-default).
- **Tests:** ship tests with every new module/slice: in-memory unit tests for
  domain/services, Postgres integration tests for repositories/outbox, contract
  tests for agent-service HTTP, and an authorization test. Never send real email
  from tests; use a fake/memory mail port or local Mailpit SMTP.

## Legacy code

The legacy monolith (`src/dashboard/backend`, `src/outreach`, `src/agents`,
`src/ai_engine`, etc.) still exists. Do not make it bigger. When touching a legacy
flow, extract the touched behavior into the owning layered module with tests first,
keep the old route as a thin adapter if needed, then retire it in a later PR.
No big-bang rewrites and no long-lived dual-write paths.

## Branching and CI

- Never commit directly to `main` or the shared integration branch.
- Use short-lived branches off `refactor/service-architecture` and open PRs against
  it; `refactor/service-architecture` merges into `main` only after Phase 1/2 gates.
- Keep `docker/` cloud/CI setup intact; fix config/CI bugs found in the plan as
  separate small PRs. CI must pass `scripts/verify_migrations.py` and tests for every
  new route permission.

## References

- Plan: `docs_rs/11_SERVICE_ARCHITECTURE_MIGRATION_PLAN.md`
- Existing audit docs: `docs_rs/00_OVERVIEW.md` … `10_SCRAPER_LINKEDIN_AND_EMAIL_ENRICHMENT.md`
- Agent architecture docs: `docs_rs/07_AI_AGENTS_INVENTORY_AND_UNIFICATION_PLAN.md`,
  `docs_rs/08_AGENT_SKILLS_TOOLS_ORCHESTRATION_PLAN.md`
- Deployment: `docs_rs/09_CICD_AND_DEPLOY_GUIDE.md`
- Skill provenance: `.agents/skills-lock.json`
