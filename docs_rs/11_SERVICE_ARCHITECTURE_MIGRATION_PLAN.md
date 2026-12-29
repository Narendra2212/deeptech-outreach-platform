# DeepTech Outreach Platform — Service Architecture Migration Plan

> **Status:** Proposed, ready to execute  
> **Base:** `8dec82b` on `backendRefactor` (descends from `024a10f` "feat: UI/UX"; includes SMTP provider and container hardening)  
> **Working branch:** `refactor/service-architecture`  
> **Owners:** Rudresh (architecture/backend/agent platform), Narendra (integrations/UI/CI), shared review  
> **Scope:** Redesign the application around service/module boundaries and a clean layered architecture. Keep the Docker/AWS/Terraform foundation. Deliver working, reliable **email campaigns** first.

---

## 0. Plan in One Page

**Diagnosis.** The repository is not one system; it is three eras welded into one process: the original outreach/fundraising core, a bolted-on "Company OS" (CRM, finance, tax, projects, ops), and a transplanted 60k-LOC Content Studio. On top of that, a clean Postiz-style v2 platform layer has started, and a separate `apps/agent_service` has been started, but neither is finished. The v2 email-campaign slice currently **reimplements and regresses** the proven legacy send safety model, and the production deployment does not actually run the agent service or pass its/SMTP/Gmail configuration.

**Direction.** A **modular monolith** (`api` + `worker` + `scheduler`) with strictly enforced internal module boundaries, plus **two genuinely separate deployables** where the runtime reason is real:

1. `agent_service` — stateless LLM/skills/tools runtime with no database access.
2. `content_studio` — different schema, UI, Node/ffmpeg/GPU runtime; extract later or retire/archive if it is not a near-term product priority.

Do **not** split CRM, fundraising, finance, etc. into microservices now. Split a module into a service only when there is a concrete trigger (independent scaling, different runtime, separate ownership, failure isolation). Use the Strangler Fig pattern: move one vertical slice at a time behind stable `/api/v2` contracts.

**Sequence.**

| Phase | Outcome | Target window |
|---|---|---|
| 0 | Foundation: branch, skills, CI safety, requirements fixed | Week 1 |
| 1 | **Email campaigns v2 reliable end-to-end** (approval → durable queue → safe worker send → reply/suppression → analytics) | Weeks 1–2 |
| 2 | Agent service truly separated and unified (one LLM gateway, tools/skills, guardrails, persistence, HITL) | Weeks 2–4 |
| 3 | Platform kernel + module-boundary enforcement + finish campaigns cleanup | Weeks 3–5 |
| 4 | Discovery & enrichment module (crawler, email verification, search, dedup) | Weeks 5–7 |
| 5 | CRM, fundraising, grants modules normalized; retire `funding` overlap | Weeks 6–9 |
| 6 | Extract/retire Content Studio; finish React frontend consolidation; trim image | Weeks 8–12 |
| 7 | Finance/ops modules, scaling triggers, cleanup/deletion of legacy code | Weeks 10–14 |

**Fastest path to working email campaigns:** Phase 1 only. It reuses the legacy engine's *ideas and tested logic* (`SendControls`, `OutreachDispatcher` reservation-before-send, `SendLedger` constraints, unsubscribe links, reply sync) but moves execution behind the v2 layered module, worker, outbox, and provider port. Details are in §6.

---

## 1. Requirements and Scope

### 1.1 Functional requirements (Phase 1–7)

- Operators can create, edit, approve/start, pause, resume, cancel email campaigns for two audiences: **customers** (`sales.*` permissions) and **investors** (`fundraising.*` permissions).
- Operators can import recipients from Excel/CSV, add from CRM/investor records, edit/preview individual emails, add notes, send a test email, submit for approval, and approve/start as a human.
- Campaigns support multi-step sequences with wait days, daily limits, suppression lists (email/domain/global), unsubscribe links, working hours, and stop-on-reply/bounce/unsubscribe.
- AI drafting/personalization/rewriting and web discovery run through the decoupled agent service with deterministic guardrails and human approval for all external actions.
- Replies are synced where the configured mail provider supports it; bounces and unsubscribe requests automatically suppress. Unsupported capabilities are reported honestly, not silently treated as "0 replies".
- Existing feature set is preserved while domains are refactored; no user-facing loss of the non-email modules.

### 1.2 Non-functional constraints (assumptions, revisit if they change)

- **Users/scale now:** internal single-company workspace, < 10 operators; campaigns ≤ 5,000 recipients; ≤ 10,000 sends/day at the 12-month horizon; ≤ 25 concurrent interactive AI requests.
- **Performance:** campaign list/create p95 < 300 ms; 1,000-row import < 10 s; `POST /dispatch` returns `202` in < 300 ms; due email delivered within 15 min of schedule/working-hours window; interactive AI draft p95 < 30 s (async job above that).
- **Correctness:** **no duplicate send** after crash/retry. At-least-once job delivery with at-most-once external effect via ledger reservation + content hash. External outcomes are `SENT`, `FAILED_PRE_DISPATCH`, or `AMBIGUOUS`; `AMBIGUOUS` is never auto-retried.
- **Durability:** PostgreSQL is the source of truth for campaigns, approvals, ledger, outbox, runs, and audit. Redis only transports/queues/caches. Preserve existing daily backup + restore verification.
- **Availability:** best-effort 99% during business hours; single EC2 `t3.medium` is acceptable for now, but API/worker must survive restarts without losing queued work.
- **Security/compliance:** deny-by-default RBAC on every route; no agent self-approval or direct DB access; secrets only via env/AWS Secrets Manager/encrypted settings, never returned by APIs or logs; SSRF protections for scraping; LinkedIn direct scraping remains blocked.
- **Multi-tenancy:** **not** in current scope (single workspace). Do not add fake tenant fallbacks. If multi-workspace becomes a requirement, introduce explicit `workspace_id` scoping in Phase 3 before any external customer use.

### 1.3 Explicitly out of scope for the first 2 weeks

- Frontend redesign beyond the changes needed for campaign dispatch/send-status UX.
- Content Studio extraction, social publishing verification, OBS agent changes.
- ERPNext/finance/tax workflow changes.
- New microservices for CRM/fundraising/finance; Kafka/service mesh; multi-region.
- Replacing Celery/Redis with a new queue system (keep Celery as transport, add Postgres outbox).

---

## 2. Critique of the Current Repository

This section is the basis for the plan. The existing audit documents (`docs_rs/00_…` through `10_…`) remain accurate; these are the decisions and defects that most affect migration.

### 2.1 Structural critique (why the codebase is hard to change)

| # | Problem | Evidence | Consequence |
|---|---|---|---|
| S1 | Four products in one runtime | 790 routes, 147 SQLAlchemy tables, 42 raw Content Studio tables; Content Studio ≈ 49% of repo; outreach + sales CRM + Company OS finance/ops + media studio | Every deploy, test run, image build, and mental model carries all domains. Bugs in one domain can break all. |
| S2 | Two FastAPI apps in one process via raw ASGI middleware | `src/content_studio/gateway.py` wraps main app; both UIs and auth schemes coexist | Hard to reason about auth, middleware order, routing, and deployment; Content Studio's Node/ffmpeg/Playwright deps inflate API image. |
| S3 | Three DB drivers, two session lifecycles, two error conventions | asyncpg main, psycopg2 Alembic, unpooled psycopg3 Content Studio; `get_db()` auto-commit vs `deps.open_session()` manual commit; old routers use request-local `refusals()` tuples | Transaction bugs, inconsistent HTTP errors, connection exhaustion. |
| S4 | No enforced module boundary | 26/30 routers import SQLAlchemy directly; v2 campaign repository writes `sales_*` and `investors_*` tables; 6 modules import private `_` helpers from `src/startups/collector.py`; `src/platform/clients/agent_client.py` imports `apps.agent_service` directly | Changes ripple across domains; ownership of data is unclear; extracted services would share hidden coupling. |
| S5 | Duplicate generations of the same features | v1 and v2 campaigns; `src/agents` + `src/ai_engine/agents`; `src/marketing` vs `src/content_studio`; `src/funding` crosses `investors`/`grants`; legacy `src/linkedin` shim | Fixes happen in one path while production uses the other; tests give false confidence. |
| S6 | Orchestration and AI inside request/process boundaries | Inline LLM calls in agent routers; in-process daemon threads in Content Studio; v2 campaign dispatch calls SMTP inside the HTTP request; process-local guardrail locks/token counters | Slow requests, no retries/backpressure, duplicate sends on crash, limits reset per worker process. |
| S7 | No durable async contract in the new v2 layer | Outbox table does not exist; v2 dispatch sends directly; legacy `send_mail` job also targets the same campaign/send tables | Two competing send engines on shared tables; no single source of truth for "what will be sent next". |
| S8 | Operational/config drift | Prod compose has no `agent-service`, `AGENT_SERVICE_URL`, `LLM_PROVIDER`, `GEMINI_*`, `SMTP_*`, `GMAIL_*`, `DEFAULT_MAIL_CHANNEL`; `InProcessAgentAdapter` silently used; hardcoded prod CORS; ECR lifecycle prefix mismatch; lint disabled and mypy advisory | Deployed behavior differs from local tests; AI/SMTP provider configured in UI may not work in production; config changes can require code edits. |
| S9 | Weak CI/type gates | Ruff/black/isort disabled; mypy `continue-on-error`; Docker smoke only imports `src`, not `src.dashboard.backend.main` or apps | Broken imports/regressions reach deploy; 271+ pre-existing typing errors discourage new typing. |

