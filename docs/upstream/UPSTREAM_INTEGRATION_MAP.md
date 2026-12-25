# Upstream Integration Map

File-level mapping from upstream source to this application.
Audited 2026-12-17; statuses checked against the code on **2026-12-23**

Legend — **Adopted**: integrated and tested. **Planned**: inspected, mapped, not
yet written. **Rejected**: deliberately not adopted, with reason.

---

## A. IR Kit (`howieyoung/ir-kit` @ `5f1c0b93`, MIT)

| Upstream path | Implements | Reuse | Destination | Status |
|---|---|---|---|---|
| `public/js/metrics.js` → `derive` | Cumulative cash, revenue/cost/P&L roll-up | Adapt (JS → Decimal Python) | `src/finance/metrics.py::derive` | **Adopted** |
| `public/js/metrics.js` → `latestMetrics` | Burn, runway, zero-cash, growth ratios | Adapt | `src/finance/metrics.py::latest_metrics` | **Adopted** |
| `public/js/metrics.js` → `addMonths` | Month arithmetic | Adapt | `src/finance/metrics.py::add_months` | **Adopted** |
| `public/js/metrics.js` → `capTotals` | Share totals, pool separation | Adapt | `src/finance/metrics.py::cap_totals` | **Adopted** |
| `public/js/metrics.js` → `safeImpliedPct` | SAFE implied ownership | Adapt | `src/finance/metrics.py::safe_implied_pct` | **Adopted** |
| `public/js/metrics.js` → `modelRound` | Post-money SAFE round model, pool top-up | Adapt | `src/finance/metrics.py::model_round` | **Adopted** |
| `public/js/metrics.js` → `dilutionWalk` | Sequential dilution | Adapt | `src/finance/metrics.py::dilution_walk` | **Adopted** |
| `public/js/metrics.js` → `waterfall` | 1x non-participating preference | Adapt | `src/finance/metrics.py::waterfall` | **Adopted** |
| `public/js/metrics.js` → `updateCadence` | Investor-update due/streak engine | Not needed | — | Follow-up tasks cover it (`src/crm/followups.py`) |
| `public/js/metrics.js` → `inSegment` | Distribution segment rules | Not needed | — | Saved lists and campaign audiences cover it |
| `public/js/updates.js` | Investor update composition (20 KB) | Skill pack | `src/ai_engine/skills/investor_relations/` | **Adopted** as skills; the *Investor update* agent writes the text |
| `public/js/update-template.js` | Update template | Not needed | — | The agent's own text is used |
| `public/js/financials.js` | Browser rendering of financial tables | **Rejected** | — | UI bound to `localStorage`; no domain logic |
| `public/js/captable.js` | Browser rendering of cap table | **Rejected** | — | UI only; maths already taken from `metrics.js` |
| `public/js/crm.js`, `dashboard.js` | Browser CRM/dashboard views | **Rejected** | — | Would create a second source of truth |
| `public/js/store.js`, `core/store.js` | `localStorage` / JSON persistence | **Rejected** | — | PostgreSQL is authoritative |
| `public/js/seed.js`, `seed-i18n.js` | Demo financial data | **Rejected** | — | Not Aerora data; must never be presented as such |

**Conflict note:** `metrics.js` is the only file in this repository containing
domain mathematics. Everything else is presentation or storage, and the storage
layer directly conflicts with PostgreSQL. This is why adoption was limited to
one file.

---

## B. Outreachr (`lalalune/outreachr` @ `203b66ad`, Apache-2.0)

TypeScript monorepo: `packages/{core,agents,connectors,mcp}`,
`apps/{cloud,cloud-web,desktop}`. 398 files.

| Upstream area | Implements | Reuse | Destination | Status |
|---|---|---|---|---|
| `packages/core` | Domain models, pipeline state, scoring | Ported to Python | `src/database/models.py`, `src/investors/pipeline.py`, `src/investors/scoring.py` | **Adopted** (`60822bd`) |
| `packages/agents` | Outreach agent behaviour, approval gates | Send controls ported; agents written here | `src/outreach/sending.py`, `src/agents/` | **Adopted** in part |
| `packages/connectors` | Mailbox / provider integrations | Reference only | `src/integrations/gmail.py` | Written here |
| `packages/mcp` | MCP tool surface | Reference only | — | Not required |
| `apps/cloud`, `apps/cloud-web` | Hosted SaaS, billing, Hono web app | **Rejected** | — | A separate application with its own billing and auth; the brief forbids a second outreach app |
| `apps/desktop` | Electron client | **Rejected** | — | Out of scope |
| `vendor/` | Bundled third-party code | **Rejected pending audit** | — | Needs its own per-file licence review |
| Bundled sample investor database | Seed investor records | **Rejected** | — | Redistribution rights and provenance unverified |

**Dependency and architecture conflict:** this is Node/TypeScript against our
Python/FastAPI/SQLAlchemy stack, and it ships its own persistence. Only domain
logic can cross over; nothing can be used as a drop-in. What was needed has been
ported.

---

## C. Fundraising OS (`Kalibrio/fundraising-os` @ `5a17f8f0`, MIT)

All 15 skills confirmed present under `skills/`, matching the brief exactly:

`raise-decision`, `raise-context`, `fundraising-plan`, `investor-list`,
`warm-intro-map`, `deck`, `financial-projection`, `pitch-rehearsal`,
`investor-brief`, `outreach`, `pipeline`, `data-room`, `investor-comms`,
`pace`, `closing`.

