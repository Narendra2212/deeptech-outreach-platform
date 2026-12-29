---
name: hims-backend-architecture
description: Use when adding or refactoring HIMS backend modules, controllers, services, repositories, Redis caching, BullMQ jobs, outbox/inbox events, payment or WhatsApp adapters, webhook endpoints, or agent tools. Enforces modular monolith boundaries, tenant-safe use cases, provider contracts, and guardrailed agents.
---

# HIMS Backend Architecture

Pragmatic modular monolith for HIMS: one codebase, multiple processes (HTTP
API, worker, agent worker), Postgres as source of truth, Redis for ephemeral
work and queues. Inspired by patterns studied in the Postiz codebase, adapted
to Express + raw `pg` + Zod + Vitest. Do not copy Postiz code; it is AGPL-3.0.

## Current work mode: refactor first

The active plan is `~/.opencode/plan/backend-architecture-plan-v2.md`.
Focus on refactoring the existing messy code, one vertical slice at a time:
thin controllers, application use cases/query handlers, focused tenant-scoped
repositories, DTOs, transaction ownership, validation/auth/error fixes, and
tests.

During this refactor, do NOT implement payment providers, WhatsApp webhooks,
agent runtime/LLM tools, outbox/inbox platforms, or broad Redis caching-queues.
Keep those as future constraints: add only small seams (DI/ports, ActorContext,
use case boundaries, no SQL in routes/services) so they can be added later.
The Redis/BullMQ, provider, webhook, and agent sections below describe the
target architecture and future rules — use them to avoid closing doors, not as
tasks to build now. If a refactor slice seems to require a future integration,
stop and split that into a separate task.

## Non-negotiables

1. **Postgres owns the truth.** Redis loss must never lose clinical, billing,
   payment, message, or agent-run state. If Redis is flushed, outbox rows are
   still unpublished and jobs can be recreated.
2. **Tenant scope is explicit.** Every repository call takes `TenantScope`
   (`organizationId`, optional `facilityId`). No `WHERE id = $1` for
   tenant-owned data, no all-zero UUID fallback, no cross-org fallback query.
3. **No SQL outside infrastructure.** No `db.query` in routes, controllers,
   services, jobs, or tools. Repositories receive an `Executor` (tx client or
   pool) and do data access only.
4. **Use cases own transactions and authorization.** A controller, HTTP route,
   queue handler, or agent tool calls one application use case. The use case
   calls `withTransaction`, enforces policy, and composes domain logic.
5. **One module owns each table.** Other modules call published contracts,
   queries, or events. Never write another module's tables from a repository.
6. **External providers are adapters.** Payments, WhatsApp, email, and LLM
   providers implement a typed port. Generic code never contains provider
   `if` branches.
7. **Agents are delegated actors, not superusers.** Tools are explicit,
   schema-validated application calls through the Tool Gateway. No SQL, no
   generic HTTP, no secrets, no direct repository access.

## Target module layout

```
src/
  app.ts                      # HTTP composition root only
  server.ts                   # API process lifecycle
  worker.ts                   # queue/outbox worker entrypoint
  agent-worker.ts             # agent run worker entrypoint (later)
  platform/
    config/                   # one validated config object
    db/                       # pool, transaction manager, Executor type
    context/                  # AsyncLocalStorage ActorContext + traceId
    errors/                   # domain errors + HTTP error mapper
    outbox/                   # outbox writer + relay
    queue/                    # QueuePort + BullMQ adapter
    cache/                    # CachePort + Redis adapter
    locks/                    # LockPort (coordination only)
    rate-limit/               # Redis-backed rate limiter
    observability/            # logs, metrics, readiness
    crypto/                   # field encryption/secrets
  modules/
    billing/
      contracts.ts            # public commands/queries/events/DTOs
      domain/                 # invariants, policies, value objects
      application/            # use cases, query handlers, auth policies
      infrastructure/         # SQL repositories, provider adapters
      http/                   # routes/controllers only
    payments/ ...
    communications/ ...
    patients/ ...
    agents/ ...
```

Simple CRUD modules may skip `domain/`. Do not create ceremony for its own
sake. The dependency rule still applies:

