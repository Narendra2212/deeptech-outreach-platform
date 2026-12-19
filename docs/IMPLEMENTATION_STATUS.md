# Implementation Status

Aerora Dynamics Private Limited — DeepTech Outreach Platform
Branch: `feat/upstream-integration` · Updated: **2026-12-17**

This file records what is actually built and verified. Cloning and inspecting an
upstream repository is not integration and is never reported as such here.

## Summary

| Execution step | Status |
|---|---|
| 1. Clone, inspect and licence-audit 7 upstream repositories | **Complete** |
| 2. Integrate Outreachr fundraising workflow logic | Not started |
| 3. Integrate IR Kit financial implementations | **Partially complete** — calculation engine done |
| 4. Import Fundraising OS and VC Fundraising skill packs | **Partially complete** — Fundraising OS imported; VC pack not started |
| 5. Import Crewm8 CFO skills, integrate CFO services | **Partially complete** — all 36 skills imported and registered; CFO services not wired |
| 6. Integrate Docling | **Blocked** — disk capacity |
| 7. Integrate Crawl4AI adapter | **Blocked** — disk capacity |
| 8. Connect adopted features to CRM, PostgreSQL, API | **Largely complete for finance** — records, API and skill join done; CRM/investor side not started |
| 9. End-to-end workflow tests | Not started |
| 10. Production-readiness review | Not started |

## Delivered

### Upstream workspace and audit (step 1)

All seven repositories cloned into git-ignored `.upstream/`, pinned by SHA, with
licences verified by reading `LICENSE` rather than trusting documentation. See
`docs/upstream/UPSTREAM_COMPONENTS.md`.

Verified against the brief's claims, all of which held:

- Fundraising OS ships exactly 15 skills, names matching the brief
- Crewm8 ships exactly 36 `SKILL.md` files across 7 categories
- IR Kit contains every named `public/js/*` file
- VC Fundraising Skill contains the 6 named skills (plus 2 more)
- Crawl4AI is Apache-2.0, confirmed from its licence text

Licence texts retained in `licenses/third_party/` for all seven.

### Financial calculation engine (step 3, partial)

`src/finance/metrics.py` — IR Kit's `public/js/metrics.js` ported to Python with
`Decimal` arithmetic. Commit `e33c92e`.

Validated against the brief's IR Kit checklist:

| Required capability | Status |
|---|---|
| Burn rate | Done — trailing 3-month mean P&L, signed |
| Runway | Done — with explicit cash-flow-positive handling |
| Zero-cash projection | Done |
| SAFE calculations | Done — post-money percentage method, effective-cap selection |
| Cap-table calculations | Done — totals with pool separation |
| Dilution | Done — round model and sequential walk |
| Scenario projections | Done — `model_round`, `dilution_walk`, `waterfall` |
| Financial KPI computation | Done — ARR, MoM, YoY, SaaS share, revenue per invoice |
| Monthly financial close | Partial — records and approval exist; close workflow not built |
| Monthly investor updates | Not started |
| Board reporting | Not started |
| Data-room checklists | Not started |

### Financial records and controls (step 8, partial)

`src/database/models.py` and `src/finance/service.py`, migration
`20261219_01`. Commit `15ce1d88`.

Five tables: `financial_periods`, `financial_evidence`,
`financial_audit_entries`, `cap_table_stakeholders`, `safe_instruments`.

Every financial control named in the brief is now enforced in code:

| Control | How |
|---|---|
| Decimal money | All monetary columns are `NUMERIC(20,2)`. Generated DDL has 13 NUMERIC and **zero** DOUBLE PRECISION; a test asserts this |
| Actuals vs forecasts | Every query selects exactly one `FinancialBasis`. There is deliberately no "all periods" read |
| External figures reviewed | `metrics_for_external_use()` restricts to approved actuals and **raises** rather than falling back to drafts or forecasts |
| Source evidence | `financial_evidence` holds document URI, SHA-256, page number and extraction metadata per figure |
| Immutable audit history | `financial_audit_entries` is append-only: no `updated_at`, no update path. Decimals stored as strings so precision survives JSON |
| Review for adjustments | Approval and rejection are audited; rejection requires a reason; double approval is refused |

Two correctness guards worth noting: converted SAFEs and inactive stakeholders
are excluded from the cap table, since counting a converted SAFE again would
double-count dilution.

`opening_cash` is a required explicit argument rather than an inferred value.
Guessing it silently shifts every subsequent cash balance and the runway derived
from it.

