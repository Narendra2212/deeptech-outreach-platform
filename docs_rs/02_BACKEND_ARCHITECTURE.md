# Backend Architecture, Data Layer & Domain Coupling Audit

## 1. Entrypoint & HTTP Layer (`src/dashboard/backend/`)

- **Main File:** `src/dashboard/backend/main.py` (425 lines).
- **Scale:**
  - **30 router modules** (`32` `include_router` calls; `fundraising.py` and `sales.py` each register an extra `public_router`).
  - **10 legacy endpoints** defined directly on `app` in `main.py` (`/api/opportunities*`, `/api/investors`, `/api/crm/*`, `/api/export/{data_type}`, `/health`).
  - **568 routes** in the main platform + **222 routes** in `src/content_studio/` = **790 total HTTP routes** in a single Uvicorn process.
  - Largest routers: `sales.py` (75 routes), `fundraising.py` (60), `spending.py` (37), `grants.py` (36), `campaigns.py` (34), `tax.py` (30), `accounts.py` (29), `tasks.py` (29), `projects.py` (28).

### Concrete Backend Smells

1. **Two Conflicting DB Session Lifecycles:**
   - **Legacy (`src/database/connection.py:get_db`):** Used by `main.py`, `routers/agents.py`, `routers/finance.py`, `routers/settings.py`. **Auto-commits** when the generator exits.
   - **Newer (`src/dashboard/backend/deps.py:open_session` / `Session`):** Used by the other 26 routers. **Does not auto-commit**—handlers must manually call `await session.commit()`.
2. **No Global Exception Handler:**
   - Newer routers wrap every handler body in `async with refusals():` (`src/dashboard/backend/routers/common.py:87-105`), which catches a hardcoded 31-exception tuple (`REFUSALS`) plus `LookupError` → 404, `StaleDataError` → 409, `IntegrityError` → 409.
   - Legacy routes don't use this pattern, resulting in inconsistent error responses.
3. **No Repository / Clean Service Boundary (Direct ORM in Routes):**
   - **26 of 30 routers** import SQLAlchemy (`select()`, model classes) directly and embed filtering, pagination, and query logic inside route handlers (e.g., `main.py:160-296`, `routers/agent_registry.py`, `routers/fundraising.py`, `routers/sales.py`).
4. **Inline LLM Execution in HTTP Requests:**
   - `src/agents/runner.py:run_agent()` (`routers/agent_registry.py`) and `CFOAgent` (`routers/agents.py`) execute LLM calls directly inside HTTP request handlers (bounded by `asyncio.timeout(agent.seconds)`), tying up Uvicorn workers instead of dispatching to Celery.
5. **Hardcoded Production CORS Origin:**
   - `src/dashboard/backend/main.py:99` hardcodes `allow_origins = ["https://deeptech-outreach.com"]` in production instead of reading `APP_DOMAIN` or `PUBLIC_BASE_URL`.

---

## 2. Database Layer & Driver Fragmentation

### Scattered Schema (147 ORM Tables + 42 Raw SQL Migrations)
- **`src/database/models.py`** (66 KB): **33 tables** (legacy/core entities: `opportunities`, `contacts`, `investors`, `startups`, `applications`, `agent_runs`, `fundraising_rounds`, `send_ledger`, `app_secrets`, etc.).
- **21 domain `models.py` files** (**114 tables**):
  - `sales/models.py` (19), `core/models.py` (17), `spending/models.py` (9), `grants/models.py` (8), `tasks/models.py` (8), `tax/models.py` (8), `crm/models.py` (5), `investors/models.py` (5), `outreach/models.py` (5), `projects/models.py` (5), `banking/models.py` (4), `marketing/models.py` (4), `compliance/models.py` (3), `documents/models.py` (3), `automation/models.py` (2), `funding/models.py` (2), `reports/models.py` (2), `workflows/models.py` (2), `company/models.py` (1), `erp/models.py` (1), `prepared/models.py` (1).
- `src/database/__init__.py` side-effect imports all 21 modules so `Base.metadata` discovers them for Alembic.

### Three Different PostgreSQL Drivers in One App
| Consumer | Driver | Schema / Migrations | Pooling / Risk |
| :--- | :--- | :--- | :--- |
| Main Platform API & Celery | `asyncpg` (SQLAlchemy 2.0 async) | `public` (Alembic) | Pooled via SQLAlchemy, **but** Celery `_alone()` in `src/scheduler/tasks.py:17` calls `asyncio.run()` + `await engine.dispose()` on *every single task*. |
| Alembic Migrations (`src/database/migrate.py`, `alembic/env.py`) | `psycopg2` (sync) | `public` (24 dated files in `alembic/versions/`) | Runs on startup with `pg_advisory_xact_lock` (good). |
| Content Studio (`src/content_studio/db.py`) | `psycopg` v3 (sync, raw SQL) | `content_studio` (42 SQL files via custom `migrate.py`) | **No connection pool!** Every `q()` call opens and closes a brand-new `psycopg.connect(DSN)`. |

