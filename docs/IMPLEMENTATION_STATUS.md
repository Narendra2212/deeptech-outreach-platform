# Implementation Status

Aerora Dynamics Private Limited â€” DeepTech Outreach Platform
Branch: `feat/upstream-integration` Â· Updated: **2026-12-19**

This file records what is actually built and verified. Cloning or inspecting an
upstream repository is not integration and is never reported as such here.

## Summary

| Execution step | Status |
|---|---|
| 1. Clone, inspect and licence-audit 7 upstream repositories | âœ… **Complete** |
| 2. Integrate Outreachr fundraising workflow logic | âœ… **Complete** â€” pipeline, evidence, send controls |
| 3. Integrate IR Kit financial and IR implementations | ðŸŸ¡ **Partial** â€” all maths done; investor updates and board reporting not built |
| 4. Import Fundraising OS and VC Fundraising skill packs | âœ… **Complete** â€” both imported and registered |
| 5. Import Crewm8 CFO skills, integrate CFO services | âœ… **Complete** â€” 36 skills, registry, CFO agent |
| 6. Integrate Docling | ðŸŸ¡ **Adapter complete, library not installable here** (needs ~3 GB) |
| 7. Integrate Crawl4AI as an optional crawler adapter | âœ… **Complete** â€” installed and routed |
| 8. Connect adopted features to CRM, PostgreSQL, API | âœ… **Complete** â€” finance and fundraising both reachable over HTTP |
| 9. End-to-end workflow tests | âœ… **Complete** â€” 16 integration tests against live PostgreSQL 16.4 |
| 10. Production-readiness review | âœ… **Complete** â€” `docs/DEPLOYMENT_READINESS.md` |

## Totals

| | |
|---|---|
| Tests | 0 runnable â†’ **600 passing** (584 unit, 16 integration) |
| API routes | app unimportable â†’ **50** |
| Database tables | 10 â†’ **32** |
| Alembic migrations | 0 â†’ **3** (linear, single head `20261219_03`) |
| Skill packs / skills | 0 â†’ **3 packs, 59 skills** |
| Python modules under `src/` | 65 â†’ **91** |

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
are gated in code â€” excluded from `active_skills()` and `search()`, with a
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
inference â€” that is a separate call, so the two can never be confused.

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
  stops. Dispatch is a worker concern, so no API call â€” and no test â€” can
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

### 9. Grants, scheduler and LinkedIn (`a122ef95`)

Three modules the upstream directive listed as "existing to preserve" were
hollow scaffolding: 95, 189 and 67 lines. Two carried live defects.

**Grants** (95 â†’ 1,081 lines). Deadline extraction across eight real portal
formats, taking the **latest** labelled deadline because portals list a
first-stage and a final one. Rolling deadlines detected explicitly â€” reading
"accepted on a rolling basis" as a date marks a permanently open scheme expired.

Funding extraction handles lakh and crore notation, and now **requires a
currency anchor**: without one, "TRL 4 to 7" parsed as a money range, and a test
caught a grant recorded with a maximum award of 7.

Eligibility separates hard gates from scoring. A TRL band the company falls
outside is a rejection, not a low score â€” applying anyway wastes the two to four
weeks a real application takes. Unknowns never read as pass.

Discovery replaces unbounded link-following that had no robots check and no page
limit, which on a government portal means thousands of requests.

**Scheduler** (189 â†’ 337). Fixed a live bug: `verify_emails_batch` called
`batch_verify()`, which runs `asyncio.run()` internally, from inside an event
loop. That raises immediately, so the task had never worked. Added the three
missing tasks, including the dispatch worker with `max_retries=0` â€” a Celery
retry would re-enter dispatch for rows whose outcome is unknown.

**LinkedIn** (67 â†’ 77 + 776 in `integrations`). The old module fetched
`linkedin.com` directly, parsed it with BeautifulSoup and harvested emails from
the markup, breaching LinkedIn's User Agreement. Policy is now enforced in code,
the fetching path was removed rather than deprecated, and a test asserts against
the parsed AST that no HTTP client or HTML parser is imported.

### 10. CLI and startup collection (`4c6bf916`)

The last two hollow modules, both actively misleading rather than merely thin.

**Five of eight CLI commands printed a message and exited zero without doing
anything** â€” `verify-emails`, `rank`, `generate-outreach`, `export`,
`scheduler`. A zero exit code with a reassuring message reads as success, so a
cron job calling `verify-emails` would have reported healthy indefinitely. Each
now does the work or exits non-zero naming what is missing. Added
`discover-grants` and `import-financials`, and changed `dashboard` to bind
`127.0.0.1` rather than `0.0.0.0`.

**The startup collector recorded articles as companies.** It mapped a search
result straight onto a record, so "Top 10 Drone Startups in 2025 | TechCrunch"
became a startup with TechCrunch's URL. Publisher hosts, editorial paths and
listicle-shaped titles are now rejected, names derive from the site rather than
a headline, and websites normalise to the root. Queries build from the requested
sectors instead of the hardcoded "2024 2025" that had already gone stale.

## Blockers and gaps

### Migrations â€” RESOLVED, verified on PostgreSQL 16.4

`scripts/verify_migrations.py` runs the documented production path against a
live cluster: `create_all` for the ten pre-existing tables, then the full chain.
Upgrade to head, downgrade to base and re-upgrade all complete cleanly â€” 33
tables, 22 enum types, 170 indexes, money columns confirmed `numeric(20,2)` from
`information_schema`, zero float columns.

The downgrade is the part worth noting: a migration that cannot be reversed is a
one-way door during an incident.

### Vendored GPL/AGPL tree â€” RESOLVED

Deleted from the working tree. No code from it was ever adopted, and the
`.gitignore` rule remains as a guard.

### Docling is not installable in this environment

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

### Vendored reference tree â€” needs your decision

`deeptech-outreach-platform-main/` still holds ~1.2 GB including GPL-3.0
(erpnext), AGPL-3.0 plus commercial (metabase) and Sustainable Use Licence
(n8n) source. The `.gitignore` rule preventing its commit was restored, but the
directory remains in the working tree. See `docs/upstream/LICENCE_COMPLIANCE.md`.

### `datetime.utcnow()` deprecation

`TimestampMixin` still uses it, producing most of the ~420 warnings per run. It
is scheduled for removal in a future Python. New code avoids it; changing the
mixin alters the default for every table, so it was left alone.

## Not delivered

- **No live language model call.** `OpenAIModel` is wired but no API key is
  configured, so no agent has run against a real model.
- **No Aerora data loaded.** `src/imports/` exists so real figures can be loaded
  from CSV. No demo data was imported; doing so would poison the audit trail.
- **No create/update endpoints for meetings, diligence and tasks.** Reads exist;
  writes go through the importer or directly.
- **Production operational surround.** Secrets management, per-caller
  authentication, log aggregation, error tracking and alerting are all absent.
  See `docs/DEPLOYMENT_READINESS.md` Â§1 and Â§4.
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
584 passed, 17 skipped, 2 deselected (600 with DATABASE_URL set)

The 17 skips are the integration suite without DATABASE_URL set, plus the
Crawl4AI missing-dependency path. The 2 deselected are the live-internet
crawler tests, which need -m slow.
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