**Tests:** 42 added. The service tests run against real in-memory SQLite via
`aiosqlite` rather than mocks, so queries, filters and ordering are genuinely
exercised. Coverage: `models.py` 100%, `service.py` 90%, `metrics.py` 93%.

**Test results:** 41 tests, all passing, expected values hand-computed from the
upstream algorithm.

```
python -m pytest tests/unit/test_finance_metrics.py -q -o addopts=""
41 passed
```

### Agent skill packs and registry (steps 4 and 5, partial)

All 51 upstream skills imported verbatim. Commit `595ae98e`.

| Pack | Skills | Upstream | Destination |
|---|---|---|---|
| Fundraising OS | 15 | `5a17f8f0`, MIT | `src/ai_engine/skills/fundraising/` |
| Crewm8 CFO | 36 | `c814ff97`, MIT | `src/ai_engine/skills/cfo/` |

Files are byte-identical to upstream so they can be diffed against future
releases; adaptation happens in the registry, not by editing skill text.
Supporting references, `SKILL_GRAPH.md` and `GLOSSARY.md` came across too, and
the Crewm8 category structure is preserved.

Validated against the brief's checklist:

| Required | Status |
|---|---|
| All 15 Fundraising OS skills imported | Done — names asserted in tests |
| Skill loader works | Done — `SkillRegistry`, 51 skills, 2 packs |
| Crewm8 skill files imported | Done — 36 files |
| Skill dependency graph preserved | Done — 51 nodes, 211 edges, every edge resolvable |
| Controlled CFO skill registry | Done — gating enforced in code |
| Fundraising skills produce structured outputs | **Not done** — needs DB models |
| Context consistency maintained | **Not done** — needs DB models |
| CFO workflows use correct company data | **Not done** — needs DB models |

Safety controls now enforced in code, not just documented:

- `payroll-processing` and `tax-compliance-management` are excluded from
  `active_skills()` and from `search()`, so an agent cannot select them by
  accident. Their instruction text carries a leading reference-only notice.
  They remain readable as knowledge, per the brief.
- Attribution files in each pack state that authoritative financial figures
  must come from `src/finance/`, that PostgreSQL holds pipeline state rather
  than Markdown artifacts, and that outreach requires human approval.

New API surface, read-only, serving the catalogue without executing anything:

| Endpoint | Purpose |
|---|---|
| `GET /api/skills` | List skills; `pack`, `q`, `include_restricted` filters. Excludes restricted by default |
| `GET /api/skills/{name}` | One skill including the instruction text given to an agent |
| `GET /api/skills/graph` | Dependency graph as nodes and edges |

Wired in via an `APIRouter`, so existing routes in `main.py` are untouched.
The app now registers 16 routes.

## Blockers

### 1. Disk capacity — blocks steps 6 and 7

`C:` reached 0 bytes free during this work. Clearing the regenerable `uv`
package cache recovered roughly 3 GB, which was enough to finish the clones but
not enough to install Docling or Crawl4AI. Both pull large dependency trees
(Torch, Playwright browser binaries).

This caused real failures, not just slowness: git aborted with
`write error. Out of diskspace`, leaving Crawl4AI's working tree empty, and
several shell commands returned no output at all. Crawl4AI had to be re-cloned
without `--filter=blob:none`.

Largest consumers found: `AppData\Local\uv` (8.3 GB before clearing),
`AppData\Local\wsl` (6.7 GB), `AppData\Local\Programs` (6.2 GB),
`Downloads` (12 GB).

### 2. Vendored reference tree — needs a decision

`deeptech-outreach-platform-main/` contains eight extracted projects (~1.2 GB),
including GPL-3.0 (`erpnext`), AGPL-3.0 plus commercial (`metabase`) and
Sustainable Use Licence (`n8n`) source. An uncommitted change had removed the
`.gitignore` rule excluding it; that rule was restored in `e33c92e`.

Nothing in the application references this tree. It should be deleted or moved
outside the repository. See `docs/upstream/LICENCE_COMPLIANCE.md`.

### 3. Pre-existing schema is not under Alembic — must fix before deployment

Revision `20261219_01` is the **first migration this repository has ever had**.
The ten pre-existing tables are still created by `Base.metadata.create_all()` in
the FastAPI lifespan handler, not by a migration.

Consequences:

- `create_all` must still run before the migration on a fresh database, because
  `safe_instruments.investor_id` has a foreign key to `investors`.
- There is no migration path for any future change to the pre-existing tables,
  and no way to roll one back.
