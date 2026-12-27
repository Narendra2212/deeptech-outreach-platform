# Complete End-to-End System Flows

This document explains **how everything actually flows at runtime**—from container startup to HTTP requests, authentication, background automation, AI agents, and business domains.

---

## 1. Startup & Boot Flow

When the `api` container starts (`uvicorn src.dashboard.backend.main:app --host 0.0.0.0 --port 8000`), FastAPI's `lifespan` in `src/dashboard/backend/main.py:67-86` executes three steps synchronously before serving traffic:

```mermaid
sequenceDiagram
    participant Uvicorn as Uvicorn Process
    participant Lifespan as main.py lifespan()
    participant Alembic as src/database/migrate.py
    participant Secrets as app_secrets table
    participant Studio as src/content_studio/app.py

    Uvicorn->>Lifespan: Startup
    Lifespan->>Alembic: upgrade_database() in threadpool
    Note over Alembic: Takes pg_advisory_xact_lock\nRuns sync psycopg2 Alembic migrations (24 files)
    Lifespan->>Secrets: apply_stored_credentials()
    Note over Secrets: Decrypts Fernet secrets into runtime os.environ
    Lifespan->>Studio: content_studio.start() in threadpool
    Note over Studio: Runs 42 raw SQL migrations in content_studio schema\nSpawns in-process fastlane.py daemon thread
    Lifespan-->>Uvicorn: Ready (/health returns 200)
```

Meanwhile, Celery workers (`src/scheduler/celery_app.py`) hook `worker_process_init` and `task_prerun` to reload decrypted credentials from `app_secrets` so API keys added via the UI reach background tasks without restarting containers.

---

## 2. HTTP Request & Dual-App Routing Flow

Every HTTP request hits an **outermost raw ASGI middleware** (`Gateway` in `src/content_studio/gateway.py`) that splits traffic between two completely different FastAPI applications living in the same Python process:

```mermaid
flowchart TD
    Req["Incoming HTTP Request"] --> GW{"Gateway ASGI Middleware\n(src/content_studio/gateway.py)"}

    GW -->|"Matches /admin, /approvals,\n/industry-news, /obs/v1,\n/jobs, /api/v1, /logout..."| StudioCheck["Check content_studio cookie\nVerify platform_session_id still active\nSync role changes"]
    StudioCheck --> StudioApp["src/content_studio/app.py\n(222 routes, psycopg v3, f-string HTML)"]

    GW -->|"Everything else:\n/ui/*, /api/*, /health"| CORS["CORSMiddleware"]
    CORS --> AuthMW["HTTP Auth & RBAC Middleware\n(src/core/middleware.py)"]

    AuthMW -->|"Static /ui/*"| SPA["Vanilla JS SPA\n(src/dashboard/frontend/)"]
    AuthMW -->|"Public /health or\npublic_router"| PublicHandler["Public Endpoints\n(Data room links, unsubscribe)"]
    AuthMW -->|"/api/*"| PermCheck{"required_permission(method, path)\n(src/core/permissions.py)"}

    PermCheck -->|"No matching rule or\nmissing permission"| Deny["401 / 403 Deny-by-Default"]
    PermCheck -->|"Authorized\n(Bearer token / X-API-Key / LOCAL_DEV)"| Router{"Which Router?"}

    Router -->|"Legacy (4 routers + main.py)"| GetDB["get_db() — auto-commits\non request exit"]
    Router -->|"Newer (26 routers)"| OpenSession["deps.open_session() — manual\nawait session.commit() + refusals()"]

    GetDB --> PG[("PostgreSQL (public)\nvia asyncpg")]
    OpenSession --> PG
```

### How the User Jumps Between the Two UIs (The Cookie Bridge)
1. User logs into the Vanilla SPA (`/ui/`) → receives a Bearer session token stored in `sessionStorage`.
2. User clicks the **"Content studio"** tab (`#/studio`).
3. `src/dashboard/frontend/js/views/studio.js` calls `POST /api/marketing/studio/open`.
4. `src/dashboard/backend/routers/marketing.py:397-407` maps the platform user's permissions to a Content Studio role (`viewer`/`editor`/`manager`/`admin`/`owner`), inserts a row in Content Studio's `sessions` table linked to `platform_session_id`, and sets an HTTP-only `content_studio` cookie.
5. The frontend executes `window.location.replace('/admin/pipeline')` — leaving the SPA completely.
6. On every Content Studio request, `Gateway.check()` verifies the platform session is still valid. Clicking Logout in Content Studio redirects back to `/ui/#/marketing`.

---

## 3. Background Execution, Scheduling & AI Agent Flows

There is **no single background job paradigm**. Work executes across **4 separate mechanisms**:

