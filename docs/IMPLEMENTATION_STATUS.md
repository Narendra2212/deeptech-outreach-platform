# Implementation Status

Aerora Dynamics Private Limited â€” DeepTech Outreach Platform
Branch: `feat/upstream-integration` Â· Updated: **2026-12-20**

This file records what is actually built and verified. Cloning or inspecting an
upstream repository is not integration and is never reported as such here.

## Summary

| Execution step | Status |
|---|---|
| 1. Clone, inspect and licence-audit 7 upstream repositories | âœ… **Complete** |
| 2. Integrate Outreachr fundraising workflow logic | âœ… **Complete** â€” pipeline, evidence, send controls |
| 3. Integrate IR Kit financial and IR implementations | âœ… **Complete** â€” metrics, monthly close, investor updates, data-room audit, 11 IR prompt skills |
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
| Tests | 0 runnable â†’ **650 passing** (634 unit, 16 integration) |
| API routes | app unimportable â†’ **51** |
| Database tables | 10 â†’ **33** |
| Alembic migrations | 0 â†’ **4** (linear, single head `20261220_04`) |
| Skill packs / skills | 0 â†’ **4 packs, 70 skills** |
| Python modules under `src/` | 65 â†’ **108** |
| Operator interface | none â†’ **11 files**, 7 views at `/ui` |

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

### 11. Operator interface and credential configuration

**There was no UI.** `src/dashboard/` held a FastAPI application and nothing
else: no HTML, no `package.json`, no static directory. Fifty-one JSON endpoints
with no way to reach them except `curl`.

Built as static HTML and vanilla ES modules served by the API process at `/ui`
â€” no build step, no `node_modules`, no bundler. Eleven files for seven views:
Overview, Finance, Fundraising, Grants, Agents, Skills and Settings. React with
Vite was considered and rejected: it adds a dependency tree and a build artifact
to a Python deployment for a page that fetches JSON and renders tables. IR Kit
upstream uses vanilla ES modules, which is also where the metric formatters came
from.

Money is rendered straight from the decimal strings the API returns and is never
parsed to a JavaScript number. Thousands separators are inserted by string
manipulation for exactly that reason: `Intl.NumberFormat` needs a `Number`, and
`Number` is IEEE-754.

**Credentials are now configurable from the interface** rather than requiring
shell access to edit environment variables on a deployed host:

| Piece | What it does |
|---|---|
| `src/config/secrets.py` | Envelope encryption. One master key in the environment; every other credential encrypted with it |
| `app_secrets` table (migration `20261220_04`) | Stores ciphertext and a masked hint, never plaintext |
| `routers/settings.py` | Write-only API. `PUT` sets, `DELETE` clears, `GET` returns a masked hint and never a value |
| `apply_stored_credentials()` | Updates the live `Settings` object so a saved key takes effect without a restart |
| `/api/settings/readiness` | Reports which features have the credentials they need, so the UI disables what would fail |

The write-only design is the point: there is no endpoint that returns a stored
credential, so a compromised session cannot read out what it did not already
know. The hint shows the last four characters, which identifies *which* key is
configured without disclosing it; values of eight characters or fewer are masked
entirely, because showing four of eight discloses half.

Nine credentials are managed (OpenAI, four Gmail OAuth values, Google CSE pair,
Bing, SerpAPI). The list is an allow-list: a name outside it is rejected with a
404 rather than written, so the endpoint cannot become a way to insert arbitrary
rows.

Verified against a live server on PostgreSQL 16.4: the page loads without an API
key, `/api` does not, a saved credential returns a masked hint, the plaintext
appears nowhere in any response, the database row holds Fernet ciphertext, and
deleting restores the environment value rather than blanking it.

## Blockers and gaps

### Migrations â€” RESOLVED, verified on PostgreSQL 16.4

`scripts/verify_migrations.py` runs the documented production path against a
live cluster: `create_all` for the ten pre-existing tables, then the full chain.
Upgrade to head, downgrade to base and re-upgrade all complete cleanly â€” 34
tables, 22 enum types, 174 indexes, money columns confirmed `numeric(20,2)` from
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

### Pre-existing schema is outside Alembic

The ten original tables are still created by `Base.metadata.create_all()` at
startup. `create_all` must therefore still run first on a fresh database,
because `safe_instruments.investor_id` and `investor_firms.investor_id` reference
`investors`. A baseline migration should be generated with `--autogenerate`
against real PostgreSQL and `create_all` then removed from the lifespan handler.

### No Aerora data loaded

Every new table is empty. `src/imports/financials.py` exists so real figures can
be loaded from CSV, and it writes `DRAFT` only, so nothing auto-approves. No
demo or synthetic data was imported: it would poison the audit trail the
approval system protects, and there is no way to tell a fabricated figure from a
real one once it is in the table.

### No live model call

`OpenAIModel` is written and wired, but no `OPENAI_API_KEY` has been supplied,
so `complete()` is unexercised. Mocking the SDK internals would test the mock.
The key can now be entered in Settings without a redeploy, so this is a
five-minute check once a key exists.