- Creating schema at application startup is not safe for production: it races
  across multiple workers and silently diverges from the models when a column
  changes.

I scoped revision `20261219_01` to the five new financial tables rather than
authoring a baseline for schema I did not design and could not test here. A
baseline migration covering the pre-existing tables should be generated with
`alembic revision --autogenerate` against a real PostgreSQL instance, verified,
and then `create_all` removed from the lifespan handler.

### 4. Migration could not be executed, only compiled

No PostgreSQL service is running and Docker is not installed, so
`alembic upgrade head` could not be run against a real database. The migration
was validated by generating its SQL offline (`alembic upgrade head --sql`),
which confirms the operations compile to valid PostgreSQL DDL: 5 tables, 4 enum
types, 23 indexes, 13 NUMERIC columns, zero DOUBLE PRECISION.

That is a real check, but it is not the same as applying the migration. It
should be run against a live database before deployment.

### 5. `datetime.utcnow()` is deprecated across the schema

`TimestampMixin` in `src/database/models.py` uses `datetime.utcnow()`, which is
deprecated in Python 3.12 and scheduled for removal; it produces 74 warnings per
test run. New code in `src/finance/service.py` uses
`datetime.now(UTC).replace(tzinfo=None)` instead. Fixing `TimestampMixin` would
change the default for every table, so I left it rather than altering shared
behaviour unasked. It will break on a future Python.

### 6. Application was unimportable — RESOLVED in `b27e46dd`

This was more serious than a test problem: the application could not start.

`src/config/settings.py:90` applied a Pydantic V1 `@validator` to an instance
method, which Pydantic V2 rejects outright. Every module importing config raised
`PydanticUserError`, all five test modules failed at collection, and
`src.dashboard.backend.main` could not be imported at all. Migrated to
`@field_validator(mode="before")` with `@classmethod`.

`src/ai_engine/ranker.py` imported `sentence_transformers` at module top level,
so the whole API needed a ~2.5 GB PyTorch stack merely to start — even though
`self.model` is assigned and never read, and all scoring is deterministic
rule-based arithmetic. The import is now optional.

With the module importable for the first time, its test exposed a real latent
crash: `dict.get(key, "")` returns `None` when a key is present with a null
value, which is routine for grants with no stated stage or country, so
`.lower()` raised `AttributeError`. Fixed for `investment_stage`, `country`
and `sectors`.

`tests/unit/test_email_verification.py` called the async `verify()` coroutine
synchronously, so all four tests asserted against un-awaited coroutine objects.
Made async; `asyncio_mode` was already `"auto"`.

Verification: `from src.dashboard.backend.main import app` now succeeds with 13
routes registered.

Remaining gap: `sentence-transformers` and `transformers` are still not
installed, because PyTorch does not fit in available disk. Ranking therefore
runs rule-based only, which is its actual behaviour regardless, since the
embedding model was never used in scoring. `pytest-cov` is now installed, so
plain `pytest` works without the `-o addopts=""` workaround.

## Regression results

| Suite | Before | After |
|---|---|---|
| `tests/unit/` | 0 runnable (5 collection errors) | **216 passed** |
| `test_finance_metrics.py` | — | 41 passed |
| `test_finance_models.py` | — | 19 passed |
| `test_finance_service.py` | — | 23 passed |
| `test_finance_api.py` | — | 21 passed |
| `test_skill_registry.py` | — | 27 passed |
| `test_skills_api.py` | — | 11 passed |
| `test_skill_context.py` | — | 14 passed |
| `test_cfo_agent.py` | — | 21 passed |
| `test_agents_api.py` | — | 21 passed |
| Pre-existing unit tests revived | 0 | 18 passed |
| `src.dashboard.backend.main` import | fails | succeeds, 31 routes |
| `tests/integration/` | collection error | collects; requires live PostgreSQL and network |

```
python -m pytest tests/unit
216 passed

src/database/models.py               100% coverage
src/config/constants.py              100% coverage
src/ai_engine/agents/cfo.py          100% coverage
src/dashboard/.../routers/skills.py  100% coverage
src/ai_engine/skills/context.py       98% coverage
src/ai_engine/skills/registry.py      95% coverage
src/finance/metrics.py                93% coverage
src/ai_engine/agents/base.py          94% coverage
src/finance/service.py                90% coverage
src/dashboard/.../routers/agents.py   72% coverage
src/dashboard/.../routers/finance.py  71% coverage
src/ai_engine/agents/providers.py     64% coverage  (live API path untested)
TOTAL                                 41% (was 20%)
```