```mermaid
flowchart LR
    subgraph BeatLayer["1. Celery Beat (1-min ticks)"]
        B1["automation_tick"] --> DBScan["src/automation/service.py:tick()\nSELECT ... FOR UPDATE SKIP LOCKED"]
        DBScan --> Enq1["run_automation.apply_async(run_id)"]
        B2["studio_tick"] --> StudioLight["Content Studio light jobs\n(psycopg v3)"]
        B3["studio_media"] --> StudioHeavy["Content Studio video/carousel renders\n(Postgres advisory lock 7240051)"]
    end

    subgraph HTTPLayer["2. Triggered from HTTP Routers"]
        R1["routers/automations.py"] --> Enq1
        R2["routers/campaigns.py"] --> Enq2["prepare_campaign (Celery)"]
        R3["routers/funding.py"] --> Enq3["do_funding_work (Celery)"]
        R4["routers/accounts.py"] --> BG["FastAPI BackgroundTasks\n(auth emails)"]
        R5["routers/agent_registry.py\nrouters/agents.py"] --> Inline["Inline in HTTP request!\nasyncio.timeout(agent.seconds)"]
    end

    subgraph InProc["3. In-Process Daemon Threads"]
        FL["content_studio/fastlane.py"] --> Threads["threading.Thread &\nThreadPoolExecutor\n(video, news, autopilot)"]
    end

    Enq1 --> Worker["Celery Worker\n_alone(): asyncio.run() + engine.dispose()"]
    Enq2 --> Worker
    Enq3 --> Worker
```

### Key Automation Jobs (`src/automation/jobs.py:JOBS`)
- **Discovery & Crawling:** `crawl-opportunities`, `deep-crawl`, `find-leads`, `find-grants`
- **Outreach & Inbox:** `send-mail`, `read-replies`
- **Funding AI:** `funding-autopilot`
- **Finance & Ops:** `read-bank`, `tax-papers`, `prepare-papers`
- **Rules Engine:** `workflow-rules` (runs every 5 min, evaluates user-defined if-this-then-that triggers in `src/workflows/` to create tasks/notifications)

---

## 4. Core Business Domain Flows

### A. B2B Lead Gen, Sales CRM & Outreach Flow
1. **Find Leads:** Scrapy/Playwright crawler (`src/crawler/`) or `find-leads` automation job discovers companies/contacts → deduplicated (`src/deduplication/`) and email-verified (`src/email_verification/`).
2. **Manage Pipeline:** Stored across `src/sales/models.py` (19 tables: accounts, leads, deals, products, quotes) + legacy `src/crm/` (tags, lists, custom fields).
3. **Campaign & AI Drafting:** `routers/campaigns.py` enqueues `prepare_campaign` (`src/outreach/assistant.py`), which uses LLMs to draft personalized emails.
4. **Human Approval Gate:** Drafts wait for human approval (`src/core/approvals.py`) before sending.
5. **Dispatch & Reply Tracking:** `send-mail` job dispatches via Gmail (`src/integrations/gmail/`) with `send_ledger` idempotency; `read-replies` polls inbox and updates campaign/deal state.

### B. Fundraising, Investors & Grants Flow
1. **Static Tracking (`src/investors/`, `src/grants/`):** Manages fundraising rounds, investor pipeline stages, data room links (served via `public_router`), grant opportunities, and eligibility scoring (`src/company/profile.py`).
2. **AI Autopilot Layer (`src/funding/`):** Added last (migration `23`). `routers/funding.py` enqueues `do_funding_work` to research investors/grants, score fit, and draft outreach/applications, feeding back into `investors` and `grants` tables.

### C. Finance, Banking, Spending, Tax & ERP Flow
1. **Financial Modeling (`src/finance/`):** Deterministic runway, burn rate, and cap-table math (`FinancialPeriod` in `src/database/models.py`) + `CFOAgent` (`src/ai_engine/agents/`).
2. **Banking (`src/banking/`):** Imports bank statements / RazorpayX feeds (`read-bank` job) and runs transaction matching/reconciliation.
3. **Spending & Compliance (`src/spending/`, `src/compliance/`):** Budgets, purchase requests, vendor bills, and compliance calendar deadlines.
4. **India Tax (`src/tax/`):** GST/TDS working papers generated via `tax-papers` job.
5. **ERPNext Handoff (`src/erp/`):** Optional REST client pushing approved accounting entries to an isolated 10-container ERPNext v16 stack (`docker/docker-compose.erp.yml`).

### D. Marketing vs. Content Studio & OBS Flow
- **Native Marketing (`src/marketing/`):** Lightweight brief → draft → human approval → manual external post + link recording. Lives in `/ui/#/marketing`.
- **Content Studio (`src/content_studio/`):** Completely separate 5-stage pipeline (`1 · Setup` → `2 · Create` → `3 · Review` → `4 · Publish` → `5 · Results`) covering RSS industry news ingestion, storyboards, HyperFrames/GSAP/Playwright/ffmpeg video rendering, TTS (`voxcpm`), Postiz/OAuth social publishing across 14+ platforms, and remote OBS recording via `desktop_agent/obs_agent/` (outbound HTTPS polling `/obs/v1/*` + 8 MB chunked uploads).