### 2.2 Critical defects in the v2 email-campaign slice (Phase 1 blockers)

The v2 module has good shapes (`schemas → controller → service → repository`; provider managers; contracts; agent decoupling test), but the send path is currently unsafe and less capable than the legacy engine.

| # | Defect | Where | Impact | Required fix |
|---|---|---|---|---|
| C1 | **Approval gate can be bypassed** | `CampaignTrackingService.dispatch_campaign` allows `draft` and `pending_approval` when `dry_run=False` | An unapproved draft campaign can be sent by anyone with approve permission; violates HITL invariant | Domain rule: only `active` campaigns with recorded `approved_by`/`approved_at` may dispatch. Approve/start is human-only and audited. Add tests for draft/pending/paused/cancelled. |
| C2 | **Sending happens inside the HTTP request** | `controller.dispatch_campaign` → `service.dispatch_campaign` → `sender.send()` loop | Timeout/worker death loses progress; no backpressure; response latency bounded by SMTP; cannot retry safely | `POST /dispatch` writes an outbox command and returns `202` with dispatch job ID/status. Worker consumes asynchronously. |
| C3 | **No reserve-before-send ledger; duplicate-send window** | `list_pending_dispatches` uses `NOT EXISTS send_ledger`; ledger row is written *after* provider call; provider send and ledger write are separate transactions | Crash/retry after provider accepts can resend; two concurrent dispatch requests can pick the same message; no `AMBIGUOUS` state | Reuse legacy `SendControls`/`OutreachDispatcher` model: reserve `OutreachApproval` (content SHA-256) + `SendLedger(RESERVED)` and commit before provider call; claim via conditional UPDATE to `DISPATCHING`; record `SENT`/`FAILED_PRE_DISPATCH`/`AMBIGUOUS`. Never auto-retry `SENT`/`AMBIGUOUS`. |
| C4 | **Approval is created after sending** | `record_dispatch_result` creates `OutreachApproval` with `status=ACTIVE` after `sender.send()` returns | "Approval" does not authorize the content before the irreversible action; content edited after review is not detected | Create approval bound to `message_content_hash` during approval/start (or per message) and re-check hash immediately before sending. Content edits revoke approval and require re-approval. |
| C5 | **Only step 1 is created/sent; sequence engine missing** | `import_recipients` creates one `OutreachMessage` with `sequence_step=1`; `list_pending_dispatches` ignores `CampaignStep.wait_days`, `then_nurture`, reply-stop | Existing multi-step campaign feature silently broken in v2; users cannot run follow-ups | Port legacy staging/due-sequence logic (`Campaigns`/`run_due`) or implement equivalent schedule with due-time column; stop on reply/unsubscribe/bounce/pause/cancel. |
| C6 | **No unsubscribe link / `List-Unsubscribe` headers** | v2 dispatch calls `MailSenderPort.send(recipient, subject, body_text)` with no footer/headers; `MailChannelAbstract.send` lacks `unsubscribe_url` | Compliance/consent risk; recipients cannot opt out; suppression only from manual classify | Restore legacy `footer()`/signed unsubscribe token/public opt-out route; add `List-Unsubscribe` + `List-Unsubscribe-Post` via provider port. |
| C7 | **Suppression scopes incomplete at send time** | v2 suppression repo only reads active email/domain sets with `limit=2000`; legacy also supports global/person/firm and re-checks at dispatch; no suppression re-check between reservation and send | Suppression can be missed due to truncation or race | Load/check suppression at reservation and again immediately before provider call; support full existing scopes; no arbitrary `limit=2000` correctness cap (paginate/query by value). |
| C8 | **No working hours, daily quota across campaigns, or sender-account limit** | v2 `dispatch_campaign` caps only `limit` and `campaign.daily_limit` for one request; legacy `run_due`/`SendControls` enforce working hours and daily caps | Risk of blasting; inconsistent with legacy policy; `daily_limit` can be bypassed by repeated requests | Enforce in worker scheduler/service: per-area sending mode, working hours, global daily new-people/message caps, per-campaign limit, sender quota; reserve quota atomically. |
| C9 | **Provider failure semantics lost / wrong provider recorded** | On exception, `record_dispatch_result` hardcodes `provider="gmail"`; any exception is treated as retryable/failed; SMTP `fetch_replies` returns `[]` | Wrong audit data; ambiguous sends may be retried; reply sync looks successful while doing nothing | Typed provider errors + capability metadata (`supports_reply_sync`); store actual channel ID; classify pre-dispatch vs ambiguous; return explicit `unsupported` from sync endpoint when provider lacks reply source. |
| C10 | **Mail channel selected once at container startup** | `PlatformContainer` resolves `MailChannelManager.resolve_default()` once; if no live provider configured it returns the first live class (Gmail) rather than falling back after settings are added | Configuring SMTP later in Settings may still attempt Gmail; provider priority is frozen | Resolve provider per dispatch via manager (after credentials loaded), with explicit `DEFAULT_MAIL_CHANNEL`; add readiness tests for each provider config combination. |
| C11 | **Dual send paths share tables** | Legacy scheduled job `send_mail` (`run_due` + `OutreachDispatcher`) and v2 synchronous dispatch both operate on `campaigns`, `outreach_messages`, `send_ledger` | Same active campaign could be processed by both paths with different approval rules; unpredictable sends | Make **one** worker dispatch path. During migration, disable v2 direct send and gate legacy job to legacy-owned campaigns, or route both through the same extracted use case. |
| C12 | **Feature-parity gaps between v1 and v2** | v1 has templates, readiness, work progress, candidate selection from CRM/investors, notes, suggest-note, test mail, auto-enrol, 2-person sending-mode approval/enact, bounce auto-pause, sender sync; v2 UI covers create/import/AI/send/analytics but not all of these | Retiring v1 today loses features; frontend may hit missing endpoints for edge flows | Build explicit parity checklist (§6.4). Port required features before retiring legacy routes; keep v1 read-only/deprecated in the interim. |
| C13 | **Guardrail state is per-process** | `AgentGuardrailPipeline` keeps token budget and locks in memory; `get_actor_context` trusts `X-Agent-Id` header | Limits reset on restart, not shared across API/worker; spoofable agent identity if header exposed | Move budgets/locks to Postgres/Redis atomic counters; derive agent identity from authenticated service token, strip/override external header. |
| C14 | **Cross-module writes inside campaign repository** | `SqlAlchemyCampaignTrackingRepository` writes/reads `SalesAccount`, `SalesContact`, `SalesActivity`, `InvestorFirm`, `InvestorPerson`, `InvestorActivity` | Campaigns module secretly owns CRM/investor tables; cannot extract services or change CRM schema safely | Define ports/contracts: `ContactDirectoryPort` (CRM), `InvestorDirectoryPort` (fundraising), `ActivityWriterPort`. Repositories for CRM/investors implement them; campaigns only references IDs/DTOs. |

### 2.3 Agent and service-boundary critique

- `apps/agent_service` is a good start: no SQLAlchemy/`src` imports, contract DTOs, provider registry, guardrail rules, orchestrator shell, SSRF-safe scraper tests. **But** it is not actually separated at runtime:
  - `src/platform/clients/agent_client.py` imports `AgentServiceContainer`/`build_agent_container` and defaults to `InProcessAgentAdapter`.
  - Production compose does not define an `agent-service` container, so production always runs in-process.
  - `packages/contracts/agents.py` exists, and provider/manager/tools/skills skeletons exist, but legacy `src/agents/` (30 named agents, 9 LLM writers) and `src/ai_engine/agents/` (3 skill agents) still call OpenAI directly through `src/ai_engine/agents/providers.py` or run inline in HTTP handlers.
  - 37 "agents" are mostly deterministic queries/report generators (21 of 30) plus 4 new personas, which confuses the product and routes routine reports through an LLM-shaped abstraction.
