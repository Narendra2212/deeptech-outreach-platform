# Frontend UI/UX, Content Studio & Desktop Agent Audit

---

## 1. Main Dashboard Frontend (`src/dashboard/frontend/`)

### Stack & Structure (38 files, 8,250 LOC)
- **Zero-framework, zero-build static SPA:** Vanilla HTML5 + native ES Modules + single plain CSS file.
- Served statically by FastAPI at `/ui` (`src/dashboard/backend/main.py:153`); root `/` 307-redirects to `/ui/`.
- **Core files:**
  - `index.html` (103 LOC) — login gate, topbar, **33-link nav bar**, `<main id="view">`
  - `css/app.css` (470 LOC) — single global stylesheet, light mode only, 9 CSS variables, fixed `max-width: 1180px`
  - `js/app.js` (267 LOC) — hash router (`#/view/subtab/id`), auth bootstrap, global search, toast
  - `js/api.js` (192 LOC) — `fetch` wrapper, `sessionStorage` Bearer/API-Key auth, money formatting
  - `js/ui.js` (189 LOC) — tagged-template `html` string renderer, `show()` DOM wipe, `ask()` `<dialog>` modal form generator, `table()`, `pill()`, `subtabs()`
  - `js/outreach.js` (192 LOC), `js/ai.js` (167 LOC), `js/gate.js` (166 LOC)
- **30 view files (`js/views/*.js`):** Largest are `fundraising.js` (656 LOC), `sales.js` (624 LOC), `grants.js` (486 LOC), `campaigns.js` (483 LOC), `tasks.js` (366 LOC), `spending.js` (364 LOC), `admin.js` (286 LOC), `marketing.js` (279 LOC), `projects.js` (277 LOC), `tax.js` (243 LOC), `finance.js` (224 LOC), `finance_skills.js` (219 LOC).

### Why the UI & UX Feel So Bad (5 Root Causes)

1. **Extreme Navigation Overload (33 Flat Tabs + Nested Subtabs):**
   - `index.html:52-87` dumps **33 flat top-level horizontal tabs** (26 primary + an `"Also"` separator + 7 more) into a wrapping header bar—consuming 2–4 rows of vertical space on desktop and turning into an unsearchable strip on mobile.
   - Multiple top-level tabs are **aliases to the exact same view** (`Fundraising`, `Investors`, `Investor outreach`, `Data room` all load `fundraising.js`; `B2B leads`, `Sales CRM`, `Client outreach` all load `sales.js`), which then render a **second row** of `.subtabs` (`sales.js` has **9 subtabs**).
2. **Full-Screen Destructive Re-renders on Every Mutation:**
   - There is no state management (only `state = { readiness: null, me: null }` in `app.js:76`).
   - Every create, edit, approve, or status click calls `reload()` (`ui.js:185`), which dispatches a synthetic `HashChangeEvent('hashchange')`. That wipes `<main id="view">` with a `Loading…` spinner (`app.js:128`), re-fetches every endpoint for the page, rebuilds the entire DOM via `innerHTML`, **resets scroll position**, and collapses any open `<details>` or local filters.
3. **Rigid Modal-Only CRUD & Monolithic View Files:**
   - Every form is generated imperatively via `ask(title, fields, save)` (`ui.js:110-169`) inside a single-column `<dialog>`—for example, `roundFields` (`fundraising.js:81-94`) crams 13 inputs (including custom-parsed `purpose: amount` textareas) into one dialog.
   - Views like `sales.js` (624 LOC) and `fundraising.js` (656 LOC) mix table markup, CSV import, AI autopilot polling, and form schemas with zero pagination (`limit: 500` hardcoded in `sales.js:60`), no column sorting, and no client-side filtering.
4. **Split-Brain UX Across Two Completely Different Web Apps:**
   - Clicking **"Content studio"** (`js/views/studio.js`) calls `POST /api/marketing/studio/open` and runs `window.location.replace('/admin/pipeline')`, ejecting the user into `src/content_studio/`'s server-rendered HTML app—different navigation (sticky left sidebar + 5-stage bar), different CSS/fonts (`Inter`), dark mode, and a separate Logout flow to get back to `/ui/#/marketing`.
5. **No Design System or Interaction Polish:**
   - Status badges rely on a hardcoded 90-string lookup table (`TONES` in `ui.js:34-38`).
   - No keyboard shortcuts/command palette, no skeleton loaders, no optimistic updates, and `api.js:49` falls back to browser `window.prompt()` for operator name when using an API key.

