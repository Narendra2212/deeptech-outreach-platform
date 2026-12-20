# Deployment Readiness Review

Aerora Dynamics Private Limited — DeepTech Outreach Platform
Branch: `feat/upstream-integration` · Reviewed: **2026-12-19**

**Verdict: not ready for production. Ready for a staging deployment** once the
three blockers in §1 are cleared.

The engineering is verified; the operational surround is not. Nothing below is
inferred — every claim names how it was checked.

---

## 1. Blockers

### 1.1 No secrets management — blocker

Credentials are read from environment variables via `pydantic-settings`. There
is no vault integration, no rotation, and no audit of who read a secret. The
platform now holds four Gmail OAuth values, an OpenAI key and database
credentials.

A leaked `GMAIL_REFRESH_TOKEN` lets an attacker send mail as the founder to
investors. That is a reputational event, not just a security one.

**Required:** AWS Secrets Manager or equivalent, with rotation. `.env` files
must not reach a deployed host.

### 1.2 API authentication is a single shared key — blocker

`src/dashboard/backend/main.py` guards every route except `/health` with one
`X-API-Key`. There are no users, no roles, and no per-caller revocation.

The API can approve financial periods, approve outreach, and reserve sends.
One shared secret for all three is too coarse: anyone who can read a figure can
also authorise an email to an investor.

**Required:** per-caller identity and at minimum a separation between read,
financial-approval and outreach-approval rights.

### 1.3 `create_all` still runs at startup — blocker

The lifespan handler calls `Base.metadata.create_all`. With multiple workers
this races, and it silently diverges from the models whenever a column changes.

The ten pre-existing tables have no migration, which is why it is still there.

**Required:** generate a baseline migration with `--autogenerate` against a real
database, verify it, then delete the `create_all` call.

---

## 2. What is verified

### 2.1 Migrations — verified against PostgreSQL 16.4

Run with `scripts/verify_migrations.py` against a live cluster, reproducing the
production path (`create_all` for pre-existing tables, then the chain):

| Check | Result |
|---|---|
| `upgrade head` | applied, head `20261219_03` |
| `downgrade base` | clean, no tables left behind |
| Re-`upgrade head` | applied |
| Tables | 33 |
| Enum types | 22 |
| Indexes | 170 |
| Money columns | `numeric(20,2)`, confirmed from `information_schema` |
| `double precision` / `real` on financial tables | **none** |

The downgrade matters: a migration that cannot be reversed is a one-way door
during an incident.

### 2.2 Tests

```
python -m pytest tests          470 passed, 1 skipped, 2 deselected
```

| Suite | Count | Environment |
|---|---|---|
| Unit | 454 | SQLite / in-process |
| Integration | 16 | **Live PostgreSQL 16.4** |
| Deselected | 2 | Live-internet crawler, `-m slow` |
| Skipped | 1 | Crawl4AI missing-dependency path, moot once installed |

Integration tests run on PostgreSQL specifically to prove what SQLite cannot:
`NUMERIC` precision survives a round trip, enum columns are real types,
`(month, basis)` uniqueness lets an actual and a forecast coexist, and
send-once is enforced by a database constraint rather than application code.

### 2.3 Financial controls

| Control | Verified by |
|---|---|
| Decimal money end to end | `information_schema` query; zero float columns |
| Actuals never mixed with forecasts | Every query takes one basis; no "all periods" read exists |
| External figures require approval | `metrics_for_external_use()` raises rather than degrading |
| Immutable audit trail | Append-only table, no `updated_at`, no update path |
| Decimal precision in audit | Stored as strings; asserted in tests |
| Imports never auto-approve | Importer writes DRAFT only; asserted |

### 2.4 Outreach safety

The highest-risk surface in the platform, and the most heavily tested:

| Guarantee | Mechanism |
|---|---|
| Approval binds to exact content | SHA-256 over recipient, subject, body, attachments |
| Editing revokes approval | Message returns to draft; a no-op edit does not |
| Send needs a live matching approval | Hash compared again at reservation **and** at dispatch |
| Suppression is absolute | Global, email, domain, person and firm scopes |
| At most one send per recipient | Unique constraint on normalised recipient, verified on PostgreSQL |
| Unconfirmed sends are never retried | `AMBIGUOUS` is distinct from failed; the row stays |
| No API call can send mail | The API stops at reservation; only the worker dispatches |

### 2.5 Licence compliance

Seven upstreams, all pinned by SHA, licences read from `LICENSE` rather than
assumed. Full texts in `licenses/third_party/`. All MIT or Apache-2.0;
attribution recorded per adopted component.

The vendored reference tree carrying GPL-3.0 (erpnext), AGPL-3.0 plus
commercial (metabase) and Sustainable Use Licence (n8n) source has been
**deleted** from the working tree. No code from it was ever adopted.

---

## 3. Gaps that are not blockers

### 3.1 Docling is not installed

The adapter is written, pinned and tested for its validation and provenance
logic, but the library is absent. Installation was attempted twice, including
with CPU-only PyTorch wheels; Docling plus Torch needs roughly 3 GB and the
volume could not provide it.

Document extraction therefore does not run. `DoclingAdapter.is_available()`
returns `False` and reports that rather than raising, so nothing else breaks.

