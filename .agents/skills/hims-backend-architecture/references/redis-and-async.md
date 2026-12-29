# Redis, BullMQ, outbox and inbox

## Ownership

| Concern | Authority | Redis role |
|---|---|---|
| Clinical/billing/payment/message state | Postgres | Optional cache only |
| Pending domain events | Postgres `outbox_events` | BullMQ transport for relay |
| Scheduled/background work | Postgres job/outbox row + BullMQ | Queue, delayed jobs, retries |
| Webhook dedupe | Postgres `webhook_inbox` unique key | Optional short-lived fast path |
| Idempotency of commands | Postgres `idempotency_keys`/unique constraints | Optional cache |
| Sessions/revocations | Postgres `user_sessions` | Short TTL cache, invalidate on revoke |
| Rate limits | Policy | Redis counters/token buckets |
| Short-lived OAuth/connect state | — | Redis with TTL is acceptable |
| Locks to avoid duplicate work | DB constraint is final guard | `SET NX PX` + token, release in finally |

If Redis is empty, no committed business fact can disappear. If Redis is down,
critical writes must still succeed via Postgres outbox; reads fall back to
Postgres; queue workers recover when Redis returns.

## Redis setup

- One platform client module (`platform/redis/client.ts`) with validated URL,
  TLS as required, connect timeout, retry strategy, health check.
- Separate connections: normal commands, BullMQ producer, BullMQ worker
  (`maxRetriesPerRequest: null` for BullMQ), and pub/sub later if needed.
- Prefix keys with `{env}:{orgId or global}:{area}:{purpose}:{id}` (e.g.
  `prod:org_123:cache:modules:v4`, `prod:global:rl:login:ip:...`).
  Tenant data keys must always include org; never cache cross-tenant results
  under a global key.
- Set memory policy deliberately. Do not use `allkeys-lru` if BullMQ shares
  the same Redis instance and eviction could remove queue metadata; prefer
  `noeviction` with monitoring or separate logical DB/instance later.
- Track memory, evictions, hit ratio, command latency, connection errors.

## Cache port and usage

```ts
export interface CachePort {
  get<T>(key: string): Promise<T | null>;
  set<T>(key: string, value: T, ttlSeconds: number): Promise<void>;
  delete(key: string): Promise<void>;
  getOrSet<T>(key: string, ttlSeconds: number, load: () => Promise<T>): Promise<T>;
}
```

- Cache in query handlers/read models, not controllers or generic repository
  decorators. Cached value must be a response DTO/read model, not a raw row
  with secrets/PHI.
- Good first candidates: module registry (fix to org-scoped table first),
  roles/permissions per user, org settings, tariffs/services catalogs, feature
  flags, `patient360` summary read model after it is built correctly.
- Avoid caching raw clinical notes, documents, payment secrets, or full patient
  payloads until there is an explicit PHI/retention/encryption decision.
- TTL with jitter (avoid synchronized expiry), single-flight/stampede guard
  (`getOrSet` uses short lock or request coalescing), max value size guard.
- Invalidate after commit or through a domain event. Version key per org/module
  (`...:v{n}`) is simpler than deleting many keys: bump version after write.
  Never invalidate inside an uncommitted transaction.
- Cache failures fail open to DB. Do not cache negative results for auth
  unless there is a short TTL and revocation invalidation.

## Idempotency and commands

Move idempotency from response middleware into the command/application layer.

- Key scope: organization + actor/consumer + operation name + client key,
  stored in Postgres with request hash, state (`in_progress`/`succeeded`/
  `failed`), status code and response JSON. Insert a reservation with unique
  constraint before executing; concurrent duplicate gets replay/conflict.
- State transition and idempotency record are committed in the same
  transaction as the domain change where possible. Do not fire-and-forget the
  persistence after responding.
- Queue consumers use a stable idempotency key derived from the event/job id.
  Replayed job returns the stored result instead of repeating side effects.
- External writes (payment capture/refund, WhatsApp send) also pass a provider
  idempotency key when the provider supports it.

## Outbox

Migration shape (name/columns may be refined, semantics fixed):