`http/worker/tool -> application -> domain/contracts <- infrastructure`

Application code must not import Express, Redis, BullMQ, or provider SDKs.
It depends on ports/interfaces. Infrastructure implements them.

## Composition and DI (controller/service readiness)

- Construct use cases, repositories, and adapters in a composition root. Use
  a small DI container (`awilix` or explicit factories) instead of importing
  singletons directly everywhere.
- Services take dependencies through the constructor:
  `constructor(deps: { repo: PatientRepository; cache: CachePort; clock: Clock })`.
- Controllers get use cases from the composition root and only map
  HTTP -> command -> response DTO. They do not touch Redis, BullMQ, or SQL.
- Worker handlers and agent tools resolve the **same** use cases. Do not
  duplicate business logic in a worker, job, or tool.
- Tests construct use cases with fake ports (in-memory cache/queue/repo) and
  integration tests use real Postgres/Redis only where behavior matters.

Example shape:

```ts
// application/issue-opd-token.ts
export interface IssueOpdTokenDeps {
  readonly patients: PatientReader;
  readonly encounters: EncounterWriter;
  readonly outbox: Outbox;
  readonly clock: Clock;
}

export async function issueOpdToken(
  actor: ActorContext,
  input: IssueOpdTokenInput,
  deps: IssueOpdTokenDeps
) {
  assertPermission(actor, 'opd.create');
  return deps.encounters.transaction(async (tx) => {
    // domain checks + writes
    await deps.outbox.publish(tx, {
      type: 'encounter.opened',
      version: 1,
      organizationId: actor.organizationId,
      payload: { encounterId },
    });
    return result;
  });
}
```

## Transactions and consistency

Use one of these three patterns; never improvise a fourth:

1. **Sync use case:** strict consistency (payment allocation, bed assignment,
   billing finalization). One transaction owned by the use case. Repositories
   accept the transaction client; they never call `BEGIN`/`COMMIT`.
2. **Outbox event:** non-critical or external reactions (send WhatsApp,
   notification, refresh read model). Insert outbox row in the same
   transaction as the state change. Relay publishes it to BullMQ later.
3. **Inbox ingress:** webhooks from WhatsApp/payment providers. Verify
   signature over the raw body, insert raw event into `webhook_inbox` with a
   unique `(provider, provider_event_id)`, return `2xx` quickly, process async
   with an idempotent command. Duplicate webhooks are expected.

Delivery is at-least-once. Effects are exactly-once through unique
constraints + idempotent use cases, not through broker promises. Never hold a
transaction open across an external HTTP/LLM call.

## Redis and BullMQ rules (future; do not build during refactor)

Read `references/redis-and-async.md` before adding cache or job code.

- Redis is never a source of truth. Cache misses fall back to Postgres.
  Cache failures fail open for reads; critical writes do not depend on Redis.
- Business modules depend on `CachePort`, `QueuePort`, `LockPort`,
  `RateLimiterPort`. Only `platform/*` imports `ioredis`/`bullmq`.
- Cache reference/master data and read models, not arbitrary repositories.
  Never cache PHI without explicit review. Keys always include environment,
  organization, and purpose. TTL + jitter + single-flight guards.
- Invalidate after commit or via domain event, never before commit. Do not
  manually `redis.del` scattered across controllers.
- Prefer read-model/query-handler caching over generic repository caching.
- BullMQ jobs are not durable state. Job payload is a pointer (`outboxId`,
  `runId`), not the record of truth. Use deterministic `jobId` for dedupe.
- Transactions write outbox; relay enqueues with `jobId = outbox row id`;
  worker consumes idempotently; retries with backoff + jitter; dead-letter
  after max attempts; metrics for lag/failures.
- Redis locks (`SET NX PX` + token + Lua release) reduce duplicate work; DB
  constraints still enforce correctness.
- Use Redis for API/provider rate limits (fixed/token bucket), short-lived
  OAuth/state tokens, and session/permission cache with invalidation.

## Provider adapters (Postiz-inspired; future, not current refactor scope)

Read `references/postiz-patterns.md` for the source patterns.

