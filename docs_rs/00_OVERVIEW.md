# DeepTech Outreach Platform — Complete Project Overview & Reality Check

> **Audit Date:** 2026-12-27  
> **Repository:** `/home/rudresh/Desktop/dev/vyomquant/deeptech-outreach-platform`  
> **Total Scale:** ~125,000+ LOC across 40+ Python packages, **790 HTTP routes**, **147 SQLAlchemy tables** (+ 42 raw-SQL migrations in a second schema), **24 Alembic migrations**

---

## 1. The Short Version (Executive Verdict)

Your intuition is **spot on**. This repository is not a single cleanly separated platform—it is **three layers of history welded into one runtime**:

1. **Original Core ("DeepTech Outreach Platform"):** Scrapy/Playwright crawlers, opportunity/grant/investor discovery, email verification, and basic outreach.
2. **Chronologically Bolted-On "Company OS" (for Aerora Dynamics):** 24 day-by-day Alembic migrations (`20261218_00` → `20270108_23`) adding B2B Sales CRM, Fundraising & Data Room, Grants, Finance/Runway, Banking/RazorpayX, Spending/Budgets, India GST/TDS Tax, Compliance, ERPNext REST sync, Projects, Tasks, Meetings, Documents, Workflow Rules, and 30 AI Agents.
3. **A Foreign 64.8k-LOC Monolith Transplanted Whole (`src/content_studio/`):** Literally half the repository is a separate standalone product (**"Growth OS"**) copied verbatim from another repo—with its own FastAPI app (`222` routes), its own unpooled `psycopg` v3 raw-SQL Postgres schema (`content_studio`), its own 42-file SQL migrator, its own server-rendered Python f-string HTML UI, its own users/sessions/RBAC, and its own daemon threads—glued onto the main app via an outermost ASGI middleware (`Gateway`).

---

## 2. What's Actually Good vs. What's Vibecoded / Broken

| Layer | Verdict | Why |
| :--- | :--- | :--- |
| **Docker, CI/CD & AWS Cloud** | **Genuinely Solid** (with a few fixable bugs) | Multi-stage Docker build, non-root `appuser`, per-service healthchecks, memory-budgeted prod Compose for `t3.medium`, zero-SSH SSM-only deploys, GitHub OIDC, write-only S3 backup bucket + automated `pg_dump` restore verification, Caddy auto-TLS, fail-loud `deploy.sh` with `:previous` rollback. |
| **Core Security & Automation Primitives** | **Good Foundation** | Deny-by-default RBAC middleware (`src/core/middleware.py`), PostgreSQL advisory locks on startup migrations (`src/database/migrate.py`), DB-backed cron scheduler with `FOR UPDATE SKIP LOCKED` + dry-run rehearsals (`src/automation/service.py`), human-in-the-loop approval gates. |
| **Backend Architecture & Service Separation** | **Tangled / Multi-Era** | **Two FastAPI apps in one process**, **3 PostgreSQL drivers** (`asyncpg`, `psycopg2`, unpooled `psycopg` v3), **2 conflicting DB session patterns** (`get_db` auto-commit vs `deps.Session` manual commit), **26 of 30 routers** writing raw SQLAlchemy `select()` queries directly in HTTP handlers, overlapping domain packages (`agents` vs `ai_engine/agents`, `marketing` vs `content_studio`, `funding` vs `investors`/`grants`, `crm` vs `sales`/`outreach`), and 6 modules importing private `_` helpers from `src/startups/collector.py`. |
| **Main Frontend UI/UX (`src/dashboard/frontend/`)** | **Poor / Unmaintainable** | Zero-framework vanilla HTML/JS SPA (8.2k LOC) with **33 flat top-level horizontal tabs** (plus up to 9 subtabs inside views), **full-screen destructive re-renders** on every click (`reload()` fires `HashChangeEvent` → wipes DOM → `Loading…` spinner → loses scroll & state), single-column `<dialog>` modal-only CRUD, and no component system or design tokens. |
| **Content Studio UI & Integration** | **Split-Brain UX** | Clicking **Content studio** in the SPA executes `window.location.replace('/admin/pipeline')`, ejecting the user into a completely different server-rendered HTML app with a different layout, CSS, theme, and auth cookie. |

---

## 3. High-Level System Architecture