| Upstream path | Reuse | Destination | Status |
|---|---|---|---|
| `skills/*/SKILL.md` + `references/` | Skill integration (copy verbatim) | `src/ai_engine/skills/fundraising/` | **Adopted** (`595ae98e`) |
| Skill metadata (`name`, `description`) | Parsed into `Skill` objects | `src/ai_engine/skills/registry.py` | **Adopted** |
| Skill discovery for agents | Registry + catalogue API | `/api/skills` | **Adopted** |
| Skill input/output contracts | Map to platform records | `src/agents/`, table `agent_runs` | **Done**: agents read records and save runs |
| File-based pipeline state | **Rejected** | — | PostgreSQL holds authoritative pipeline state; Markdown must not be a second pipeline |

Skill *instructions* are adopted verbatim. *Outputs* are saved as agent runs with
their sources and review, never as files.

---

## D. VC Fundraising Skill (`Overdrive-Consulting/vc-fundraising-skill` @ `04c37723`, MIT)

Eight skills under `.claude/skills/`: the six named in the brief
(`clarify-thesis`, `find-vcs`, `map-investors`, `enrich-vc-contacts`,
`score-vc-fit`, `draft-investor-outreach`) plus `export-csv` and `reset`.

| Upstream path | Reuse | Destination | Status |
|---|---|---|---|
| `.claude/skills/*` | Skill integration | `src/ai_engine/skills/investor_research/` | **Adopted** (`f3607b5`) |
| `schemas/*` | Adapt schema concepts | `src/investors/research/`, `src/investors/enrichment/` | **Adopted** (`f3607b5`) |
| Apify / Exa search dependencies | **Replace by default** | `src/search_engines/` (existing Google, Bing, DuckDuckGo, SerpAPI) | **Done** |

**Dependency substitution:** Apify and Exa must not be required. They become
optional provider adapters, configured explicitly. The existing
`SearchEngineManager` and `InvestorFinder` are the default path.

---

## E. Crewm8 CFO Skills (`gokulsvision/crewm8-cfo-skills` @ `c814ff97`, MIT)

36 `SKILL.md` files across seven categories, plus `SKILL_GRAPH.md` which encodes
the dependency graph and must be preserved:

| Category | Skills |
|---|---|
| `cash-treasury` | 5 |
| `cfo-orchestrator` | 1 |
| `financial-operations` | 6 |
| `financial-planning-analysis` | 6 |
| `fundraising-capital` | 6 |
| `reporting-compliance` | 6 |
| `strategic-advisory` | 6 |

| Upstream path | Reuse | Destination | Status |
|---|---|---|---|
| `skills/**/SKILL.md` | Skill integration (verbatim, category structure kept) | `src/ai_engine/skills/cfo/` | **Adopted** (`595ae98e`) |
| `SKILL_GRAPH.md`, `GLOSSARY.md` | Retained alongside the pack | `src/ai_engine/skills/cfo/` | **Adopted** |
| `related_skills` frontmatter | Resolved into a traversable graph | `SkillRegistry.dependency_graph()` | **Adopted** — 51 nodes, 211 edges |
| `inputs_required`, `deliverables` | Parsed and exposed per skill | `/api/skills/{name}` | **Adopted** |
| `payroll-processing`, `tax-compliance-management` | **Gated** | Registry restriction list | **Adopted** — imported as reference, excluded from agent selection |
| Any arithmetic described in skill prose | **Must route to `src/finance/`** | — | **Enforced**: agent text with a figure that is not in the records is refused |

**Control requirement:** these skills are knowledge, not calculators. Every
financial figure a CFO skill reports must come from `src/finance/`. Payroll and
tax-compliance workflows stay inactive until the required legal and accounting
configuration and professional review process exist.

---

## F. Docling (`docling-project/docling` @ `75bbd034`, MIT)

| Reuse method | Destination | Status |
|---|---|---|
| Optional dependency (**not** vendored) | `src/documents/docling_adapter.py` | Adapter **done** (`0eb2962`), library not installed |

Covers PDF, DOCX, XLSX, CSV, PPTX, HTML, TXT and OCR for scanned documents.
The adapter must preserve page references and extraction metadata so document
evidence remains traceable to its source page.

Docling brings a large machine-learning dependency tree, so it stays optional.

---

## G. Crawl4AI (`unclecode/crawl4ai` @ `67b33bd8`, Apache-2.0)

| Reuse method | Destination | Status |
|---|---|---|
| Dependency (**not** vendored) | `src/crawler/adapters/crawl4ai_adapter.py` | Adapter **done** (`0eb2962`), not run against a live page |

A plain page read comes first; the Scrapy crawler was removed. Crawl4AI is for JavaScript-heavy
and dynamic public funding pages only. The two must not crawl the same URL.
Requires URL-level deduplication, rate limits, retry control, robots/terms
compliance and source attribution.

Set `CRAWL4AI_NO_CLOUD_NOTICE=1` to suppress the upstream promotional banner.
Self-hosted execution by default; any hosted service must be explicitly
configured.

It also needs browser binaries on the worker.

---

## Integration method summary

| Method | Applied to |
|---|---|
| A. Direct pinned dependency | Docling, Crawl4AI |
| B. Selective source adoption | IR Kit `metrics.js` (**done**), Outreachr domain logic (**done**) |
| C. Skill integration | Fundraising OS (**done**), Crewm8 CFO (**done**), VC Fundraising Skill (**done**), IR Kit skills (**done**) |
| D. Separate service | None. No upstream licence and deployment shape justified it. |
| E. Independent implementation | Skill registry, agents, campaigns, directory, meetings, automation centre (**done**) — no suitable upstream exists for our Python agent architecture |
