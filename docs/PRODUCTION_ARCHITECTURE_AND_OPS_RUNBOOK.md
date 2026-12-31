# Production Architecture, Contract Inventory & Operations Runbook

> **Status:** Active target architecture (Phases 0–7 implemented and verified).
> **Deployment Manifest:** `docker/docker-compose.prod.yml` + `docker/Caddyfile` + `apps/agent_service/Dockerfile` + `apps/content_studio/Dockerfile`.

---

## 1. Production Microservice Topology

Caddy terminates TLS (`443` / HSTS) and fans traffic out to **3 isolated ASGI services** while keeping PostgreSQL, Redis, Celery workers, and Beat strictly on internal Docker networks:

| Container | Port | Networks | Memory / PIDs | Responsibility | Health Probe |
|---|---|---|---|---|---|
| `caddy` | `80/443` | `edge` | `128M / 512` | TLS termination, edge routing (`@studio` → `content-studio:8200`, default → `api:8000`) | `http://127.0.0.1:2019/config/` |
| `api` | `8000` | `default, edge` | `768M / 512` | Core Platform API (`/api/v2/*`, `/internal/v1/*`, Auth/RBAC, React `/app/` SPA) | `GET /livez`, `GET /readyz`, `GET /health` |
| `agent-service` | `8100` | `default` | `384M / 256` | Stateless AI orchestrator (Jelly/Scout/Atlas/Ledger, 70 `SKILL.md`, LLM providers, SSRF-safe web scraper). **Zero DB access.** | `GET /livez`, `GET /readyz`, `GET /health` |
| `content-studio` | `8200` | `default, edge` | `512M / 256` | Standalone Content Studio (video, carousels, industry news, social publishing, OBS `/obs/v1/*`) | `GET /livez`, `GET /readyz` |
| `worker` | — | `default` | `1536M / 512` | Celery worker (`-Q mail,celery,media`, `acks_late=True`, `reject_on_worker_lost=True`, 30m limit) | `celery inspect ping` |
| `scheduler` | — | `default` | `256M / 512` | Single Celery Beat instance (`outbox_tick`, sequence staging, stuck dispatch sweeper) | `/proc/1/cmdline` |
| `db` | `5432` | `default` | `512M / 512` | PostgreSQL 15 (source of truth; Alembic head `20270111_26`) | `pg_isready` |
| `redis` | `6379` | `default` | `256M / 512` | Celery broker + guardrail locks (`--maxmemory 200mb --maxmemory-policy noeviction`) | `redis-cli ping` |

---

## 2. Canonical `/api/v2/*` & `/internal/v1/*` Boundaries

- **Core Public v2 Modules (`54` strictly typed Pydantic routes, zero router `.commit()`):**
  - `/api/v2/campaigns/*`, `/api/v2/suppressions/*`, `/api/v2/sending-modes/*`, `/api/v2/channels`
  - `/api/v2/agents/{personas,skills,tools,providers,run}`
  - `/api/v2/crm/{accounts,contacts}` (keyset cursor pagination)
  - `/api/v2/fundraising/{firms,people,rounds}` (keyset cursor pagination)
  - `/api/v2/grants/{applications,applications/{id}/summary}`
  - `/api/v2/discovery/{providers,search}` (session-free external HTTP search)
- **Fail-Closed Internal Gateway (`X-Service-Token` + `X-Caller-Permissions`):**
  - Core API → `agent-service`: `GET /internal/v1/{workspace/snapshot,campaigns,campaigns/{id}/summary,crm/search,investors/search,finance/facts,company/profile}`
  - Core API ↔ `content-studio`: `GET /internal/v1/sessions/{id}/studio-role` and `POST /internal/studio/sessions`

---

## 3. Instant Zero-Downtime Rollback Toggles

Every major architectural cutover is reversible with a single environment variable change in `.env` + `docker compose up -d`:

| Feature | Production Default | Safe Rollback Setting | Effect |
|---|---|---|---|
| Campaigns v2 async outbox dispatch | `CAMPAIGNS_V2_DISPATCH_ENABLED=true` | `CAMPAIGNS_V2_DISPATCH_ENABLED=false` | Pauses v2 live dispatch safely; additive tables remain intact |
| Standalone Content Studio container | `CONTENT_STUDIO_MODE=external` | `CONTENT_STUDIO_MODE=embedded` | Re-enables in-process `Gateway` inside `api` |
| React `/app/` primary UI cutover | `PRIMARY_UI_PATH=/app` | `PRIMARY_UI_PATH=/ui` | Reverts `GET /` and account emails to legacy `/ui/#/` |
| Cross-campaign recipient cooldown | `OUTREACH_COOLDOWN_DAYS=7` | `OUTREACH_COOLDOWN_DAYS=14` (or `0`) | Adjusts duplicate-recipient protection window without deploy |

---

## 4. Handling `AMBIGUOUS` Outbound Sends (Never Auto-Retry)

If the worker crashes or times out **after** handing a message to SMTP/Gmail and **before** receiving a confirmation receipt, `send_ledger.dispatch_status` is recorded as `AMBIGUOUS` and is **never auto-retried** (preventing duplicate cold emails).

1. Inspect affected rows:
   ```sql
   SELECT id, message_id, recipient_address, provider, reserved_at, error_detail
   FROM send_ledger
   WHERE dispatch_status = 'AMBIGUOUS'
   ORDER BY reserved_at DESC;
   ```
2. Check the Sent folder of the configured mailbox (`SMTP_FROM` or `GMAIL_SENDER_ADDRESS`) for `recipient_address` around `reserved_at`.
3. If the email **was delivered**, mark `dispatch_status = 'SENT'`, `completed_at = NOW()`. If it **was not delivered**, delete the `AMBIGUOUS` ledger row (or re-queue via a new approved draft).

---

## 5. Observability & Scale-Up Triggers (Act Only on Measured Load)

- **Prometheus RED Endpoint:** `GET /metrics` (private/loopback/internal network only) exports `http_requests_total`, `http_request_duration_seconds`, `agent_circuit_breaker_state`, and `campaign_dispatch_outcomes_total`.
- **Scaling Triggers:**
  1. **Add PgBouncer** when active Postgres connections sustain >60% of `max_connections`.
  2. **Move to Managed RDS + ElastiCache + S3** (removing local `postgres_data` and `app_data` volumes) before adding a 2nd EC2 application host.
  3. **Build separate ECR images** for `apps/agent_service/Dockerfile` and `apps/content_studio/Dockerfile` (`AGENT_ECR_IMAGE`, `CONTENT_STUDIO_ECR_IMAGE`) when independent release cadences are needed.