**Note:** the failed install uninstalled `python-dotenv`, `requests` and
`websockets` and could not reinstall them, briefly breaking the environment.
They were repaired and the suite re-verified. Install Docling in a container
with adequate disk, never in place on a working machine.

### 3.2 No language model has ever been called

`OpenAIModel` is written and wired, but no `OPENAI_API_KEY` is configured, so
`complete()` is unexercised (`providers.py` at 64% coverage). Mocking the SDK
internals would test the mock. One live call is needed before any agent path can
be called working.

Until then `get_default_model()` returns `RefusingModel`, which raises rather
than returning text, so a missing key cannot look like an empty answer.

### 3.3 No Aerora data is loaded

Every new table is empty. `src/imports/` exists so real figures can be loaded
from CSV without hand entry. No demo or synthetic financial data was imported;
doing so would poison the audit trail the approval system protects.

### 3.4 Shared global Python interpreter

`pip check` reports ten dependency conflicts. **None originate from this
project's declared dependencies.** They come from unrelated packages co-installed
in the same global interpreter — `ccxt`, `numba`, `opentelemetry`, `postgrest`,
`realtime`, `python-jose`.

That is itself the finding: this project is installed into a shared global
Python alongside other work. A deployment must use a dedicated virtualenv or
container image built from `requirements.txt` alone.

### 3.5 `datetime.utcnow()` deprecation

`TimestampMixin` uses it, producing most of the ~730 warnings per run. It is
scheduled for removal; new code avoids it. Changing the mixin alters the default
for every table, so it was left for a deliberate migration.

### 3.6 No fundraising API coverage for meetings and diligence writes

Read endpoints exist for meetings, diligence and tasks; there are no create or
update endpoints. Records can be produced by the importer or directly, but not
through the API.

---

## 4. Operational requirements before production

| Item | State |
|---|---|
| Secrets manager | **Missing** — §1.1 |
| Per-caller authentication | **Missing** — §1.2 |
| Baseline migration, `create_all` removed | **Missing** — §1.3 |
| Database backups and restore drill | Not configured |
| Migration rollback rehearsal | Downgrade verified in test; never rehearsed on real data |
| Structured log aggregation | `structlog` emits JSON; no sink configured |
| Error tracking | None |
| Metrics and alerting | None. Minimum: ambiguous-send count, failed dispatch rate, unapproved-period age |
| Rate limiting on the API | None |
| CORS | Wildcard in development, fixed origin in production. Verify before exposure |
| Celery worker deployment | Declared; dispatch worker not yet scheduled |
| Crawl robots/terms review | Enforced in code; no legal sign-off recorded |

### Specific alerting recommendation

Alert on **any** `AMBIGUOUS` send ledger row. Each one means a message may or
may not have reached an investor, and resolving it is a human task. Silence
there is indistinguishable from success.

---

## 5. Recommended sequence

1. Clear §1.1–§1.3.
2. Build a container image from `requirements.txt` in a clean virtualenv;
   confirm `pip check` is clean inside it.
3. Install Docling in that image and run the adapter against real PDFs,
   spreadsheets and a scanned document.
4. One live OpenAI call to confirm the provider adapter.
5. Load Aerora's real financials and cap table through `src/imports/`, with a
   dry run first, then approve the periods deliberately.
6. Configure Gmail OAuth with a send-only scope. Dispatch **one** test message
   to an internal address and confirm the ledger records `SENT`.
7. Add log aggregation, error tracking and the ambiguous-send alert.
8. Staging soak with real crawls, then re-review.

---

## 6. Evidence

Every claim above is reproducible:

```bash
# Migrations against a real database
VERIFY_DATABASE_URL=postgresql+psycopg2://... python scripts/verify_migrations.py

# Full suite, including integration tests
DATABASE_URL=postgresql://... python -m pytest tests

# Live-internet crawler tests, opt-in
python -m pytest -m slow tests/integration/test_crawler.py

# Dependency conflicts
python -m pip check
```

Platform totals at review: **50 API routes**, **32 tables**, **3 migrations**,
**70 skills across 4 packs**, **110 Python modules** under `src/`,
**600 passing tests** (584 unit, 16 integration).

### Addendum — defects found while completing the platform modules

Building out `grants`, `scheduler`, `linkedin`, `cli` and `startups` surfaced
four live defects in code that predated this work. Each is fixed, and each is
worth knowing about because they share a shape: **code that appeared to work
while doing nothing, or doing the wrong thing quietly.**

| Defect | Consequence |
|---|---|
| `verify_emails_batch` called `asyncio.run()` from inside an event loop | The task raised on every run; it had never worked |
| Five CLI commands printed a message and exited zero | A cron job would report healthy while doing nothing |
| `src/linkedin` fetched LinkedIn and harvested emails from markup | Breach of LinkedIn's User Agreement; contacts with no provenance |
| Startup collector recorded search titles as company names | Listicles and news articles stored as companies |

A fifth was caught by a test during development: grant funding extraction
matched "TRL 4 to 7" as a money range, recording a maximum award of 7.

None of these would have failed loudly in production. That is the argument for
the assertions now covering them.