- Target: `apps/agent_service` is the **only** place that calls LLMs. Core owns run/approval/audit records and exposes a scoped internal tool gateway. Deterministic report "agents" become normal module services or scheduled jobs. Four personas (Jelly/Scout/Ledger/Atlas) are UI/workflow groupings over shared skills/tools, not four runtimes.

### 2.4 What is good and must be preserved

- Docker/AWS/Terraform/CI/CD foundation: non-root image, healthchecks, prod resource caps, SSM deploy, OIDC, immutable SHA tags, S3 write-only backups, restore verification, Caddy TLS.
- Security primitives: deny-by-default RBAC (`src/core/permissions.py`, middleware), encrypted settings (`app_secrets`), audit logging, fail-closed secret checks, CSRF/session handling, SSRF/public-network guards.
- Automation/scheduler primitives: DB-backed due jobs with `FOR UPDATE SKIP LOCKED`, stale-run recovery, dry-run rehearsal.
- Legacy send safety design: `SendControls`, `send_ledger` unique constraints, approval content hash, working hours, unsubscribe tokens, suppression scopes, dispatcher `RESERVED/DISPATCHING/SENT/FAILED_PRE_DISPATCH/AMBIGUOUS` state machine, reply classification.
- v2 layering direction (thin router, controller guardrails, service/domain, repository ports, provider managers, contracts) and the agent-service decoupling test.
- React frontend in `frontend/` (the legacy vanilla `/ui` should be retired, not extended).

---

## 3. Target Architecture

### 3.1 Deployables (right-sized for a 2-person team)

```mermaid
flowchart TB
    U[Browser / React SPA] --> CDN[Caddy / HTTPS]
    CDN --> API[core-api FastAPI\n/api/v2 + /app + public routes]
    API --> DB[(PostgreSQL\ncore public schema)]
    API --> R[(Redis\nbroker/cache/locks)]
    API --> AG[agent-service\nstateless HTTP + service token]
    AG --> LLM[LLM providers\nGemini/OpenAI/...]
    API -->|outbox relay / Celery| R
    R --> W[worker Celery\noutbox consumers + jobs]
    W --> DB
    W --> SMTP[SMTP / Gmail]
    W --> AG
    SCH[scheduler Celery Beat\nsingle leader] --> R
    W --> STUDIO[content-studio service\nseparate schema/UI/runtime]:::later
    classDef later stroke-dasharray: 5 5;
```

| Deployable | Runtime / responsibilities | Scales by | When separate |
|---|---|---|---|
| **core-api** | FastAPI modular monolith: HTTP, auth/RBAC, campaign/CRM/fundraising/etc. modules, composition root, tenant/actor context | stateless replicas behind Caddy | Always |
| **worker** | Celery workers consuming outbox-driven tasks (email dispatch, replies, scraping, AI batch, reports) | queue depth / worker pool | Always separate process; same image as API initially |
| **scheduler** | Single Celery Beat instance + DB-backed automation tick; outbox dispatcher tick (or separate lightweight relay) | single leader only | Always; never scale >1 without leader election |
| **agent-service** | Stateless LLM runtime: provider manager, skills registry, tools, orchestrator, guardrails; no DB, no `src.*` imports | CPU/concurrency; can run GPU/local model later | Now (Phase 2) |
| **content-studio** | Separate product: own schema, own UI/session, Node/ffmpeg/GPU/Playwright deps, `/studio` route | media worker pool | Phase 6 (or archive/delete if product decision says so) |

**Not separate (yet):** CRM, fundraising, grants, discovery, finance, workspace. They are modules inside the modular monolith with their own tables/contracts. Extraction triggers later: independent deploy cadence, team ownership, 10× scale, or runtime dependency isolation.

### 3.2 Bounded contexts and data ownership

One module owns each table. Other modules read/write only through that module's `contracts.py` (in-process commands/queries) or events. No cross-module ORM imports.

| Module | Owns (examples) | Public contracts / events | Notes |
|---|---|---|---|
| **platform** (kernel) | config, DB session/UoW, errors, auth/principal, RBAC policies, outbox/inbox, queue adapter, observability, crypto/secrets, audit | `ActorContext`, `UnitOfWork`, `Outbox`, `MailTransport`, `Clock`, `IdGenerator` | Cross-cutting only; no business logic |
| **identity/access** | users, sessions, API keys, roles/permissions, invitations | actor resolution, permission checks | Keep existing tables; unify with platform middleware |
| **campaigns / outreach** | campaigns, steps, recipients, outreach_messages, approvals, send_ledger, suppressions, sending policies, campaign prospects, mail-channel config metadata | `CampaignQuery`, `CampaignCommand`, `OutreachDispatchCommand`, `SuppressionQuery`; events `campaign.approved`, `outreach.send_requested`, `outreach.sent/failed/ambiguous`, `outreach.replied` | Owns the send engine; calls CRM/fundraising via ports for contact data |
| **crm** | sales accounts/contacts/leads/opportunities/activities/deals/products/tenders/documents | `ContactDirectoryPort`/queries, lead/opportunity commands | Campaigns stop writing these tables directly |
| **fundraising** | rounds, investor firms/persons/targets/activities, data room links/files/views | `InvestorDirectoryPort`, round queries/commands | |
| **grants** | grant opportunities, applications, eligibility/score data | grant queries/commands | `src/funding` AI workflows split: deterministic queries stay here, AI runs go to agent-service |
| **discovery/enrichment** | sources, crawl/search runs, raw facts, email verification results, dedup index | `DiscoveryPort`, `EnrichmentPort`; events `lead.discovered`, `investor.discovered`, `grant.discovered` | Slow/costly external work always async; no provider-specific code in modules |
| **finance/ops** | financial periods, bank transactions, spending/budgets, tax, compliance, ERP mappings | finance queries/commands; module stays separate group even if deployed together | Split into `finance` and `ops/workspace` if it grows |
| **workspace** | projects, tasks, documents, reports, meetings, workflow rules | queries/commands; workflow event subscription | |
| **content/marketing** | marketing briefs/drafts/approvals (native) | contracts until consolidated with Content Studio | Resolve duplication in Phase 6 |
| **agents (core side)** | `agent_runs`, `agent_steps`, `agent_tool_calls`, prompts/skill versions used, approvals/HITL requests | `AgentRunCommand`, `AgentRunQuery`, tool gateway endpoints `/internal/v1/tools/*` | Runtime lives in `apps/agent_service`; core never calls LLM SDKs |
| **automation/jobs** | job definitions, schedules, run history | scheduler registration | Existing `src/automation` is a good base; move DB access behind repos |

### 3.3 Cross-boundary communication

- **In-process (most edges):** typed contract interfaces in Python (`protocols`/DTOs) implemented by provider module; no network hop, transaction can span module repos only through the owning module's command handler. For a command that must atomically update multiple modules, prefer one owning module's use case calling another module's command *inside the same UoW* with explicit contract; otherwise outbox + eventual consistency.
- **Sync HTTP:** only API → agent-service for interactive drafting/rewrite/scrape preview (timeouts, circuit breaker, retries with jitter for idempotent calls, trace ID). Core exposes internal APIs for agent-service tools with service auth + actor scope.
- **Async (default for side effects):** outbox event row written in the same DB transaction as a state change; relay publishes Celery task with stable `dedupe_key`; consumer is idempotent. Examples: dispatch campaign, send test mail, sync replies, run AI batch personalization, scrape prospects, ERP sync, notifications.
- **No Kafka / RabbitMQ / service mesh now.** Redis + Celery is sufficient for current scale; outbox in Postgres gives durability and replay. Revisit only if measured throughput/latency requires it.

### 3.4 Decision trade-offs (per service-decomposition discipline)

