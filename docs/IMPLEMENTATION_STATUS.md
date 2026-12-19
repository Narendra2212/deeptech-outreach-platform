# Implementation Status

Aerora Dynamics Private Limited — DeepTech Outreach Platform
Branch: `feat/upstream-integration` · Updated: **2026-12-19**

This file records what is actually built and verified. Cloning or inspecting an
upstream repository is not integration and is never reported as such here.

## Summary

| Execution step | Status |
|---|---|
| 1. Clone, inspect and licence-audit 7 upstream repositories | ✅ **Complete** |
| 2. Integrate Outreachr fundraising workflow logic | ✅ **Complete** — pipeline, evidence, send controls |
| 3. Integrate IR Kit financial and IR implementations | 🟡 **Partial** — all maths done; investor updates and board reporting not built |
| 4. Import Fundraising OS and VC Fundraising skill packs | ✅ **Complete** — both imported and registered |
| 5. Import Crewm8 CFO skills, integrate CFO services | ✅ **Complete** — 36 skills, registry, CFO agent |
| 6. Integrate Docling | 🟡 **Adapter complete, library not installed** (disk) |
| 7. Integrate Crawl4AI as an optional crawler adapter | ✅ **Complete** — installed and routed |
| 8. Connect adopted features to CRM, PostgreSQL, API | ✅ **Complete** — finance and fundraising both reachable over HTTP |
| 9. End-to-end workflow tests | ❌ **Not done** — no integration tests against live infrastructure |
| 10. Production-readiness review | ❌ **Not done** |

## Totals

| | |
|---|---|
| Unit tests | 0 runnable → **356 passing**, 1 skipped |
| API routes | app unimportable → **50** |
| Database tables | 10 → **32** |
| Alembic migrations | 0 → **3** (linear, single head `20261219_03`) |
| Skill packs / skills | 0 → **3 packs, 59 skills** |
| Python modules under `src/` | 65 → **91** |

## Delivered

### 1. Upstream workspace and audit

All seven repositories cloned into git-ignored `.upstream/`, pinned by SHA,
licences verified by reading `LICENSE` rather than trusting documentation. Full
manifest in `docs/upstream/UPSTREAM_COMPONENTS.md`; licence texts retained in
`licenses/third_party/`.

Every factual claim in the brief was checked and held: 15 Fundraising OS skills,
36 Crewm8 skills, the named IR Kit files, the 6 named VC skills, Crawl4AI being
Apache-2.0.

### 2. Outreachr fundraising pipeline (`60822bd2`)

Ported from the real 39-table upstream schema. 16 new tables.

**The five send invariants** are reimplemented in `src/outreach/sending.py`.
Upstream enforces them with SQLite triggers; PostgreSQL is the target here, so
they became explicit service operations with the semantics unchanged:

| Invariant | Effect |
|---|---|
| Approval binds to content | SHA-256 over recipient, subject, body, attachments |
| Editing revokes | Approval revoked, message returns to draft. A no-op edit keeps it |
| Send needs a live matching approval | Hash must equal current content and not be expired |
| Suppressed recipients are never sent to | Global, email, domain, person, firm scopes |
| At most one send per recipient | Ledger row written **before** any provider call |

`AMBIGUOUS` is kept distinct from `SENT` and `FAILED_PRE_DISPATCH`. Treating an
unconfirmed send as failed is how duplicates happen, so the ledger row stays and
the recipient is never retried.

**Pipeline** (`src/investors/pipeline.py`): the 11-stage target ladder, with
every change writing a `PipelineEvent`. A terminal move requires a reason.
Regression is blocked by default but permitted explicitly. Round progress keeps
soft circles and hard commitments **separate**, because reporting them as one
number overstates a round.

**Scoring** (`src/investors/scoring.py`): six weighted criteria summing to 100,
each returning its own contribution and human-readable detail. Deterministic, no
model involved. Missing data scores zero rather than being skipped, so an
unresearched investor never outranks a researched one. Evidence quality is
itself a criterion.