```mermaid
flowchart TB
    User["User Browser"] --> Caddy["Caddy Reverse Proxy (TLS, HSTS, 25MB limit)"]
    OBS["Windows Workstation\n(desktop_agent/obs_agent)"] -->|Outbound HTTPS /obs/v1/*| Caddy

    Caddy --> Gateway["ASGI Gateway Middleware\n(src/content_studio/gateway.py)"]

    subgraph SingleProcess["Single Uvicorn Process (api container :8000)"]
        Gateway -->|"/admin, /approvals, /obs/v1, /industry-news, /api/v1..."| StudioApp["Content Studio FastAPI App\n(222 routes, Python f-string HTML UI)"]
        Gateway -->|"/ui/*, /api/*, /health"| RBAC["Deny-by-Default RBAC Middleware\n(src/core/middleware.py)"]
        RBAC --> StaticUI["Vanilla JS SPA (/ui)\n33 tabs, 30 view files"]
        RBAC --> MainAPI["Main Platform FastAPI App\n(568 routes across 30 routers + main.py)"]
        StudioApp --> Fastlane["In-Process Daemon Threads\n(fastlane.py, ThreadPoolExecutor)"]
    end

    subgraph AsyncWorkers["Celery Containers (Same Docker Image)"]
        Beat["Celery Beat (scheduler)\n3 x 1-min ticks"] --> Redis["Redis 7 (Broker)"]
        Redis --> Worker["Celery Worker\n(automation, campaigns, funding, studio_tick, studio_media)"]
    end

    MainAPI -->|"asyncpg (SQLAlchemy 2.0)"| PG_Public[("PostgreSQL 15\npublic schema (147 tables, Alembic)")]
    Worker -->|"asyncpg (asyncio.run per task)"| PG_Public
    StudioApp -->|"psycopg v3 (unpooled raw SQL!)"| PG_Studio[("PostgreSQL 15\ncontent_studio schema (42 SQL files)")]
    Worker -->|"psycopg v3 (advisory lock)"| PG_Studio

    MainAPI -.->|"Optional REST API"| ERPNext["ERPNext v16 Stack\n(Separate 10-container compose)"]
```

---

## 4. Module Size Breakdown (Where the Code Actually Lives)

| Area | Files | Lines (approx.) | Notes |
| :--- | ---: | ---: | :--- |
| `src/content_studio/` | 153 | ~61,100–64,873 | **~49% of the entire repo.** Transplanted "Growth OS" monolith. |
| `src/dashboard/` (backend + frontend) | 74 | ~21,616 | Backend routers (~13.4k LOC) + Vanilla JS frontend (~8.2k LOC). |
| Outreach / Sales / CRM / Crawler / Startups | 59 | ~12,262 | `outreach/`, `sales/`, `crawler/`, `crm/`, `search_engines/`, `startups/`, `deduplication/`, `email_verification/`. |
| Fundraising / Investors / Grants / Funding AI | 32 | ~9,491 | `investors/`, `grants/`, `funding/`. |
| Finance / Banking / Spending / Tax / Compliance / ERP | 27 | ~7,719 | `finance/`, `spending/`, `tax/`, `banking/`, `compliance/`, `erp/`. |
| Core / Database / Config / Utils | 29 | ~6,993 | `core/`, `database/`, `config/`, `utils/`. |
| Agents / AI Engine / Automation / Workflows / Scheduler | 116 | ~5,842 | `ai_engine/` (97 files incl. skill markdown), `agents/`, `automation/`, `workflows/`, `scheduler/`. |
| Operations (Projects, Tasks, Docs, Reports, Marketing, Meetings, Prepared) | 29 | ~6,227 | `reports/`, `tasks/`, `marketing/`, `projects/`, `documents/`, `prepared/`, `meetings/`. |
| `desktop_agent/obs_agent/` | 7 | ~1,461 | Standalone Windows OBS Studio WebSocket daemon. |

---

## 5. Complete Guide Index (`docs_rs/`)

1. **[00_OVERVIEW.md](00_OVERVIEW.md)** *(this file)* — Executive summary, verdict, system diagram, and scale breakdown.
2. **[01_SYSTEM_FLOW.md](01_SYSTEM_FLOW.md)** — Complete end-to-end runtime flows: HTTP request lifecycle, auth/RBAC & cookie bridging, background jobs/Celery/threads, and business domain workflows.
3. **[02_BACKEND_ARCHITECTURE.md](02_BACKEND_ARCHITECTURE.md)** — Deep dive into the FastAPI backend, 147-table database layer, 3 DB drivers, conflicting session patterns, domain overlaps, and coupling smells.
4. **[03_FRONTEND_AND_CONTENT_STUDIO.md](03_FRONTEND_AND_CONTENT_STUDIO.md)** — Deep dive into why the vanilla SPA UI/UX is broken, full anatomy of the 64.8k-LOC `content_studio` monolith, `marketing` duplication, and `obs_agent`.
5. **[04_INFRA_DOCKER_CLOUD.md](04_INFRA_DOCKER_CLOUD.md)** — Docker topology, AWS Terraform & CloudFormation architecture, CI/CD pipeline, what is solid, and 8 concrete infra/config bugs to fix.
6. **[05_REFACTOR_ROADMAP.md](05_REFACTOR_ROADMAP.md)** — Pragmatic step-by-step plan to untangle, decouple services, fix infra bugs, and replace the UI without throwing away the good parts.
