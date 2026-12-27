# Refactoring & Restructuring Roadmap

If you want to keep what is genuinely valuable (infra/cloud, RBAC, automation engine, domain models you actually use) and turn this into a clean, maintainable product, here is the highest-leverage order of operations.

---

## Step 0: Decide Product Scope First (Most Important Decision)

Right now this repo is trying to be **four products at once**:
1. **DeepTech Outreach & Fundraising** (`crawler`, `outreach`, `investors`, `grants`, `funding`)
2. **B2B Sales CRM** (`sales`, `crm`, `meetings`)
3. **Internal Company Finance / Ops / ERP** (`finance`, `banking`, `spending`, `tax`, `compliance`, `erp`, `projects`, `tasks`, `documents`, `reports`, `workflows`)
4. **Media & Social Content Studio** (`content_studio` + `obs_agent` — **49% of the codebase**)

> Before writing code, decide which of these 4 pillars you actually need to build and operate right now, and which ones should be **extracted, archived, or deleted**. Cutting unused domains immediately removes tens of thousands of lines of maintenance drag.

---

## Phase 1: Decouple `src/content_studio/` (Biggest Immediate Win)

Even if you keep Content Studio, **do not keep it welded inside the main FastAPI process**:
1. **Split into a separate container/service** (or move back to its own repo) routed cleanly by Caddy (`/studio/*` → `studio:8001`, `/api/*` → `api:8000`) instead of an outermost ASGI `Gateway` middleware.
2. **Drop Node 22, HyperFrames, GSAP, and ffmpeg** from the main platform's `Dockerfile`—dramatically shrinking build time, image size, and attack surface.
3. **Fix `content_studio/db.py` connection pooling** (`psycopg_pool.ConnectionPool`) if you keep it—opening a fresh TCP Postgres connection per query will collapse under real traffic.
4. **Resolve the `src/marketing/` vs `src/content_studio/` duplication** (pick one).

---

## Phase 2: Standardize Backend Architecture & Service Boundaries

1. **Unify DB Session & Error Handling:**
   - Migrate the 4 legacy routers (`main.py`, `agents.py`, `finance.py`, `settings.py`) off `get_db()` onto `deps.open_session()`.
   - Replace per-handler `async with refusals():` boilerplate with centralized FastAPI `@app.exception_handler(...)` handlers.
2. **Extract Query Logic Out of Routers:**
   - Move raw SQLAlchemy `select()` queries out of the 26 routers into explicit `service.py` / `repository.py` modules so HTTP routes only validate input, check auth, call a service, and serialize output.
3. **Consolidate Overlapping Domains:**
   - Merge `src/agents/` and `src/ai_engine/agents/` into one agent runtime and move LLM execution out of HTTP requests into Celery tasks (with SSE/polling status).
   - Delete deprecated `src/linkedin/` shim; move shared URL/domain helpers (`_company_name_from`, `_is_publisher`, `_host`) out of `src/startups/collector.py` into `src/utils/`.
   - Remove the 10 legacy endpoints from `main.py` into proper routers; remove hardcoded `"Aerora Dynamics Private Limited"` from `src/cli/main.py:309`.
4. **Fix Celery Async Engine Disposal:**
   - Stop calling `engine.dispose()` on every single task in `src/scheduler/tasks.py:_alone()` (use a worker-scoped event loop or `NullPool` cleanly).

---

## Phase 3: Rebuild the Frontend UI/UX Properly

Do **not** try to patch `src/dashboard/frontend/` (8.2k LOC of vanilla `innerHTML` string templates). Replace it cleanly:
1. **Adopt a modern componentized SPA** (e.g., **React + TypeScript + Vite + Tailwind + TanStack Query + React Router**), built in a `frontend/` stage of the `Dockerfile` and served via Caddy or FastAPI static files.
2. **Fix the Information Architecture (33 flat tabs → 5–6 top-level workspaces):**
   - Replace the 33-tab header with a collapsible **left sidebar** grouped by domain (e.g., *Home*, *Growth / Outreach*, *Fundraising*, *Finance*, *Operations*, *Settings*) + a `Ctrl+K` command palette.
   - Eliminate duplicate alias tabs (`Fundraising` / `Investors` / `Investor outreach` / `Data room` → one structured workspace).
3. **Kill Destructive Re-renders & Modal-Only Forms:**
   - Use TanStack Query for caching, background refetch, and optimistic updates (no full-page `Loading…` flashes on edits).
   - Replace 13-field `<dialog>` modals with slide-over drawers or dedicated detail pages, and use real data tables with server-side pagination, sorting, and filtering.

---

## Phase 4: Fix the 6 Quick Infra & CI Bugs

1. Fix `infra/aws/ecr.tf` lifecycle policy (either push `sha-${{ github.sha }}` in `ci.yml` or match untagged/any prefix).
2. Read `APP_DOMAIN` / `PUBLIC_BASE_URL` for production CORS in `src/dashboard/backend/main.py:99`.
3. Split dev/test packages (`pytest`, `ruff`, `mypy`, `black`, `hypothesis`, etc.) out of `requirements.txt` / core `pyproject.toml` deps so they don't ship in prod containers.
4. Enable remote Terraform state (S3 + DynamoDB locking) in `infra/aws/versions.tf`.
5. Fix `README.md` `put-secret-value` snippet (preserve `secret_encryption_key`) and update or delete outdated `scripts/deploy.sh`.
6. Sync `docker-compose.prod.yml` / `Caddyfile` changes via CI or SSM rather than manual `install.sh` pulls.