### Master key must be set before credentials can be stored

`SECRET_ENCRYPTION_KEY` is the one value that cannot be configured from the
interface, because it is what protects everything on it. Without it the Settings
page renders, explains itself and refuses writes with a 503 rather than failing
obscurely. Generate one with:

```bash
python -c "from src.config.secrets import generate_master_key; print(generate_master_key())"
```

Changing it afterwards makes every stored credential undecryptable. They are
skipped with a warning rather than taking startup down, but must be re-entered.

### `datetime.utcnow()` deprecation

`TimestampMixin` still uses it, producing most of the ~730 warnings per run. It
is scheduled for removal in a future Python. New code avoids it; changing the
mixin alters the default for every table, so it was left for a deliberate
migration.

## Not delivered

- **No live language model call.** `OpenAIModel` is wired but no API key has been
  supplied, so no agent has run against a real model.
- **No Aerora data loaded.** The importer exists; no real figures have gone
  through it.
- **Docling library not installed.** The adapter is written and tested for its
  validation and provenance logic; the library path is unexercised.
- **No create/update endpoints for meetings, diligence and tasks.** Reads exist;
  writes go through the importer or directly.
- **Credential rotation.** Replacing `SECRET_ENCRYPTION_KEY` orphans every
  stored credential. There is no re-encryption path.
- **Per-caller authentication.** One shared `X-API-Key` covers reading figures,
  approving them, authorising outreach and replacing the Gmail token. See
  `docs/DEPLOYMENT_READINESS.md` Â§1.2.
- **Baseline migration for the ten pre-existing tables.** `create_all` still
  runs at startup. See Â§1.3.
- **Operational surround.** Log aggregation, error tracking, alerting and rate
  limiting are all absent. See Â§4.
- **No dependency/security audit** beyond licence verification.
- **No browser test automation.** The UI is checked by asserting that every
  referenced asset exists, every tab has a view, and every API path it calls is
  a real route, plus one manual run against a live server. There is no
  Playwright or Selenium suite driving the page.

## Regression results

```
DATABASE_URL=postgresql://... python -m pytest tests
650 passed, 1 skipped, 2 deselected

Without DATABASE_URL: 634 passed, 17 skipped â€” the 16 integration tests skip
rather than failing. The remaining skip is the Crawl4AI missing-dependency
path. The 2 deselected are the live-internet crawler tests, which need -m slow.
```

Collected per file (`pytest --collect-only`):

| Suite | Tests |
|---|---|
| `test_grants.py` | 71 |
| `test_finance_metrics.py` | 41 |
| `test_document_and_crawler_adapters.py` | 40 (1 skipped) |
| `test_secrets.py` | 37 |
| `test_cli_and_startups.py` | 34 |
| `test_finance_reporting.py` | 29 |
| `test_investor_research.py` | 29 |
| `test_skill_registry.py` | 27 |
| `test_fundraising_agents.py` | 26 |
| `test_fundraising_api.py` | 26 |
| `test_linkedin_policy.py` | 25 |
| `test_outreach_sending.py` | 25 |
| `test_imports.py` | 25 |
| `test_finance_service.py` | 23 |
| `test_agents_api.py` | 21 |
| `test_cfo_agent.py` | 21 |
| `test_finance_api.py` | 21 |
| `test_investor_pipeline.py` | 20 |
| `test_finance_models.py` | 19 |
| `test_gmail_dispatch.py` | 17 |
| `test_skill_context.py` | 14 |
| `test_skills_api.py` | 13 |
| `test_ui_serving.py` | 13 |
| `test_validators.py` | 11 |
| Pre-existing, revived (`test_ai_ranker`, `test_email_verification`) | 7 |
| Integration (`test_api`, `test_end_to_end`, `test_crawler`) | 5 / 11 / 2 |

One pre-existing test was made deterministic: `test_valid_email_syntax` depended
on a live DNS MX lookup and failed intermittently under load while passing in
isolation. It now stubs `_check_mx`.

## Recommended next steps

1. Generate `SECRET_ENCRYPTION_KEY` and set it in the deployment environment,
   then enter the OpenAI key at `/ui/#/settings` and run one agent to confirm
   the provider adapter.
2. Generate a baseline migration for the ten pre-existing tables with
   `--autogenerate` against real PostgreSQL, verify it, then remove
   `create_all` from the lifespan handler.
3. Build a container image from `requirements.txt` in a clean virtualenv and
   install Docling there; run the adapter against real PDFs and spreadsheets.
4. Load Aerora's financial and cap-table data through `src/imports/`, dry run
   first, then approve the periods deliberately.
5. Enter the four Gmail OAuth values in Settings and schedule the dispatch
   worker, so a reserved send can be delivered under the existing approval and
   suppression guards. Dispatch one test message to an internal address first.
6. Replace the shared API key with per-caller identity, separating read,
   financial-approval, outreach-approval and credential-write rights.
7. Add log aggregation, error tracking and the ambiguous-send alert, then a
   staging soak and re-review.