### 3. Financial engine and records (`e33c92e1`, `15ce1d88`, `0972405b`)

IR Kit's `metrics.js` ported to `Decimal` Python: burn, runway, zero-cash,
post-money SAFE conversion, closed-form pool top-up, dilution walk, 1x
non-participating waterfall.

| Control | How |
|---|---|
| Decimal money | All monetary columns `NUMERIC(20,2)`. Generated DDL: **zero** DOUBLE PRECISION |
| Actuals vs forecasts | Every query selects one basis; no "all periods" read exists |
| External figures reviewed | `metrics_for_external_use()` raises rather than falling back |
| Source evidence | Document URI, SHA-256, page number per figure |
| Immutable audit | Append-only; Decimals stored as strings so precision survives JSON |

### 4. Skill packs and registry (`595ae98e`, `13d7ca17`)

59 skills across three packs, imported byte-identical so they can be diffed
against future releases. `payroll-processing` and `tax-compliance-management`
are gated in code — excluded from `active_skills()` and `search()`, with a
reference-only notice prefixed to their text.

### 5. CFO agent (`53313c28`, `f93df543`)

Text generation injected as a `LanguageModel`; every constraint enforced in
Python around it. Refusal precedes generation (asserted by call count). Runs
persist to `agent_runs` as DRAFT. `is_publishable` requires **both** a reviewed
run and approved actual figures, so approving a write-up cannot launder draft
numbers.

### 6. Investor research and enrichment (`13d7ca17`)

Discovery runs on the platform's existing `SearchEngineManager`. **Apify and Exa
are not required.** Aggregator hosts are never promoted to a fund's own source.

Upstream's provenance vocabulary is preserved exactly and *enforced*:
`may_contact()` refuses inferred addresses unless explicitly permitted, and
refuses role mailboxes outright. `from_public_page` does not fall back to
inference — that is a separate call, so the two can never be confused.

### 7. Document and crawler adapters (`0eb29625`)

Both pinned dependencies, not vendored. Docling extraction keeps page numbers
and document SHA-256 so a figure can be cited back to its page. `CrawlRouter`
makes "never run both crawlers on one page" structural: a URL is decided once
and remembered.

### 8. Fundraising API (`ac2e1a00`)

19 endpoints covering rounds and progress, targets and transitions, fit
scoring, outreach drafting/approval/reservation, suppressions, meetings,
diligence, commitments and tasks. App now registers 50 routes.

**Send safety holds at the boundary, not only in the service:**

- Approval and reservation are separate endpoints. There is no single "send"
  call that could skip review.
- **No endpoint dispatches mail.** `/reserve-send` writes the ledger row and
  stops. Dispatch is a worker concern, so no API call — and no test — can
  deliver a message.
- `PATCH` on a message revokes its approval and returns it to draft, so
  edit-then-send returns 409.
- Suppressed and already-sent recipients both return 409 with the reason.

Fit scoring stores the rationale with the score, since a stored score with no
explanation cannot be defended to whoever acts on it. Warm introductions already
recorded against the target are folded into the result.

Round progress names its fields for what they measure: `soft_committed`,
`hard_committed` and `remaining_against_hard` are distinct, so indicated money
cannot be read as closed money.

## Blockers and gaps

### Docling is not installed

After installing Crawl4AI the volume has **1.9 GB free**; Docling's PyTorch tree
needs more. The adapter ships tested against its validation and provenance
logic, with the library path unexercised. `DoclingAdapter.is_available()`
returns `False` here and reports that rather than raising.

### Migrations compiled, never executed

No PostgreSQL service and no Docker in this environment. All three revisions
were validated with `alembic upgrade head --sql`, which confirms they compile to
valid DDL (23 tables, 17 enum types, 97 indexes, zero DOUBLE PRECISION). That is
a real check but **not** the same as applying them. They must be run against a
live database before deployment.