| Decision | Solves | Worsens / cost | Change trigger |
|---|---|---|---|
| Modular monolith for core domains | Fast iteration, local transactions, one deploy; enforces clean boundaries before paying network cost | Discipline needed; one process couples availability unless modules are well isolated | Specific module needs independent deploy/scale/ownership; team > ~6–8 devs or 10× load |
| Keep agent-service as separate deployable | Independent LLM provider/model scaling, no DB access, failure isolation, can run local/GPU models later | Network failure/retry/tracing/serialization; contract versioning; deployment overhead | Already justified: provider changes, model workloads, untrusted prompt/tool isolation |
| Keep Content Studio separate or archive | Removes 60k LOC and Node/ffmpeg/GPU deps from main image; isolates auth/schema | Extra container/service and migration effort; product duplication decision required | Do Phase 6 if Content Studio is still a product; if not, archive/delete instead |
| Postgres outbox + Celery (no Kafka) | Durable, transactional, simple; replayable; works on one EC2 | Relay lag; Celery at-least-once semantics require idempotent consumers | Sustained queue throughput beyond worker capacity or multi-region event needs |
| Single primary DB/schema per service (core `public`, studio own schema) | Keeps transactions local; avoids shared-table coupling | No cross-service ACID; must use contracts/outbox | Split schema only when module is extracted to its own service |
| Sync agent calls only for interactive actions | Simple UX; immediate result | Latency/failure coupling; must break circuit | Batch/long generation switches to 202 + poll/SSE with outbox |

---

## 4. Layering, Patterns and Engineering Standards

### 4.1 Standard module layout

```
src/modules/<module>/
  contracts.py      # public DTOs, commands/queries, events, protocols (other modules import only this)
  domain.py         # entities, value objects, invariants (pure Python; no SQLAlchemy/FastAPI)
  ports.py          # repository/provider ports (Protocol)
  schemas.py        # HTTP Pydantic request/response DTOs
  router.py         # thin FastAPI routes; policy deps; calls controller/use case
  controller.py     # guardrails, actor/audience authorization, orchestration, DTO mapping
  service.py        # use cases + transaction boundary; no FastAPI/SQLAlchemy imports
  repository.py     # SQLAlchemy adapters implementing ports; only layer touching ORM
  module.py         # composition root wiring repos → services → controller
  jobs.py           # worker handlers calling the same use cases (no duplicated logic)
```

Rules:

- **Dependency direction:** `router → controller → service → ports ← repository`; `domain` and `contracts` depend only on stdlib/Pydantic. Infrastructure (FastAPI, SQLAlchemy, Redis, SDKs) stays at the edges.
- **Routers** validate input via Pydantic, call controller/use case, map response; no SQL, no business decisions, no manual `session.commit()`.
- **Controllers** enforce entity/audience policy + guardrails and map domain ↔ DTO; they may not import ORM models or issue SQL.
- **Services/use cases** own business rules and the transaction boundary (through an injected `UnitOfWork`/session scope); no external network/LLM/mail calls while a transaction is open. For actions with external effects, write outbox/ledger in transaction, then return; worker performs external call.
- **Repositories** are the only place SQLAlchemy/ORM exists; return domain dataclasses/DTOs, never ORM objects or secrets.
- **Cross-module access** only through `contracts.py` (e.g. campaigns asks CRM's `ContactDirectoryPort` for contact details instead of joining `sales_contacts`).
- **Enforcement:** automated architecture tests (AST scan like `test_agent_service_decoupled.py`, or `import-linter` rules in CI) fail the build when module A imports B's internals, when routers/services import SQLAlchemy/FastAPI in forbidden files, or when `apps/agent_service` imports `src.*`/SQLAlchemy. Keep the existing zero-ORM test for agent-service and add the reverse test for core → agent imports.

### 4.2 Transactions and consistency

- One request-scoped SQLAlchemy async session with `async with session.begin()` (or explicit commit-on-success dependency) that commits on handler success and rolls back on exception. Remove mixed auto-commit `get_db()`; migrate the last legacy routers in Phase 3.
- **Unit of Work port** for services so tests can inject in-memory repos and use cases don't depend on `AsyncSession`. If services call repositories sharing the request session, UoW wraps them; use cases decide commit/rollback, not routers.
- **Outbox pattern:** `outbox_events(id, event_type, aggregate_type, aggregate_id, payload jsonb, dedupe_key unique, available_at, created_at, processed_at, attempts, last_error)`. Written in same transaction as state change. Relay polls with `FOR UPDATE SKIP LOCKED`, enqueues Celery task with `task_id=dedupe_key`, marks dispatched (or separate `published_at` and consumer inbox). Consumers idempotent by aggregate state/ledger unique constraint. Cap retries with backoff+jitter; dead-letter table/status and alert on oldest-unprocessed age.
- **Inbox/idempotency:** provider callbacks (email replies/bounces/webhooks) insert into an inbox table with unique `(provider, provider_event_id)` before processing; return 2xx quickly, process async. For current Gmail polling, dedupe by `(provider, provider_message_id)`.
- **Migrations:** Alembic only for core `public` schema (expand/contract: add nullable column/index → backfill → enforce → drop old in later release). Never edit applied migrations. `scripts/verify_migrations.py` remains a hard CI gate. Content Studio schema stays separate until extraction/deletion.

### 4.3 API conventions

- `/api/v2` is canonical; `/api/v1`/legacy `/api/*` are deprecated adapters with a retirement list. Version via path; do not add a v3 until breaking changes are batched.
- Strict Pydantic v2 DTOs (`extra="forbid"`), explicit response models, stable error envelope (code, message, details, request_id) mapped centrally from domain errors; no per-route catch-all tuples.
- **Long-running or external actions return `202 Accepted`** with a job/run resource (`GET /api/v2/campaigns/{id}/dispatches/{dispatch_id}` or `GET /api/v2/jobs/{id}`); poll or SSE later. Do not hold HTTP open for SMTP/LLM crawls.
- **Idempotency:** mutating externally visible endpoints accept `Idempotency-Key` (stored with actor + route + request hash → response); dispatch/import/send-test use it. Internal unique constraints provide the final guarantee.
- **Pagination:** cursor-based for large tables (recipients, messages, logs); offset acceptable for small admin lists. Document limits and defaults.
- **Auth/RBAC:** every route registered with policy metadata; deny-by-default remains. Audience-scoped permissions (`sales.*` vs `fundraising.*`) enforced in controller/service, not just route prefix. Actor context includes request_id/trace_id; agent identity comes from signed service token, never a client-supplied header alone.
- **Observability hooks:** request/trace ID propagated through API → outbox → worker → agent-service (`X-Request-Id`); structured logs with entity IDs; no secrets/PII bodies in logs.

### 4.4 Provider abstractions

- **Mail:** split explicit ports: `MailTransportPort.send(message, unsubscribe_url?) -> SendReceipt` and optional `ReplySourcePort.fetch_replies(...)`; each provider declares capabilities (`supports_reply_sync`, `supports_delivery_receipts`). Keep the Postiz-style registry/manager (`@register_mail_channel`, `MailChannelManager`), but resolve per dispatch after credentials load and expose channel ID in ledger. Provider-specific error mapping to `PreDispatchError`/`AmbiguousSendError`. SMTP reply sync returns `unsupported` unless IMAP is added as a separate inbound provider.
- **LLM:** provider manager in `apps/agent_service`; typed `complete`/`complete_with_tools`; retries only idempotent calls; timeouts; fallback policy (Gemini free → OpenAI → deterministic/refusal) explicit, never silently fabricated content. Prompt/skill version recorded with each run.
- **Search/Scraper:** provider ports for search engines/crawlers with rate limits, robots/SSRF checks, cost accounting; batch runs via worker. No provider-specific `if` in discovery service.
- **Payments/ERP etc. later:** same adapter rule if/when touched.

### 4.5 Configuration, secrets, errors, observable operations

- One validated settings object per process (`pydantic-settings` or current `Settings`), read once at startup; DB-stored settings applied via explicit refresh path and never in the middle of a request. Fail-fast in production for missing required secrets (`SECRET_ENCRYPTION_KEY`, DB URL); optional providers degrade with explicit readiness status (`/api/v2/channels` shows configured/unconfigured).
- **Env parity:** `docker/docker-compose.yml`, `docker-compose.prod.yml`, `.env.example` and CI all receive the same variable set for each service that needs it (API, worker, agent-service). Add a startup config test.
- **Error taxonomy:** domain errors (`NotFound`, `Conflict`, `Forbidden`, `Validation`, `GuardrailViolation`, `BudgetExceeded`, `ExternalServiceError`) mapped by one platform exception handler to consistent HTTP responses. No raw exception text leaked to clients.
- **Resilience:** timeouts on all external HTTP (agent, SMTP/Gmail, search); bounded retries with exponential backoff + jitter only for safe/idempotent operations; circuit breaker for agent-service and providers; bulkheads per task queue (mail dispatch separate from scraping/AI); rate limits per provider; graceful degradation if Redis or agent-service is down (API serves reads, dispatch queues remain in Postgres).
- **Observability:** structured JSON logs with trace/request IDs; RED metrics for API routes; job metrics (queue depth, oldest unprocessed outbox age, dispatch success/fail/ambiguous counts, reply sync lag, worker errors, DLQ size); AI metrics (latency, tokens, provider errors, guardrail blocks); health/readiness endpoints per container. Alert thresholds documented in §10.
- **Caching:** do not add broad caching during refactor. Use Redis only for rate limits/ephemeral locks/queue (existing), and later for hot read models with explicit TTL + invalidation after commit. Never cache secrets/PII without review. DB constraints remain correctness authority (locks are optimizations, not guarantees).

---

## 5. Agent Architecture Plan (Setup, Separation, Unification)

**Goal:** one AI runtime, one LLM gateway, explicit tools and guardrails, no DB access from agent code, human approval for external effects.

### 5.1 Current → target

| Area | Current | Target |
|---|---|---|
| Runtime | `apps/agent_service` exists but production uses `InProcessAgentAdapter`; legacy `src/agents` and `src/ai_engine/agents` call OpenAI directly/inline | `agent-service` container is the only LLM caller; core calls over HTTP contracts; legacy providers bridged/deleted |
| Providers | `LLMProviderManager` in agent-service; legacy `src/ai_engine/agents/providers.py` dynamic import | Single manager with Gemini/OpenAI/deterministic/local; tools-capable interface; recorded provider/model |
| Skills | 70 `SKILL.md` packs moved to `packages/skills/`; `src/ai_engine/skills` paths still referenced | `packages/skills` owned by agent-service skill registry; versioned manifests; restricted skills enforced |
| Tools | `active tools/local + platform` skeletons; legacy agents have tool functions coupled to DB | `ToolAbstract` + `@register_tool` + `ToolManager`; `side_effect: read | draft_write | external_action`; internal HTTP tool gateway with actor scope; no SQL/secrets/generic HTTP |
| Orchestration | `AgentOrchestrator` shell; legacy inline `run_agent` | Typed state graph: route persona → select skills → restricted check → prefetch facts via tool gateway → bounded tool loop (max steps) → output guardrails → trace/approval proposal |
| Persistence/audit | `agent_runs` legacy table; in-memory guardrails; no tool trace in core | Core `agents` module owns runs/steps/tool_calls/approvals; agent-service stateless; append trace per step; record tokens/model/prompt version |
| Guardrails | Some deterministic output rules in agent-service; in-memory budgets/locks core; agents denied approval in controller | Deterministic guardrails at controller/service boundary (DNC, placeholders, unverified claims/links, schema), provider input safeguards, budget/locks in Postgres/Redis atomic, HITL enforced in core domain |
| Personas | 4 characters + 30 legacy registry entries + 3 skill agents = 37 | 4 UI personas (Jelly/Scout/Ledger/Atlas) over shared skills/tools; deterministic report “agents” become normal services/jobs |

### 5.2 Separation rules and deployment

1. Remove production `InProcessAgentAdapter` from `src/platform/clients/agent_client.py` (keep a test double under `tests/`). `build_platform_container` requires `AGENT_SERVICE_URL` in non-test env; readiness reports agent availability. If `AGENT_SERVICE_URL` is unset in production, AI endpoints return 503 with clear config error, not silent in-process fallback.
2. Add `agent-service` to `docker-compose.prod.yml` with resource limits, healthcheck, `AGENT_SERVICE_TOKEN`, `LLM_PROVIDER`, `GEMINI_*`, `OPENAI_*`; add same env vars to API/worker where needed. Ensure `AGENT_SERVICE_TOKEN` is a required secret generated/stored in AWS Secrets Manager. Keep `apps/agent_service/Dockerfile` lean (no Postgres/Node/ffmpeg).
3. Keep contract package `packages/contracts` versioned (add `contract_version` to request/response or path `/v1`); contract tests both sides with fake LLM.
4. **Tool gateway:** core exposes `/internal/v1/tools/*` endpoints (service-token authenticated, actor permissions forwarded in signed/trusted headers or request body, never trusting model-supplied actor/permissions) for read facts (company profile, campaign recipients, financial facts) and draft writes; `external_action` tools are only proposals returned to core and require human approval record before execution. Tools cannot execute SQL, arbitrary URLs, or secrets. Audit every call.
5. **Persistence via core, not agent DB:** agent-service returns trace DTOs; core agent module stores run/step records in the same transaction as the initiating action or via follow-up command. If long-running orchestration is needed, core outbox creates an `agent_run` row and worker calls agent-service; API can poll run status.
6. **Token budget/locks:** move to DB-backed quota table or Redis atomic counters with daily reset; fail closed for AI routes when exhausted; guardrail concurrency lock keyed by entity; record usages from actual responses.

### 5.3 Legacy agent retirement (Phases 2–3)

- Implement generic `POST /v1/complete`/`/v1/agent/run` gateway in agent-service and route legacy LLM callers through it; update `GET /api/agents/registry` `model_ready` to ask agent-service provider manager, not `bool(OPENAI_API_KEY)`.
- Migrate `CFOAgent`, `FundraisingAgent`, `InvestorRelationsAgent` skill packs to `packages/skills`; move their workflows to agent-service or core module use cases.
- Convert the 21 deterministic “agents” in `src/agents/registry.py` into normal module services/jobs (no LLM). Delete duplicate `src/agents`/`src/ai_engine/agents` runners only after all callers/tests move and a deprecation window passes.
- Move `src/funding` AI autopilot into orchestrated workflows/worker jobs over fundraising/grants contracts.

---

## 6. Email Campaign Fast Path (Phase 1)

### 6.1 Target flow

```mermaid
sequenceDiagram
    participant Op as Operator (React)
    participant API as core-api v2 campaigns
    participant DB as PostgreSQL
    participant R as Redis/Celery
    participant W as worker
    participant M as Mail provider
    Op->>API: POST /api/v2/campaigns (draft) + imports/recipients
    Op->>API: optional AI personalize (agent-service, interactive, draft only)
    Op->>API: submit for approval
    Op->>API: approve-and-start (human only)
    API->>DB: state=active, approved_by/at, per-message approval hashes (or campaign approval grant)
    Op->>API: POST /campaigns/{id}/dispatch (Idempotency-Key)
    API->>DB: transaction: outbox event dispatch_requested + dispatch job row
    API-->>Op: 202 {job_id, status: queued}
    R->>W: deliver task (dedupe_key)
    W->>DB: claim due messages; verify campaign active + approval hash; reserve OutreachApproval + SendLedger(RESERVED) + commit
    W->>M: send (unsubscribe footer/List-Unsubscribe)
    alt success
      W->>DB: mark SENT + complete ledger + message SENT; update next step schedule
    else pre-dispatch failure
      W->>DB: FAILED_PRE_DISPATCH (safe retry/re-draft per policy)
    else unknown/ambiguous
      W->>DB: AMBIGUOUS (no auto-retry; human review task)
    end
    W->>DB: sync replies (Gmail) or report unsupported (SMTP w/o IMAP); classify/suppress
```

### 6.2 What to reuse vs rewrite (do not rebuild the safe parts)

**Reuse/extract (from legacy into the v2 module or shared ports):**

- `src/outreach/sending.py`: `SendControls` (approval content hash, suppression lookup, reservation logic), status/working-hours helpers — move SQL behind campaign/outreach repository ports; keep domain invariants.
- `src/integrations/gmail/dispatcher.py`: `OutreachDispatcher` state machine and claim protocol — make provider-agnostic via `MailTransportPort`; move into `campaigns`/`outreach` application/worker service; extend to SMTP/Gmail channels.
- `src/outreach/campaigns.py`: `run_due` sequence staging, daily caps, bounce auto-pause, recipient state transitions — extract the needed use cases; do not keep 1,100-line mixed service.
- `src/outreach/inbox.py` + `src/outreach/replies.py`: reply sync, classification, signed unsubscribe token/link/footer, `opt_out` suppression — extract into service/domain with provider capability check.
- `src/integrations/mail_client.py` / `src/platform/providers/mail/*`: keep `MailChannelManager` registry but split outbound/inbound capabilities and resolve channel per send.

**Replace/fix:**

- Remove synchronous `CampaignTrackingService.dispatch_campaign` send loop from HTTP request path; replace with outbox command + worker handler.
- Fix `SqlAlchemyCampaignTrackingRepository` cross-module writes via CRM/fundraising directory ports (Phase 3 can start with small adapter interfaces now; keep imports inside module infrastructure layer).
- Replace v2’s post-send approval/ledger writes with reservation-before-send and pre-send hash verification.
- Add `outbox_events` (and `inbox_events` if needed), worker task registry, dispatch job status endpoint, migrations.
- Add explicit channel capability reporting and real reply sync for supported providers.

### 6.3 Ordered PR slices (1–2 weeks, parallelizable)

| Slice | Content | Owner | Tests / acceptance |
|---|---|---|---|
| **1.0 Contracts & failing tests** | Lock v2 API response shapes; add architecture/unit tests for approval gate, dispatch 202, reserve-before-send, content hash, suppression, unsubscribe, SMTP reply-unsupported, channel resolution; create migration for `outbox_events` (+ dispatch job status if separate) | Rudresh | Tests fail on current code for the right reasons; migration verify script passes |
| **1.1 Domain/transaction hardening** | Domain rule dispatch only `active`; `approved_by/at`; move routing/session commits out of routers (request-scoped commit dependency/UoW); central error mapping; remove post-send approval creation | Rudresh | Unit tests for all transitions; no `session.commit()` in campaign router |
| **1.2 Outbox + worker dispatch** | Outbox writer/relay; Celery task `dispatch_campaign_due` with dedupe; worker uses extracted `DispatchService` + `MailTransportPort`; `POST /dispatch` returns 202 + status endpoint; disable legacy/v2 competing path safely | Rudresh | Integration test with Postgres + fake mail: concurrent dispatch sends once; crash-after-provider → AMBIGUOUS, no retry |
| **1.3 Send safety parity** | Extract/port reservation, approval hash check, suppression full scopes, working hours, global/campaign daily caps, unsubscribe footer/headers, channel resolution per dispatch, real provider error classes, fix hardcoded provider | Narendra + Rudresh | Fake SMTP/Gmail tests; suppression race test; link/header test; daily quota test |
| **1.4 Reply sync & suppression** | Gmail reply sync via provider; SMTP returns explicit unsupported unless IMAP provider added; bounce/unsubscribe auto-suppress; dedupe inbound; manual reply classification remains | Narendra | Gmail fake + unsupported SMTP tests; suppression added exactly once |
| **1.5 Multi-step sequences** | Due step staging with `wait_days`; stop on reply/pause/cancel/bounce; daily cap across steps; `then_nurture` behavior; include in worker tick | Rudresh | Integration test: step 2 waits N days; reply stops sequence; pause holds queued reservations |
| **1.6 Feature parity + UI wiring** | Port necessary v1 features (templates/ready, candidates/add from CRM/investors, note/suggest-note, test send, work/dispatch status polling, auto-enrol if in scope, sending-mode approval/enact); update React CampaignsPage for 202 + status/err states | Narendra | E2E smoke against API + fake provider; parity checklist signed off |
| **1.7 Deploy config & runbook** | Prod compose env for SMTP/Gmail/Gemini/agent-service; worker credential loading; healthchecks; outbox relay/worker health; SMTP/Gmail setup docs; rollback steps; observability metrics | Narendra + Rudresh | Staging deploy with Mailpit/fake SMTP; prod smoke test to internal address; rollback rehearsed |

**Rule for slice 1.7 / rollout:** ship behind a feature flag (`CAMPAIGNS_V2_DISPATCH_ENABLED`) if needed; keep legacy dispatch job active only for legacy-era campaigns until v2 parity verified, then disable legacy writes and redirect old routes to v2.

### 6.4 Feature-parity checklist (v1 → v2 before retiring v1 campaign routes)

- [ ] Templates + field placeholders + readiness (`/campaigns/ready`, `/campaigns/templates`)
- [ ] Create draft, edit, submit, approve/start, pause/resume/cancel, reopen (reopen v2 route exists? verify/add)
- [ ] Import CSV/Excel; dedupe; invalid rows; suppression blocking
- [ ] Add/remove people from CRM contacts / investor persons; candidates listing; per-recipient notes + suggest note
- [ ] AI draft/personalize/rewrite/scrape through agent-service with guardrails and HITL
- [ ] Per-message edit with approval revocation/re-approval semantics
- [ ] Test email to self (`/campaigns/{id}/test`)
- [ ] Work/progress status (AI draft progress, human-readable)
- [ ] Sending modes (draft_only/approval/controlled) incl. two-person approval/enact for controlled sending
- [ ] Auto-enrol by segment/stage/score (or explicitly defer with UI disabled)
- [ ] Multi-step wait days, then_nurture, stop on reply/unsubscribe/bounce, bounce auto-pause
- [ ] Reply sync (Gmail), manual reply classification/revert, auto-suppression
- [ ] Analytics (sent/failed/queued/reverted/reply breakdown) and single-recipient tracking details
- [ ] Audit log entries for state changes, approvals, suppression changes, dispatch outcomes

### 6.5 Phase 1 exit criteria and rollback

**Exit criteria**

1. An operator can create a campaign, import recipients, approve/start, click dispatch, receive `202`, and a worker sends via configured SMTP/Gmail within the working-hours window; no real email is sent by tests.
2. Automated integration test proves: draft/pending campaign cannot send; concurrent dispatch requests produce one send per recipient/step; retry after crash yields at most one external send; content edit after approval blocks send; suppressed address never sends; unsubscribe link suppresses.
3. Reply sync works for Gmail; SMTP accurately reports unsupported; bounces/unsubscribes suppress; UI shows dispatch/reply status.
4. Prod compose has working configuration path for agent-service/AI and mail providers; staging smoke passes; rollback (`previous` image + DB restore) documented.
5. Legacy campaign send path is either routed through the same extracted dispatcher or disabled with feature flag; no two independent senders.

**Rollback:** feature-flag off v2 worker dispatch; legacy dispatcher remains available for legacy-owned campaigns until cutover complete. DB migrations are additive (outbox/channel/columns) and safe to leave in place on rollback; never destructive in Phase 1.

---

## 7. Phased Migration Roadmap

Owners: **R** = Rudresh, **N** = Narendra. Each phase ends with a short written update appended to this doc and a demo; no phase proceeds on unresolved P0 defects.

### Phase 0 — Foundation and guardrails (Week 1)

| Item | Deliverable | Exit criteria |
|---|---|---|
| Branch/worktree | `refactor/service-architecture` integration branch off current `backendRefactor` HEAD; feature branches per slice; worktrees for parallel work | Protected branch; PR template references this plan |
| Skills installed | `.agents/skills/*` + `.agents/skills-lock.json`, root `AGENTS.md` | Agents read HIMS skills + plan; skill files tracked |
| Scope/contracts | Freeze `/api/v2/campaigns` contract; parity checklist §6.4 | Both owners agree on Phase 1 scope |
| CI baseline | Re-enable lint incrementally for touched paths; strict mypy for `src/platform` and new modules; Docker smoke `import src.dashboard.backend.main`; keep migration verify/test gates | CI red on architecture violations/new type errors in touched scope |
| Config safety | Fail-fast prod config test for required vars; remove hardcoded prod CORS; fix ECR tag lifecycle prefix; start Terraform remote state task | Staging parity env documented; no silent agent fallback in prod |
| Observability baseline | Request IDs to logs; outbox/job metrics stubs | Dashboards/alerts list agreed |

**Owner:** R architecture/CI backend; N CI/deploy/config. **Rollback:** doc/config-only changes revert via PR.

### Phase 1 — Email campaigns vertical slice (Weeks 1–2)

Deliver slices in §6.3. **Exit criteria:** §6.5. **Rollback:** feature flag + additive migrations + legacy path retained read-only/disabled per §6.5.

### Phase 2 — Agent service separation and unification (Weeks 2–4)

- Add prod `agent-service` container + env/secrets/healthchecks; remove production `InProcessAgentAdapter`; HTTP client timeout/retry/circuit breaker; `/internal/v1/tools/*` gateway with authenticated actor forwarding.
- Unified `LLMProviderManager` complete/tool calling; skills registry from `packages/skills`; tools registry (`ToolAbstract`, side-effect classes); orchestrator state graph; guardrails & quota/locks in DB/Redis; persist `agent_runs`/`agent_steps`/`agent_tool_calls` via core agents module.
- Bridge legacy `src/ai_engine/agents/providers.py` to agent-service `/v1/complete`; update readiness/registry; migrate CFO/Fundraising/IR skills; turn deterministic agents into module services; delete duplicate runners after deprecation.
- Async long-running AI jobs via outbox/worker for batch personalize/scrape/research; interactive endpoints keep sync with strict timeout/circuit breaker.

**Exit criteria:** zero LLM SDK imports outside `apps/agent_service` (architecture test); prod AI readiness works with Gemini/OpenAI; agent-service has no DB/`src.*` imports; every tool call audited; HITL enforced for external actions; run trace visible in API; legacy agent routes delegate or are retired. **Rollback:** AI endpoints flag off to clear 503/config message; campaign email path must not depend on AI being available.

### Phase 3 — Platform kernel and module boundaries (Weeks 3–5)

- Consolidate `deps.open_session`/legacy `get_db` to one async session lifecycle (commit-on-success dependency or UoW); replace per-route `refusals()` with central domain exception handlers; migrate remaining legacy routers.
- Create `src/platform` kernel pieces (config, db, errors, context/trace, outbox, auth policies, observability) and `src/modules` layout. Start moving campaigns repository cross-module reads/writes behind CRM/fundraising contracts; remove `src/platform/clients/agent_client.py` production in-process import.
- Add import-linter/AST architecture checks: routers/services must not import SQLAlchemy; modules only via contracts; one owner per table; agent-service isolation. Add tests for all v2 routes' permission rules.
- Fix Celery `_alone()` engine dispose per task; unify logging/tracing; clean up deprecated `src/linkedin` shim and private helper imports from `src/startups/collector.py` into a shared util/contract.

**Exit criteria:** CI enforces boundary rules; no new SQL outside repositories; one transaction convention; campaigns module has no ORM imports of sales/investors tables; tests green; legacy v1 campaign writes disabled and routes mapped/deprecated. **Rollback:** each router migration is per-PR; keep legacy endpoint adapter until v2 equivalent verified; migrations additive.

### Phase 4 — Discovery and enrichment module (Weeks 5–7)

- Move crawler/search/email verification/dedup into `modules/discovery` with provider ports, rate limits, cost accounting, SSRF/robots checks, async worker jobs, and result contracts to CRM/fundraising/grants.
- Remove private coupling to `src/startups/collector.py`; enforce LinkedIn policy centrally; expose discovery run status/history; avoid LLM in deterministic verification.
- Ensure `find-leads`/`find-investors`/`find-grants` automation jobs call module use cases, not legacy SQL functions.

**Exit criteria:** discovery jobs run through worker with idempotent outputs; duplicates handled by DB constraints; provider swap tests; no direct cross-domain table writes. **Rollback:** feature flag old jobs vs new job handlers per job; both write behind same contracts.

### Phase 5 — CRM, fundraising, grants modules (Weeks 6–9)

- Split `src/sales` → `modules/crm`, `src/investors`+`src/fundraising` pieces → `modules/fundraising`, `src/grants` → `modules/grants`, eliminate `src/funding` overlap: deterministic logic moves to domain services, AI autopilot becomes agent-service workflows + worker jobs.
- Port the 75-route sales router / 60-route fundraising router in batches of related use cases: DTOs, policies, service/domain, repos. Keep route paths `/api/sales/*`, `/api/fundraising/*`, `/api/grants/*` stable or redirect to `/api/v2/*` with frontend update.
- Replace cross-module `_company_name_from`/`_is_publisher`/`_host` imports with shared utilities/contracts.

**Exit criteria:** each domain has a contracts file and enforced boundary; no cross-module ORM; frontend flows still work (E2E for top flows: CRM pipeline, investor pipeline, grant list/apply); legacy modules become thin re-export adapters then removed. **Rollback:** route-by-route PRs behind existing API paths; keep old implementation callable until parity test passes.

### Phase 6 — Content Studio extraction/retirement and frontend consolidation (Weeks 8–12)

**Decision gate first:** is Content Studio still a product? If no → archive/remove from runtime and delete deps; if yes → extract.

- If keep: move `src/content_studio` to `apps/content_studio` (own Dockerfile/container/schema/migrations), replace ASGI `Gateway` with Caddy path routing `/studio` (and `/studio/obs/v1` etc.), fix unpooled psycopg → `psycopg_pool`, replace in-process threads with worker tasks, unify or explicitly bridge auth; remove Node 22/HyperFrames/GSAP/ffmpeg/Playwright from core API image.
- Consolidate `src/marketing` vs Content Studio: pick one workflow; keep native marketing briefs/approvals in core if lightweight, link to Studio by ID via contracts.
- Finish React frontend: remove legacy vanilla `/ui` serving after all workspaces migrated; TanStack Query caching, no destructive reloads, drawers/forms, server pagination; keep Information Architecture grouped (5–6 workspaces), not 33 tabs.
- CI: split images/workflows per app; keep preserve AWS/Terraform, fix remaining infra bugs (remote state, config delivery via CI, dev deps out of prod image).

**Exit criteria:** core API image no longer contains Studio/Node/ffmpeg deps; Studio deploys/rolls back independently (or is gone); one UI; E2E smoke for main flows. **Rollback:** keep old gateway path behind config until Caddy route verified; image rollback via immutable SHA.

### Phase 7 — Finance/ops cleanup, scaling evolution, deletion (Weeks 10–14)

- Normalize `finance`/`banking`/`spending`/`tax`/`compliance`/`erp` and `workspace` (projects/tasks/docs/reports/meetings/workflows) into modules with repositories/contracts; keep ERPNext isolated over REST.
- Remove all remaining legacy v1 routes/services/tables only with expand-contract migration + verified zero usage; update docs and generate cleanup report.
- Scaling triggers (measure first): if API p95/CPU grows, scale stateless API behind Caddy/ALB; if queue lag grows, add worker replicas/separate queues per workload (mail vs scraping vs AI); move Postgres to RDS when single EC2 risk exceeds cost tolerance; add read replica only when read load measured; keep t3.medium until metrics show limit. Agent-service scales independently; Content Studio scales media workers separately.
- Production readiness: SLOs/alerts (§10), runbooks, backup restore drill, secret rotation, cost review.

**Exit criteria:** old paths deleted; architecture tests green; observability dashboard live; documented scale triggers; no P0/P1 audit items open.

---

## 8. Work Split for Rudresh and Narendra

| Stream | Rudresh | Narendra |
|---|---|---|
| Phase 0 | Branch/plan, module conventions, CI architecture tests design | CI/config fixes, env parity, ECR/CORS, deploy smoke |
| Phase 1 | Domain/UoW/outbox/worker dispatch, legacy engine extraction, reservation/content hash, migrations, integration tests | Mail provider ports (SMTP/Gmail capabilities), reply sync/suppression, React dispatch status/test send, parity endpoints, staging deploy |
| Phase 2 | agent-service separation, orchestrator/tools/gateway, core agent run persistence, legacy provider bridge | LLM provider config/secrets, contract tests, UI wiring for async AI runs/traces, prod compose agent-service |
| Phase 3 | Platform kernel, session/error unification, boundary enforcement, cross-module ports | Incremental router migrations + permission tests, Celery engine fix, docs |
| Phase 4–5 | Domain extraction sequence/boundaries, critical path (campaigns→CRM/fundraising) | Module router migrations, frontend API updates/E2E, discovery workers |
| Phase 6–7 | Content Studio decision/extraction architecture, scaling review | Studio container/pooling/auth routing, UI consolidation, cleanup verification |

Rules: one owner per PR; the other reviews; no branch lives > 3 days without merge; shared schema decisions documented in this file or an ADR (`docs_rs/adr/` optional). Keep a daily 10-min unblock sync.

---

## 9. Branch, Worktree and CI Strategy

- `main`: protected; only released states via PR from `refactor/service-architecture` after phase gates (or continue integrating small PRs directly to main once Phase 1 stabilizes; pick one and keep consistent).
- `refactor/service-architecture`: integration branch for Phases 0–1 (and optionally through Phase 3), with short-lived branches:
  - `refactor/p1-outbox-dispatch`, `refactor/p1-mail-providers`, `refactor/p1-reply-sync`, `refactor/p2-agent-service-prod`, etc.
- Use `git worktree` for parallel work only when both owners need different branches checked out; otherwise branches in one worktree are fine. `tools.opencode.worktree_*` or `git worktree add ../deeptech-wt-<slice> <branch>`.
- Commit/PR discipline: additive migrations separate from behavior where possible; feature flags via env/config; no secrets in commits; update `.env.example` with every new variable.
- CI gates after Phase 0: tests, `scripts/verify_migrations.py`, ruff/black/isort on changed paths (then repo-wide), strict mypy on new modules/platform, architecture boundary tests, Docker build + smoke import `src.dashboard.backend.main` and `apps.agent_service.main`, OpenAPI permission-rule test. Keep AWS deploy on `main` only; do not deploy feature branches to prod.
- Docker: keep multi-stage build, non-root, healthchecks, resource limits, immutable tags, SSM deploy, backups. Add separate Dockerfile/build path for agent-service (already exists) and later content-studio; do not bake agent/studio deps into core API image longer than necessary.

---

## 10. Testing, Observability and Acceptance

### 10.1 Test pyramid

- **Domain/unit (fast, no DB):** campaign state machine, approval/hash rules, suppression normalization, reply classifier, schedule due-date logic, guardrail rules, provider error mapping. Use in-memory repositories/fakes.
- **Integration (Postgres + Redis):** repository queries, migrations verify, outbox write/relay, worker dispatch idempotency/concurrency (`FOR UPDATE SKIP LOCKED`, unique constraints), inbox dedupe, cross-module contract adapters, RBAC route rules. Use a fake mail transport and local Mailpit SMTP; never real providers.
- **Contract tests:** agent-service HTTP request/response against `packages/contracts`; fake LLM provider; tool gateway auth/permission tests; reverse import tests.
- **E2E smoke:** React campaign flow: create → import CSV → AI personalize (fake agent) → submit → approve → dispatch 202 → poll status → analytics; CRM/fundraising smoke after Phase 5; Studio smoke after Phase 6.
- **Migration safety:** existing `verify_migrations.py` tests empty DB, legacy adoption, concurrent startup, downgrade/upgrade; add data-preserving upgrade tests for new tables/columns.
- **Test data:** factory helpers per module; deterministic clock injection; no time-of-day flaky tests (see CI bug history).

### 10.2 Metrics / logs / alerts (Phase 1+)

- **Mail:** sends by status (`sent`, `failed_pre_dispatch`, `ambiguous`), per-campaign failure rate, oldest reserved/outbox age, reply sync lag/errors, suppression additions, queue depth, worker task duration.
- **Agent:** requests by persona/provider/model, latency p50/p95, tokens/day, guardrail block rate, circuit-open count, failure/timeouts.
- **API/DB:** p50/p95 latency per route group, 5xx rate, DB pool saturation, slow queries, migration failures, Celery worker/scheduler heartbeat.
- **Alerts:** outbox oldest item > 5 min; any `AMBIGUOUS` send awaiting review; send failure spike > threshold; worker/beat down; agent-service down; backup staleness; disk > 80%; repeated secret/auth failures.
- Logs include `request_id`, `campaign_id`, `message_id`, `ledger_id`, `agent_run_id` (IDs only, not email bodies/secrets).

---

## 11. Concrete File / Module Move Map

| Current | Target | Action / phase |
|---|---|---|
| `src/platform/*` | `src/platform/*` (kernel) | Keep, add UoW/outbox/context/observability/architecture tests (P3) |
| `src/platform/modules/campaigns/*` | `src/modules/campaigns/*` | Move + fix send path, cross-module ports (P1–P3) |
| `src/platform/clients/agent_client.py` | `src/platform/clients/agent_client.py` HTTP only | Remove in-process import/production fallback (P2) |
| `apps/agent_service/*` | `apps/agent_service/*` | Finish orchestrator/tools/skills/guardrails; prod container (P2) |
| `src/outreach/{campaigns,sending,replies,inbox,assistant}.py` | campaigns module services/domain/worker | Extract proven send/schedule/reply logic; delete legacy module after parity (P1–P3) |
| `src/dashboard/backend/routers/campaigns.py` | thin legacy adapter/deprecated | Keep read/compat only, then delete (P1/P3) |
| `src/sales/*` | `src/modules/crm/*` | Router batches → module layering (P5) |
| `src/investors/*`, `src/fundraising` pieces | `src/modules/fundraising/*` | Contracts + repos (P5) |
| `src/grants/*`, `src/funding/*` | `src/modules/grants/*` + agent workflows | Split deterministic vs AI (P5/P2) |
| `src/crawler`, `src/search_engines`, `src/email_verification`, `src/deduplication`, `src/startups` | `src/modules/discovery/*` | Provider ports, worker jobs (P4) |
| `src/agents/*`, `src/ai_engine/agents/*` | core agents module (runs/audit) + `apps/agent_service` | Bridge then delete duplicates (P2–P3) |
| `src/content_studio/*` | `apps/content_studio/*` or archive | Decision gate, own deploy (P6) |
| `src/dashboard/frontend/*` (vanilla) | delete after React parity | P6 |
| `frontend/*` (React) | keep, evolve | API updates for v2/202/polling (P1/P6) |
| `docker/docker-compose*.yml`, `Dockerfile`, `.github/workflows/ci.yml` | retain + split images/workflows | Fix env/CI bugs, add agent-service prod, later studio (P0/P2/P6) |

---

## 12. Risks, Open Decisions and Mitigations

| Risk / decision | Impact | Mitigation / decision owner |
|---|---|---|
| Two send engines race during migration | Duplicate or inconsistent sends | Single worker dispatch path; phase flag; legacy job restricted/disabled; idempotency tests (P1) |
| Legacy v2 behavior regression / missing features | User-visible loss when switching UI | Parity checklist §6.4; keep v1 read-only until signed off; feature-flag cutover |
| SMTP cannot fetch replies | Users expect reply tracking | Explicit channel capability + UI message; optionally add IMAP inbound provider later; prioritize Gmail OAuth or configure forwarding to Gmail/IMAP |
| Production config gaps (agent-service/AI/mail secrets) | AI/SMTP functions silently unavailable | Env parity test + prod compose fix in P0/P1/P2; readiness endpoint reflects config; fail-fast for required secrets |
| Single EC2 / Postgres SPOF | Downtime/data loss | Preserved backups/restore check; alerting; RDS/eval at Phase 7 trigger; no premature multi-region |
| Content Studio product ownership | Wasted extraction effort if product is dead | Decision gate before Phase 6; archive option explicit |
| 2-person capacity vs scope | Phases slip / half-done boundaries | Phase 1 is only must-do now; defer Phases 4–7; each phase one vertical slice at a time; no big-bang |
| Add-on scope creep (new AI features while refactoring) | Refactor never converges | Freeze new feature work except mail path critical fixes; log requests for after Phase 2 |
| Time-dependent/flaky tests or provider calls in CI | Red CI / unreliable deploys | Deterministic clock injection, fake providers, keep migration/security gates; no live email/LLM in tests |
| Multi-workspace need emerges | Single-workspace assumptions leak | Re-scope before external users: add explicit workspace scoping in Phase 3 migrations |

**Open decisions to confirm with both owners before/at Phase 0:**

1. Content Studio: keep as separate product (extract) or archive/delete? (Needed by Phase 6, not Phase 1.)
2. Production mail provider priority: Gmail OAuth first vs SMTP primary? (SMTP is now implemented; plan supports both, but reply sync differs.)
3. Are core domains true product scope or should finance/ops be archived later? (Affects Phase 7 depth; do not block Phase 1–3.)
4. Commit to single-workspace internal platform for the next 6 months? If not, schedule workspace scoping earlier.

---

## 13. Immediate First 10 Days (Action Checklist)

1. **DONE / this commit:** create `refactor/service-architecture` branch, install `.agents/skills` + lockfile, add `AGENTS.md`, write this plan.
2. **Day 1–2 (R):** PR 1.0 — failing tests for approval gate/202 dispatch/reserve-before-send/suppression/unsubscribe/channel capability; add `outbox_events` migration; CI architecture-test skeleton.
3. **Day 1–2 (N):** PR 0 — env parity check, fix prod compose required vars, fix hardcoded CORS/ECR lifecycle mismatch, Docker smoke import check; set up Mailpit/staging mail test account.
4. **Day 3–5 (R):** PR 1.1 + 1.2 — domain/transaction hardening, outbox relay, worker dispatch with extracted reservation/dispatcher state machine, `POST /dispatch` 202 + status endpoint; disable competing path.
5. **Day 3–5 (N):** PR 1.3 — provider port split/capabilities, channel resolution per dispatch, SMTP/Gmail send tests, unsubscribe footer/headers + reply sync behavior.
6. **Day 6–8 (R+N):** PR 1.4–1.6 — reply sync + suppression, multi-step due staging, parity ports (templates/test mail/candidates/notes/work status), React polling/status UI, E2E smoke.
7. **Day 9–10:** staging deploy + fake SMTP smoke; prod internal-address smoke; metrics/alerts; demo + update `docs_rs/11_…` status; confirm Phase 2 agent-service production split.

**Definition of success for the migration overall:** a developer can add or change a feature in one module without touching another module's tables or internals; every side effect is durable/replayable and idempotent; AI is isolated, observable, and guardrailed; email campaigns are safe and working now; and the next service split (if any) is driven by measured scale, not by structural mess.