Integration tests hang rather than fail cleanly when PostgreSQL and outbound
network are unavailable. They were not fixed here, and they are unchanged by
this branch. Running them needs the Docker compose stack up.

Application code modified on this branch is limited to the two files needed to
make the application import (`src/config/settings.py`, `src/ai_engine/ranker.py`)
and one broken test module. Everything else is additive: `src/finance/`,
`tests/unit/test_finance_metrics.py`, `licenses/`, `docs/`, one `.gitignore`
entry.

## Environment notes

20 of 49 declared dependencies were missing from the environment. Installed all
except `sentence-transformers` and `transformers` (PyTorch does not fit in
available disk). A pre-existing, unrelated `protobuf` version conflict with a
globally installed `tensorflow-intel` is reported by pip; `tensorflow` is not a
dependency of this project.

### Finance API and the skill-to-finance join (step 8)

Commit `0972405b`. The two halves are now joined: skills receive figures the
deterministic engine computed, and those figures are reachable over HTTP.

Eight finance endpoints, bringing the app to 25 routes:

| Endpoint | Purpose |
|---|---|
| `GET /api/finance/periods` | List periods for one basis |
| `POST /api/finance/periods` | Record a period (always as DRAFT) |
| `POST /api/finance/periods/{id}/approve` | Approve for external use |
| `POST /api/finance/periods/{id}/reject` | Reject, reason required |
| `GET /api/finance/metrics` | Burn, runway, zero-cash, growth ratios |
| `GET /api/finance/metrics/external` | Approved actuals only |
| `GET /api/finance/cap-table` | Active holders, outstanding SAFEs |
| `POST /api/finance/round-model` | Model a priced round |
| `GET /api/finance/audit/{type}/{id}` | Immutable audit history |

**Money is serialised as strings, not JSON numbers.** JSON has no decimal type
and most parsers read numbers as IEEE-754 doubles, so emitting cents as a number
would hand clients a value that cannot represent them. Scale is preserved rather
than re-quantised: forcing one would invent precision or discard it, and
price-per-share can legitimately run below a cent.

`src/ai_engine/skills/context.py` assembles what an agent receives for a skill.
The controls are behavioural rather than advisory:

| Control | How |
|---|---|
| Model never computes figures | Fact blocks are prefixed with an instruction forbidding recalculation, re-derivation, rounding or extrapolation, and telling the agent to stop and ask if a figure is absent |
| Unknown is not nil | Figures the engine did not produce are omitted, never rendered as zero |
| Provisional data labelled | Unapproved records and forecast bases attach warnings naming investor updates, board reports and data rooms as off-limits |
| External use cannot be bypassed | `for_external_use` restricts to approved actuals and **overrides** a conflicting `basis` argument |
| Restricted skills stay inert | A context built for one is never `executable` |
| No silent gaps | Cash-flow-positive reports runway as "not applicable" rather than omitting it |

**Tests:** 35 added. Unit suite 174 passing. Coverage: `context.py` 98%,
`skills.py` router 100%, `service.py` 90%, `metrics.py` 93%,
`finance.py` router 71% (uncovered lines are dependency wiring and
serialiser branches needing specific data shapes).

### CFO agent (steps 5 and 9)

Commit `53313c28`. `src/ai_engine/agents/`, plus the `agent_runs` table and
migration `20261219_02`.

**Architecture:** text generation is injected as a `LanguageModel` protocol, and
every constraint that matters is enforced in Python around it rather than asked
for in a prompt. A model cannot be relied on to honour an instruction, so the
guardrails do not depend on it doing so. The model is responsible for prose; the
platform is responsible for facts.

| Guardrail | How |
|---|---|
| Pack scoping | `CFOAgent` draws only from the `cfo` pack; a fundraising skill is refused |
| Restricted skills | Refused by name, and the registry never offers them (34 of 36 available) |
| No data, no answer | `requires_financial_data` refuses a run with no verified figures |
| Refusal precedes generation | The model is never called on refusal; a test asserts call count is zero |
| Deterministic selection | Substring routing over name, description and tags, then words longest-first. Returns `None` rather than guessing |
| Draft by construction | Every run is persisted as `DRAFT` |
| Provisional stays provisional | `is_publishable` requires **both** a reviewed run and approved actual figures, so an approved write-up of draft numbers is still unpublishable |

`agent_runs` records agent, skill, pack, actor, request, output, the exact
figures supplied, their month and basis, approval state, and warnings. This is
the structured platform record that replaces the upstream skills' file outputs.

