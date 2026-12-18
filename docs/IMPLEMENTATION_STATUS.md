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
| 4. Import Fundraising OS and VC Fundraising skill packs | Not started |
| 5. Import Crewm8 CFO skills, integrate CFO services | Not started |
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
| `tests/unit/` | 0 runnable (5 collection errors) | **59 passed** |
| `tests/unit/test_finance_metrics.py` | — | 41 passed |
| Pre-existing unit tests revived | 0 | 18 passed |
| `src.dashboard.backend.main` import | fails | succeeds, 13 routes |
| `tests/integration/` | collection error | collects; requires live PostgreSQL and network |

```
python -m pytest tests/unit
59 passed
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

No database migrations, no API endpoints, no skill loader, no CFO registry, no
document adapter, no crawler adapter. None of the 51 upstream skill files
(15 + 36) have been imported. No Outreachr code has been ported.

## Recommended next steps

1. ~~Fix `src/config/settings.py` for Pydantic V2 and install `pytest-cov`.~~
   Done in `b27e46dd`.
2. Resolve the vendored tree, then free disk capacity.
3. Import the Fundraising OS and Crewm8 skill packs with a loader and registry.
   These are Markdown and need no heavy dependencies, so they are not blocked by
   disk and deliver the most capability per unit of risk.
4. Add SQLAlchemy models and Alembic migrations for financial records, then wire
   `src/finance/` to real company data with actuals-vs-forecast separation and
   audit history.
5. Once disk allows, add Docling and Crawl4AI as pinned dependencies behind
   adapters.
6. Port Outreachr domain logic last. It is the largest effort and needs the CRM
   and investor models to exist first.