### Pre-existing schema is outside Alembic

The ten original tables are still created by `Base.metadata.create_all()` at
startup. `create_all` must therefore still run first on a fresh database,
because `safe_instruments.investor_id` and `investor_firms.investor_id` reference
`investors`. A baseline migration should be generated with `--autogenerate`
against real PostgreSQL and `create_all` then removed from the lifespan handler.

### No Aerora data loaded

Every new table is empty. There is no importer and no stored opening-cash
record, so `opening_cash` must be supplied per request.

### No live model call

`OpenAIModel` is written and wired, but no `OPENAI_API_KEY` is set here, so
`complete()` is unexercised (`providers.py` at 64% coverage). Mocking the SDK
internals would test the mock.

### Vendored reference tree — needs your decision

`deeptech-outreach-platform-main/` still holds ~1.2 GB including GPL-3.0
(erpnext), AGPL-3.0 plus commercial (metabase) and Sustainable Use Licence
(n8n) source. The `.gitignore` rule preventing its commit was restored, but the
directory remains in the working tree. See `docs/upstream/LICENCE_COMPLIANCE.md`.

### `datetime.utcnow()` deprecation

`TimestampMixin` still uses it, producing most of the ~420 warnings per run. It
is scheduled for removal in a future Python. New code avoids it; changing the
mixin alters the default for every table, so it was left alone.

## Not delivered

- **No integration tests** (step 9). The two pre-existing ones collect but hang
  without live PostgreSQL and network.
- **No mail dispatch worker.** The API reserves a send; nothing yet performs the
  provider call, so no outreach can actually leave the system. That is the
  correct state until Gmail OAuth exists, but it means the outreach path is
  complete only up to reservation.
- **No deployment-readiness report** (step 10).
- **`src/integrations/gmail/`, `src/integrations/linkedin/`, `src/imports/`,
  `src/ai_engine/skills/investor_relations/`** do not exist. Deliberately not
  created as empty scaffolding, which the brief forbids.
- **IR Kit's IR half**: monthly close workflow, investor update composition,
  board reporting, data-room checklists. `prompts/` and `bin/` not adopted.
- **No fundraising agent.** Only the CFO pack has one.
- **No dependency/security audit** beyond licence verification.

## Regression results

```
python -m pytest tests/unit
356 passed, 1 skipped
```

| Suite | Tests |
|---|---|
| `test_finance_metrics.py` | 41 |
| `test_finance_models.py` | 19 |
| `test_finance_service.py` | 23 |
| `test_finance_api.py` | 21 |
| `test_skill_registry.py` | 27 |
| `test_skills_api.py` | 13 |
| `test_skill_context.py` | 14 |
| `test_cfo_agent.py` | 21 |
| `test_agents_api.py` | 21 |
| `test_outreach_sending.py` | 25 |
| `test_investor_pipeline.py` | 20 |
| `test_investor_research.py` | 29 |
| `test_document_and_crawler_adapters.py` | 40 (1 skipped) |
| `test_fundraising_api.py` | 26 |
| Pre-existing, revived | 18 |

One pre-existing test was made deterministic: `test_valid_email_syntax` depended
on a live DNS MX lookup and failed intermittently under load while passing in
isolation. It now stubs `_check_mx`.

## Recommended next steps

1. Run all three migrations against real PostgreSQL, then generate a baseline
   for the pre-existing tables and remove `create_all` from startup.
2. Resolve the vendored tree and free disk, then install Docling.
3. One live `OPENAI_API_KEY` call to confirm the provider adapter.
4. Load Aerora's financial and investor data through a real importer.
5. Gmail OAuth plus a dispatch worker, so a reserved send can actually be
   delivered under the existing approval and suppression guards.
6. Integration tests against the Docker compose stack, then the readiness review.