```
outbox_events(
  id uuid pk,
  organization_id uuid not null,
  event_type text not null,
  event_version int not null,
  aggregate_type text not null,
  aggregate_id uuid not null,
  payload jsonb not null,
  occurred_at timestamptz not null default now(),
  available_at timestamptz not null default now(),
  published_at timestamptz null,
  attempts int not null default 0,
  last_error text null
)
```

- Written in the same transaction as the state change, via `Outbox.publish(tx,
  event)`.
- Relay process polls unpublished rows with `FOR UPDATE SKIP LOCKED` (or a
  dedicated claim column) and enqueues BullMQ jobs with
  `jobId = "outbox:" + event.id`, queue based on event type. Mark published
  only after enqueue succeeds. Duplicate enqueue is harmless because jobId and
  consumers are idempotent.
- If Redis is down, relay retries; outbox backlog is an alert.
- Consumers must be safe if the same event arrives twice and out of order.
  Include aggregate id + version/timestamp; fetch current state before acting.

## Queues with BullMQ

Define queues by domain concern, not one queue for everything:

- `communications.send` (email/WhatsApp)
- `payments.events` / `payments.reconcile`
- `notifications.send`
- `agents.run` / `agents.step` (separate worker concurrency)
- `maintenance.sweep`

Rules:

- Job payload is a pointer: `{ outboxEventId }`, `{ runId, stepId }`, `{ inboxId }`.
  Worker loads authoritative row from Postgres with org scope.
- Producer goes through `QueuePort.enqueue(queue, name, payload, opts)`.
- Retry with exponential backoff + jitter, capped attempts, dead-letter queue
  or failed-job table visible to ops. Do not retry validation/permanent errors.
- Per-org/provider concurrency and rate limits (BullMQ limiter + Redis token
  bucket) so one hospital or provider cannot starve others.
- Timeouts/abort signals for outbound calls. Jobs must be idempotent.
- Graceful shutdown: stop intake, finish/close workers, close Redis and PG pool.
- Readiness should check Postgres; worker readiness checks Redis + DB.
- Metrics: queue depth/wait time, job duration, failures, retries, DLQ count,
  outbox lag, inbox backlog, scheduler drift.

## Retry safety (from Postiz workflow lessons)

Classify before adding automatic retries:

| Operation | Auto retry? | Handling |
|---|---|---|
| Read-only fetch/status sync | Yes, bounded backoff | Safe to repeat |
| Idempotent DB update by unique key | Yes | Same command key |
| Send WhatsApp/email | Provider idempotency key; else no blind retry | Recon via provider message id/status, DLQ |
| Payment capture/refund | Provider idempotency key; no blind retry on timeout | Mark outcome unknown, reconcile via provider API/webhook |
| LLM call/tool proposal | Retry within run budget if no side effect | Persist run step; idempotent tool call ids |
| External publish/irreversible action | No automatic retry | Verify current state before deliberate retry |

A timeout does not mean the side effect failed. Model "outcome unknown" as a
state and reconcile; never retry blindly.

## Inbox and webhooks

- Route-scoped raw body parser before JSON parsing; verify signature over
  exact bytes.
- Store `(provider, provider_event_id, organization_id, raw_payload,
  received_at, status)` with unique `(provider, provider_event_id)`.
- Resolve organization from verified provider account mapping, not payload-
  claimed tenant fields.
- Return `202/200` after durable inbox insert; process asynchronously. Catch
  processing errors so a webhook/message failure never leaves the HTTP handler
  throwing after partial work.
- Inbox row transitions: `received -> processing -> processed | failed |
  ignored`, retryable failures requeued; permanent failures visible for ops.

## When Redis is unavailable

- Critical write use cases: still write Postgres + outbox; do not fail request
  because cache/queue enqueue is unavailable (relay catches up).
- Reads: fall back to Postgres with timeout; avoid unbounded DB stampede.
- Rate limits: choose explicit per-route policy (fail closed for abuse-prone
  auth endpoints vs generous local fallback elsewhere); document it.
- Health endpoint distinguishes liveness (process) and readiness (DB critical;
  Redis degraded state reported, worker readiness depends on it).