---

## 2. Content Studio (`src/content_studio/`) — The Transplanted Monolith

- **Size:** **153 files, ~61,100–64,873 LOC** (~49% of the entire repository).
- **Origin:** `src/content_studio/app.py:1-5` explicitly states it is a standalone product (**"Growth OS"**) ported verbatim from another repository.
- **What's inside:**
  - **Creative & Video Engine:** `creative.py` (4,382 LOC), `video.py` (2,740), `storyboard.py` (2,240), `media.py` (1,846), `content_orchestrator.py` (1,660), `hyperframes.py` (1,181 — Node 22 + HyperFrames + GSAP + Playwright + ffmpeg), `videostudio.py` (1,122), `vizard.py` (1,105), `adobe_express.py` (591), `gpumedia.py` (534), `localclip.py` (522), `voxcpm.py` (TTS), `carousel.py`/`carouselhtml.py`.
  - **Publishing & Autopilot:** `publishing.py` (2,117), `pipeline.py` (2,061), `autopilot.py` (1,488), `reviewui.py` (819), `brand_promotion.py` (882), `blog.py` (636).
  - **Social Connectors (`social/` + `connectors.py`):** `socialui.py` (2,469), `social/__init__.py` (1,395), `postiz.py` (920), `engage.py` (739), `oauth.py` (566), plus adapters for **14+ platforms** (X, Telegram, Reddit, Discord, Instagram, YouTube, Facebook, Threads, LinkedIn, Bluesky, Mastodon, Pinterest, TikTok, Dev.to, Blog). *(Note: `connectors.py:55-62` admits vendor round-trips for Telegram, Reddit, X, Vizard, Adobe Express, and Veo have not been live-verified.)*
  - **Industry News Engine (`industry_news/`):** 19 files for RSS ingestion, deduplication, clustering, relevance scoring, and creative briefs (`routes.py` 1,135 LOC).
  - **OBS Remote Control:** `obsdevice.py` (1,829 LOC).

### Architectural Isolation (Why It Should Be a Separate Service)
| Concern | Main Platform | Content Studio |
| :--- | :--- | :--- |
| **Web App** | `src/dashboard/backend/main.py` (568 routes) | `src/content_studio/app.py` (222 routes) |
| **Database** | Async SQLAlchemy 2.0 (`asyncpg`), `public` schema, Alembic | Raw sync `psycopg` v3 (unpooled!), `content_studio` schema, 42 SQL files |
| **UI** | Vanilla JS hash SPA (`/ui/`) | Python f-string server-rendered HTML (`/admin/*`, requires `'unsafe-inline'` CSP) |
| **Auth** | Bearer token / `X-API-Key` | Separate `users`/`sessions` tables + `content_studio` cookie synced via `Gateway` |
| **Background Jobs** | Celery + `src/automation/` | In-process daemon threads (`fastlane.py`, `ThreadPoolExecutor`) + 2 Celery Beat ticks (`studio_tick`, `studio_media`) |
| **Heavy Runtime Deps** | Python + Playwright (crawler) | Node 22 + HyperFrames + GSAP + ffmpeg + Chromium + GPU media server |

### Duplication with `src/marketing/`
- `src/marketing/` (1,201 LOC) is the main platform's native marketing module (briefs, drafts, human approval, manual link logging).
- `src/content_studio/` shares **zero** tables, models, or approvals with `src/marketing/`. Their only connection is `POST /api/marketing/studio/open` (`routers/marketing.py:397`).

---

## 3. Desktop Agent (`desktop_agent/obs_agent/`)

- **Size:** 7 files, 1,461 LOC (`agent.py` 721 LOC, `obs_client.py` 320 LOC, `config.py` 226 LOC).
- **Purpose:** Standalone Python daemon for a **Windows workstation** running OBS Studio.
- **Security Posture (Good):** Connects to OBS WebSocket on loopback only (`127.0.0.1:4455`), stores credentials in Windows Credential Manager (`keyring`), restricts operations to an allow-list of 10 commands (`connect`, `status`, `start`, `stop`, `pause`, `resume`, `list_scenes`, `switch_scene`, `apply_template`, `disconnect`), and communicates exclusively via **outbound HTTPS** polling against Content Studio's `/obs/v1/*` endpoints (enrol, heartbeat, poll commands, post results, and 8 MB SHA-256 chunked resumable video uploads).
- **Coupling:** Talks **only** to `src/content_studio/obsdevice.py`; zero interaction with the main platform.
