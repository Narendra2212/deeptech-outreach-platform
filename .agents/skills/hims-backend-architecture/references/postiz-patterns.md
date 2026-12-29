# Patterns studied in Postiz (adapt, do not copy)

Postiz is AGPL-3.0. Use these as design lessons only; do not copy its source
into HIMS.

## What to borrow

### 1. Provider contracts + manager/registry

- `libraries/nestjs-libraries/src/services/payment/payment.provider.interface.ts`
  defines `PaymentProviderAbstract` with mandatory `validateWebhook(rawBody,
  headers)` and `processWebhook(event)`, plus optional lifecycle methods with a
  default `notSupported()` behavior. Provider name/platform is metadata.
- `payment.provider.manager.ts` resolves registered provider classes by id and
  `payment.service.ts` selects the provider for an organization and rejects
  cross-provider/platform operations.
- `integrations/integration.manager.ts` registers social providers and exposes
  generic operations. Provider-specific logic lives in provider classes, never
  in generic code (explicit rule in Postiz `CLAUDE.md`).
- HIMS adaptation: typed `PaymentProvider` / `WhatsAppProvider` ports, explicit
  registry (plain map/factory is enough; no reflection decorators needed),
  selected per organization/provider account; generic use cases only call the
  interface.

### 2. Thin controller -> service -> repository, shared with workers

- Postiz rule: `DTO >> Controller >> Service >> Repository` (Manager only when
  multiple providers are involved). API controllers mostly translate HTTP;
  domain services live in shared `libraries/nestjs-libraries` and are also
  called from Temporal activities/orchestrator.
- HIMS adaptation: controllers stay thin; application use cases are shared by
  HTTP, BullMQ workers, and agent tools. Use one composition root and explicit
  constructor dependencies instead of NestJS DI/decorators.

### 3. Raw body + verification for webhooks

- `apps/backend/src/main.ts` preserves raw bytes for the Meta automation
  webhook route using a route-scoped `raw({ type: '*/*' })` parser before any
  signature check, then parses. Raw body is enabled globally for Stripe.
- HIMS adaptation: do not put global `express.json()` before public webhook
  routes without preserving raw bytes. Use a route-specific raw parser for
  `/webhooks/*`, verify signature on exact bytes, then store/parse. Payment and
  WhatsApp webhooks both need this.

### 4. Redis for ephemeral work, rate limiting, locks, state

- `redis/redis.service.ts`: one client abstraction with mock fallback for tests.
- `app.module.ts`: Redis-backed throttler storage for API rate limits.
- OAuth/connect flows store short-lived state in Redis with TTL.
- `automation.service.ts` uses `SET key 1 EX ... NX` locks to prevent duplicate
  automation execution, and deletes locks in `finally`.
- Postiz uses Temporal for durable jobs rather than Redis queues; Redis is not
  the source of truth.
- HIMS adaptation: Redis for cache, rate limits, short-lived state, locks that
  avoid duplicate work, and BullMQ transport. Postgres outbox/inbox/run tables
  remain authoritative.

### 5. Typed agent tools

- `chat/agent.tool.interface.ts`: each tool is an injectable class with a
  name and `run()` returning a Mastra tool.
- `chat/tools/*.tool.ts`: explicit tool id/description, Zod input/output
  schemas, MCP annotations (`readOnlyHint`, `destructiveHint`,
  `idempotentHint`, `openWorldHint`), execution calling domain services.
- `chat/load.tools.service.ts`: explicit `toolList`, availability filtering,
  loads tools into an agent. Prompt-level instructions ask for confirmation
  before writes.
- `chat/async.storage.ts`: `AsyncLocalStorage` carries request/auth context to
  tools; `auth.context.ts` reads it into the tool request context.
- HIMS adaptation: same typed-tool/registry idea, but enforce authorization,
  actor scope, approvals, idempotency, and audit in a server-side Tool Gateway
  instead of trusting tool context or prompt instructions. Use ALS for
  trace/actor context.

### 6. Durable orchestration lessons from Temporal workflows

- Workflows and activities are separate; workflows coordinate, activities do
  I/O and call services.
- Retry policy depends on side-effect safety (from
  `apps/orchestrator/src/workflows/post-workflows/post.workflow.v1.1.2.ts`):
  read/status calls auto-retry a few times; irreversible publish mutations get
  no automatic retries because a timed-out attempt may have already succeeded.
  The workflow handles "outcome unknown" and verifies state before retrying.
- Heartbeat timeouts distinguish "worker never started" from a slow attempt.
- Workflows are versioned by creating new versions (`post.workflow.v1.x`) and
  existing payload/activity signatures are not silently changed.
- A periodic sweep finds missed scheduled work.
- HIMS adaptation: keep this thinking in BullMQ jobs/outbox now. Persist run
  state in Postgres, version job/event payloads, classify retry safety,
  reconcile unknown outcomes using provider status/webhooks. Adopt Temporal only
  if multi-step long-running workflows become too complex for the persisted
  state + job model.

### 7. Security and operational details

- Postiz `CLAUDE.md`: never return raw rows holding credentials; select only
  needed fields; grep all consumers before changing shared return shapes;
  webhook handlers must catch failures and not throw after partial state;
  check data exposure when exposing a field to a new surface.
- `services/encryption.service.ts`-style encrypted provider tokens/fields;
  `posts.repository.ts` decrypts only when needed with explicit field lists.
- SSRF-safe outbound dispatcher for user-configured webhook URLs.
- Startup config checker; `ValidationPipe({ transform: true })` so validated
  transformed DTOs reach handlers; global permission guard using CASL-style
  policies; centralized exception filters.
- Keep-alive timeouts tuned above the load balancer timeout.
- HIMS adaptation: encrypted integration credentials, explicit response DTOs,
  SSRF protection for outbound webhooks, validated parsed config at startup,
  use Zod parsed output, enforce permissions at use case/tool gateway, proper
  graceful shutdown and readiness checks.

## What not to copy

- NestJS/Prisma/Temporal/reflection-heavy decorators; HIMS is Express + `pg`.
- Giant services/repositories/providers (Postiz still has 1,500-2,000 line
  files). Keep new use cases/provider adapters focused.
- Prompt-only confirmations or auth context alone as the only guardrail.
- Postiz's mock Redis fallback in production paths; HIMS should make Redis
  dependency explicit and fail-safe by policy.
- Any source code itself (AGPL license).