*(Tests also pull in a 4th driver: `aiosqlite`.)*

---

## 3. Domain Overlap & Bolt-On Smells Matrix

The 24 chronological Alembic migrations (`20261218_00` → `20270108_23`) reveal that features were added one vertical slice per day without refactoring earlier slices:

| Overlapping Packages | What Happened | Concrete Problem |
| :--- | :--- | :--- |
| **`src/marketing/`** (1.2k LOC) vs **`src/content_studio/`** (61k+ LOC) | Native async-SQLAlchemy marketing module vs transplanted "Growth OS" monolith. | Zero shared tables, models, approvals, or UI. Connected only by one cookie-minting endpoint (`POST /api/marketing/studio/open`). |
| **`src/agents/`** (1.7k LOC) vs **`src/ai_engine/agents/`** (980 LOC) | Two generations of AI agent runners. | Both mount under `/api/agents` (`routers/agents.py` + `routers/agent_registry.py`), use different DB session patterns, and write to the same `agent_runs` table. |
| **`src/funding/`** (2.6k) vs **`src/investors/`** (3.5k) vs **`src/grants/`** (3.3k) | `funding/` was bolted on last (migration 23) as an AI autopilot across both `investors` and `grants`. | `routers/funding.py` (`prefix="/api"`) injects routes under `/api/fundraising/work/...` and `/api/grants/...`, piggybacking on other domains' RBAC regexes. |
| **`src/crm/`** vs **`src/sales/`** vs **`src/outreach/`** vs **`src/startups/`** | Legacy opportunity tracker (`crm/manager.py`) evolved alongside a full B2B CRM (`sales/`, 19 tables) and shared campaign engine (`outreach/`). | **Severe private coupling:** 6 unrelated modules (`ai_engine/agents/thinker.py`, `funding/grants.py`, `funding/investors.py`, `investors/desk.py`, `outreach/assistant.py`, `sales/pipeline.py`) directly import private `_company_name_from`, `_is_publisher`, `_host` from `src/startups/collector.py`. |
| **`src/finance/`** vs **`src/banking/`** vs **`src/spending/`** vs **`src/tax/`** vs **`src/erp/`** | Distinct financial sub-domains built across different eras. | `finance` uses legacy `get_db` + `src/database/models.py`; the other four use `deps.Session`, their own `models.py`, and `common.refusals`. |
| **`src/linkedin/`** (93 LOC) vs **`src/integrations/linkedin/`** (369 LOC) | Scraping was removed for ToS compliance. | `src/linkedin/discovery.py` is a deprecated top-level shim still lingering in `src/`. |
| **`src/automation/`** vs **`src/scheduler/`** vs **`src/workflows/`** | **One of the few well-separated trios.** | `scheduler/` = thin Celery adapter; `automation/` = DB-backed cron + locking + job registry; `workflows/` = user-defined if-this-then-that rules executed as a job. |

---

## 4. CLI Entrypoint (`src/cli/main.py`)

- Installed via `pyproject.toml` as `deeptech = "src.cli.main:app"` (Typer, 509 LOC).
- Commands: `crawl`, `discover-grants`, `verify-emails`, `rank`, `generate-outreach`, `export`, `import-financials`, `dashboard`, `scheduler`.
- **Smell:** `generate-outreach` (`src/cli/main.py:309`) hardcodes `startup = {"name": "Aerora Dynamics Private Limited", "sectors": ["drone", "ai", "robotics"], "location": "india"}` instead of reading `company_facts` from PostgreSQL.

---

## 5. Backend Patterns Worth Keeping

- **Deny-by-default RBAC (`src/core/middleware.py` + `src/core/permissions.py`)** with explicit `read` / `write` / `approve` levels and security headers (`X-Frame-Options: DENY`, CSP, `no-store`).
- **Startup migration locking (`src/database/migrate.py`)** using PostgreSQL `pg_advisory_xact_lock`.
- **DB-backed automation runner (`src/automation/service.py`)** with `FOR UPDATE SKIP LOCKED`, stale-run recovery, and dry-run rehearsals.
- **Human-in-the-loop approval gates (`src/core/approvals.py`)** and `send_ledger` idempotency before external sends.