The CFO system prompt overrides anything the skill text implies: figures are
authoritative, never recompute or extrapolate, name a missing figure and stop,
distinguish actuals from projections, refuse payroll and tax, and treat all
output as a draft pending review.

**Tests:** 21 added, using a stub model that records the prompt it was handed —
the behaviour worth testing is what the platform does around the model, not what
a model says.

### Model providers and the agent runs API (steps 5 and 9)

Commit `f93df543`. `src/ai_engine/agents/providers.py` and
`src/dashboard/backend/routers/agents.py`. The app now registers 31 routes.

| Endpoint | Purpose |
|---|---|
| `GET /api/agents/runs` | List and filter runs |
| `GET /api/agents/runs/{id}` | One run |
| `POST /api/agents/runs/{id}/approve` | Review the write-up |
| `POST /api/agents/runs/{id}/reject` | Reject, reason required |
| `GET /api/agents/cfo/skills` | 34 of 36; restricted withheld |
| `POST /api/agents/cfo/run` | Execute a skill and record it |

Execution is a separate endpoint from reading and reviewing, because it costs
money and calls an external provider.

**Providers.** `OpenAIModel` defaults to temperature 0, since output describing
company finances should not vary between runs. It treats an empty completion as
a failure rather than persisting it as an agent's answer, and wraps provider
errors so callers need not import the SDK. `RefusingModel` is the default when
nothing is configured: it **raises** rather than returning text, so a missing API
key surfaces as an explicit error instead of an agent appearing to answer with
nothing. `get_default_model()` never raises, so an unconfigured deployment still
imports and starts.

No mock or canned-response provider ships. A fake returning plausible text would
make it possible to run a financial workflow against fabricated prose without
noticing.

**Review semantics.** Approving a run reviews the *write-up*, not the figures it
quoted. A run citing provisional numbers stays unpublishable however often it is
approved; `is_publishable` is returned on every response so a caller never has
to infer it. Review of a run is written to the financial audit trail under
`entity_type = "agent_run"`, because agent output quoting company finances is a
financial representation.

Failure modes are distinguished rather than collapsed into 500: `403` refused
skill, `409` unapproved data or double review, `422` unmatched request or bad
`opening_cash`, `502` provider failure, `503` no provider configured.

## Not yet delivered

No document adapter, no crawler adapter. No Outreachr code ported. The VC
Fundraising Skill pack and its schemas are not imported.

No Aerora financial data has been loaded. The tables are empty, there is no
importer, and there is no stored opening-cash configuration — callers must
supply `opening_cash` on every request, which is correct but means the figure
currently lives outside the system.

No fundraising agent. Only the CFO pack has an agent; the 15 Fundraising OS
skills are registered and servable but have no agent driving them.

**The CFO path has never been run against a real model.** `OpenAIModel` is
written and wired in, but no `OPENAI_API_KEY` is configured here, so every test
runs against a stub. The adapter's `complete()` method is therefore unexercised
(providers.py sits at 64% coverage for exactly this reason). Mocking the SDK
internals would test the mock, not the adapter, so those lines are left
uncovered deliberately. A single live call against a real key is needed before
this can be called working.

## Recommended next steps

1. ~~Fix `src/config/settings.py` for Pydantic V2 and install `pytest-cov`.~~
   Done in `b27e46dd`.
2. Resolve the vendored tree, then free disk capacity.
3. ~~Import the Fundraising OS and Crewm8 skill packs with a loader and
   registry.~~ Done in `595ae98e`.
4. ~~Add SQLAlchemy models and Alembic migrations for financial records, then
   wire `src/finance/` to real company data with actuals-vs-forecast separation
   and audit history.~~ Done in `15ce1d88`.
5. ~~Expose the financial records over HTTP and join skills to verified
   figures.~~ Done in `0972405b`.
6. ~~Build `src/ai_engine/agents/` so something actually drives
   `build_skill_context`, and persist skill outputs as platform records.~~
   Done in `53313c28`.
7. ~~Add a `LanguageModel` provider adapter and an API over `agent_runs` with a
   review endpoint.~~ Done in `f93df543`. Still needs one live call against a
   real `OPENAI_API_KEY` to confirm the adapter works.
8. Import the VC Fundraising Skill pack and adapt its schemas, substituting the
   existing search integrations for Apify and Exa.
9. Once disk allows, add Docling and Crawl4AI as pinned dependencies behind
   adapters.
10. Port Outreachr domain logic last. It is the largest effort and needs the CRM
    and investor models to exist first.
