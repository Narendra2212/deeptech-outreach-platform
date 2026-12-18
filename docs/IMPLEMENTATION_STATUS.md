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
| 8. Connect adopted features to CRM, PostgreSQL, API | Not started |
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
| Monthly financial close | Not started — needs DB models |
| Monthly investor updates | Not started |
| Board reporting | Not started |
| Data-room checklists | Not started |

Financial control requirements met so far: all monetary values use `Decimal`;
the engine is pure and deterministic with no I/O or LLM involvement. Still
outstanding: actuals-vs-forecast separation, source evidence retention,
immutable audit history, and review gates for financial adjustments. Those need
the database layer.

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

### 3. Application was unimportable — RESOLVED in `b27e46dd`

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
| `tests/unit/` | 0 runnable (5 collection errors) | **97 passed** |
| `test_finance_metrics.py` | — | 41 passed |
| `test_skill_registry.py` | — | 27 passed |
| `test_skills_api.py` | — | 11 passed |
| Pre-existing unit tests revived | 0 | 18 passed |
| `src.dashboard.backend.main` import | fails | succeeds, 16 routes |
| `tests/integration/` | collection error | collects; requires live PostgreSQL and network |

```
python -m pytest tests/unit
97 passed
src/finance/metrics.py   257 statements   93% coverage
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

## Not yet delivered

No database migrations. No document adapter, no crawler adapter. No Outreachr
code ported. The VC Fundraising Skill pack and its schemas are not imported.

Critically, the skills are registered but **not yet connected to company data**.
A skill can be discovered, read and routed to, but nothing yet feeds it Aerora's
actual financial or pipeline records, and nothing turns its output back into
platform records. That connection is step 8 and needs the database layer first.

## Recommended next steps

1. ~~Fix `src/config/settings.py` for Pydantic V2 and install `pytest-cov`.~~
   Done in `b27e46dd`.
2. Resolve the vendored tree, then free disk capacity.
3. ~~Import the Fundraising OS and Crewm8 skill packs with a loader and
   registry.~~ Done in `595ae98e`.
4. Add SQLAlchemy models and Alembic migrations for financial records, then wire
   `src/finance/` to real company data with actuals-vs-forecast separation and
   audit history. This is the gating step for everything else: skills are
   registered but cannot act on company data until it exists.
5. Import the VC Fundraising Skill pack and adapt its schemas, substituting the
   existing search integrations for Apify and Exa.
6. Once disk allows, add Docling and Crawl4AI as pinned dependencies behind
   adapters.
7. Port Outreachr domain logic last. It is the largest effort and needs the CRM
   and investor models to exist first.