```ts
export interface PaymentProvider {
  readonly id: string;
  verifyWebhook(rawBody: Buffer, headers: Headers): PaymentEvent;
  createIntent(input: CreateIntentInput): Promise<IntentResult>;
  capture(input: CaptureInput): Promise<CaptureResult>;
  refund(input: RefundInput): Promise<RefundResult>;
}
```

- One concrete adapter per provider; register explicitly in a provider registry
  or manager. Select provider per organization/integration account.
- Generic application code calls only the interface. Provider-specific quirks
  stay inside the adapter (the Postiz rule: no `if (facebook)` in generic code).
- Webhook route preserves the raw body (route-specific raw parser), verifies
  signature, stores inbox row, and returns fast. Never parse-then-verify.
- Never let a webhook handler throw and leave half-applied state. Catch/log
  processing failures after the inbox is committed; retry from the inbox.
- Encrypt provider credentials at rest; never return raw credentials in API
  responses. Use explicit select/response DTOs.
- Outbound user-configured URLs need SSRF protection (block private ranges,
  allowlist protocols, validate DNS/IP at connect time).

## Agents and tools (future, not current refactor scope)

Read `references/agents-and-tools.md` before adding a tool or agent.

- Each tool is one explicit capability with: versioned name, Zod input/output,
  required scopes, risk (`read`/`write`/`external`), PHI classification,
  idempotency behavior, timeout, approval policy, and MCP-style annotations
  (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`).
- Tool `execute` parses input, calls the Tool Gateway, and calls an
  application query/command. It never touches SQL or provider SDKs.
- `ActorContext` comes from server-side auth/run context. The model can never
  supply `organizationId`, `userId`, or scopes. `patientId` arguments are
  authorized against scope/consent by the gateway/use case.
- Read tools can auto-run. Writes/external effects create an approval request;
  execution requires an approval token bound to payload hash, actor, and
  expiry. Prompts asking the model to confirm are not a security control.
- Persist agent runs/steps/tool calls/approvals in Postgres. Use a state
  machine with budgets/timeouts/cancellation. Queue each step with BullMQ;
  never keep a transaction open during model calls.
- Tool output is a curated DTO, not a raw DB row. Include provenance/freshness
  for clinical facts. Redact secrets/PHI per policy; log tool calls and model
  versions for audit; add evaluation cases for tool misuse/guardrails.

## Workflow/job evolution

- Version event types and job handlers (`payment.capture.v1`). Do not change
  the meaning of an already-deployed payload; add a new version.
- Classify retry safety: read-only/status-sync jobs may auto-retry; external
  irreversible actions (send message, capture/refund, publish) must use a
  provider idempotency key or avoid automatic retry and reconcile the unknown
  outcome via provider status/webhook. Do not blindly retry a timeout that may
  have already succeeded.
- Use heartbeats/timeouts where a worker could die silently. Keep a periodic
  reconciliation/sweep job for stuck outbox/inbox/agent rows.

## Checklist before finishing a backend change

- [ ] Tenant scope explicit on every query; cross-tenant test added.
- [ ] Authorization checked in the use case/tool gateway, not only middleware.
- [ ] Zod parse result is used (`req.body = parsed.body` etc.).
- [ ] Transaction owned by use case; no cross-module table writes.
- [ ] Async side effects via outbox; webhooks via raw-body verify + inbox.
- [ ] Redis used only through ports; keys namespaced; fallback behavior tested.
- [ ] Job/tool is idempotent; replay test included.
- [ ] Errors mapped to stable codes; no internal message/stack leaks in prod.
- [ ] Logs include traceId/org/job/run ids without PHI/secrets.
- [ ] Public contracts changed only with consumer check; no raw secret fields.

## Anti-patterns (do not recreate)

- 2,000-line repositories with validation, orchestration, and SQL mixed in.
- Services that only `return repository.foo()`; move behavior to use cases.
- Routes with `db.query` and `BEGIN`/`COMMIT`.
- `any` payloads and raw DB rows returned as API/tool DTOs.
- Optional tenant parameters or cross-org fallback queries.
- Relying on prompts for authorization/confirmation.
- Generic "run SQL" or "call URL" agent tools.
- Redis as the only record of pending work or payment state.
