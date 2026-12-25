# Upstream Component Manifest

Aerora Dynamics Private Limited — DeepTech Outreach Platform

All checkouts live in `.upstream/`, which is git-ignored. Nothing in `.upstream/`
ships. Only code explicitly listed as **Adopted** below has been integrated.

> **Reconciled 2026-12-23.** This file used to say that Outreachr, the VC
> fundraising skill, Docling and Crawl4AI were only cloned, while the status file
> described Outreachr as in use. The source, commits and tests were checked: parts
> of Outreachr and the VC skill **are** adopted (commits `60822bd` and `f3607b5`),
> and Docling and Crawl4AI have tested adapters without the libraries being
> installed (commit `0eb2962`). The tables below now say so.

Retrieval date for every checkout: **2026-12-17**

## Pinned checkouts

| Repository | Commit SHA | Default branch | Licence | Status |
|---|---|---|---|---|
| [lalalune/outreachr](https://github.com/lalalune/outreachr) | `203b66adbcb1109d2435aea01b2c0695b1e6e4fe` | `main` | Apache-2.0 | **Adopted** in part (ported) |
| [howieyoung/ir-kit](https://github.com/howieyoung/ir-kit) | `5f1c0b93c29c5171be9de9ae6fef97d9ac2edddf` | `main` | MIT | **Partially adopted** |
| [Kalibrio/fundraising-os](https://github.com/Kalibrio/fundraising-os) | `5a17f8f038fbf69ca24fa88ddcfba48fe03c81b9` | `master` | MIT | **Adopted** (skills) |
| [Overdrive-Consulting/vc-fundraising-skill](https://github.com/Overdrive-Consulting/vc-fundraising-skill) | `04c377235dc3adecaa38d861ec9127854c314602` | `main` | MIT | **Adopted** (skills, schemas) |
| [gokulsvision/crewm8-cfo-skills](https://github.com/gokulsvision/crewm8-cfo-skills) | `c814ff97743e465d5b8470994d93ada12fc9921c` | `main` | MIT | **Adopted** (skills) |
| [docling-project/docling](https://github.com/docling-project/docling) | `75bbd034f05c967a1b38e63995f78b447acf34e2` | `main` | MIT | Adapter only, library not installed |
| [unclecode/crawl4ai](https://github.com/unclecode/crawl4ai) | `67b33bd827ca110c171d1e28100c26c03de0946f` | `main` | Apache-2.0 | Adapter only, library not installed here |

`fundraising-os` tracks `master`, not `main`. Clone commands that assume `main`
will fail against it.

Licence texts are retained verbatim in `licenses/third_party/`.

## Reproducing the checkouts

```bash
mkdir -p .upstream
git clone --filter=blob:none --depth 1 https://github.com/lalalune/outreachr.git .upstream/outreachr
git clone --filter=blob:none --depth 1 https://github.com/howieyoung/ir-kit.git .upstream/ir-kit
git clone --filter=blob:none --depth 1 https://github.com/Kalibrio/fundraising-os.git .upstream/fundraising-os
git clone --filter=blob:none --depth 1 https://github.com/Overdrive-Consulting/vc-fundraising-skill.git .upstream/vc-fundraising-skill
git clone --filter=blob:none --depth 1 https://github.com/gokulsvision/crewm8-cfo-skills.git .upstream/crewm8-cfo-skills
git clone --filter=blob:none --depth 1 https://github.com/docling-project/docling.git .upstream/docling

# crawl4ai: clone WITHOUT the blob filter. Its blobs fail to resolve from the
# promisor remote on a partial clone, leaving an empty working tree.
git clone --depth 1 https://github.com/unclecode/crawl4ai.git .upstream/crawl4ai
```

Then pin each checkout to the SHA in the table above before relying on it.

---

## Adopted components

### 1. IR Kit — financial and cap-table mathematics

| Field | Value |
|---|---|
| Upstream | `howieyoung/ir-kit` @ `5f1c0b93` |
| Licence | MIT, Copyright (c) 2026 Howie Young |
| Source path | `public/js/metrics.js` |
| Destination | `src/finance/metrics.py`, `src/finance/__init__.py` |
| Method | Selective source adoption (JavaScript → Python port) |
| Tests | `tests/unit/test_finance_metrics.py` — 41 tests, all passing |
| Commit | `e33c92e` |
| Runtime dependencies | None beyond the standard library (`decimal`, `dataclasses`, `math`) |

**Adopted functionality**

- Cumulative cash roll-forward with null-safe month handling (`derive`)
- Burn rate (trailing 3-month mean P&L), runway, zero-cash month (`latest_metrics`)
- MoM revenue growth, YoY traffic growth, ARR run-rate, SaaS revenue share
- Revenue per invoice and its MoM delta; user growth
- Cap-table totals with option-pool separation (`cap_totals`)
- SAFE implied ownership (`safe_implied_pct`)
- Priced-round modelling under the post-money SAFE percentage method, including
  effective-cap selection and closed-form option-pool top-up (`model_round`)
- Sequential SAFE → Seed → Series A dilution walk (`dilution_walk`)
- 1x non-participating liquidation waterfall with conversion test (`waterfall`)

**Modifications from upstream**

1. IEEE-754 `Number` replaced with `decimal.Decimal` throughout, so monetary
   results are exact and auditable. This is a requirement for authoritative
   financial figures, not a stylistic choice.
2. `Infinity` runway replaced with `runway is None` plus an explicit
   `cash_flow_positive` flag, and a `monthly_burn` property returning a
   positive magnitude.
3. Plain objects replaced with frozen dataclasses, so results are immutable.
4. Naming converted to `snake_case`; keyword-only arguments on `model_round`
   and `waterfall`.
5. The upstream `(1 - e || 1)` zero-denominator guard in the pool top-up is
   preserved deliberately; see the inline comment in `model_round`.

Calculation semantics — null handling, the cumulative-cash advance rule, the
post-money SAFE percentage method and the pool top-up — are preserved exactly.

**Not adopted from ir-kit**

`public/js/financials.js`, `captable.js`, `crm.js`, `dashboard.js` and
`updates.js` are browser rendering layers bound to a `localStorage`-backed
JSON store. They are UI, not domain logic, and adopting them would introduce a
second source of truth. PostgreSQL remains authoritative. The demo financial
data in `public/js/seed.js` is **not** Aerora data and has not been imported.

**Security review**: the port is pure arithmetic. No I/O, no network, no
deserialisation, no eval. Inputs are coerced through a single `_to_decimal`
guard that rejects non-numeric values rather than raising.

### 2. Fundraising OS — agent skill pack

| Field | Value |
|---|---|
| Upstream | `Kalibrio/fundraising-os` @ `5a17f8f0` (branch `master`) |
| Licence | MIT, Copyright (c) 2026 Ludovic Bodin |
| Source path | `skills/` |
| Destination | `src/ai_engine/skills/fundraising/` |
| Method | Skill integration (verbatim import) |
| Tests | `tests/unit/test_skill_registry.py` |
| Commit | `595ae98e` |
| Runtime dependencies | `pyyaml` (already declared) |

All 15 skills: `raise-decision`, `raise-context`, `fundraising-plan`,
`investor-list`, `warm-intro-map`, `deck`, `financial-projection`,
`pitch-rehearsal`, `investor-brief`, `outreach`, `pipeline`, `data-room`,
`investor-comms`, `pace`, `closing`. Supporting `references/` files included.

**Modifications:** none. Files are byte-identical to upstream. Platform
adaptation lives in `src/ai_engine/skills/registry.py`, so upstream diffs stay
clean. Deviations from upstream guidance (PostgreSQL over Markdown artifacts,
deterministic finance, approval gates) are recorded in the pack's
`ATTRIBUTION.md` rather than by editing skill text.

### 3. Crewm8 CFO — agent skill pack

| Field | Value |
|---|---|
| Upstream | `gokulsvision/crewm8-cfo-skills` @ `c814ff97` |
| Licence | MIT, Copyright (c) 2026 Gokul |
| Source paths | `skills/`, `SKILL_GRAPH.md`, `GLOSSARY.md` |
| Destination | `src/ai_engine/skills/cfo/` |
| Method | Skill integration (verbatim import) |
| Tests | `tests/unit/test_skill_registry.py`, `tests/unit/test_skills_api.py` |
| Commit | `595ae98e` |
| Runtime dependencies | `pyyaml` (already declared) |

36 skills across 7 directories. 35 sit inside six category directories;
`cfo-orchestrator` sits at the pack root because it is the router that
dispatches to the others. The upstream structure is preserved so
`SKILL_GRAPH.md` remains meaningful. Dependency graph: 51 nodes, 211 edges,
every edge resolvable.

**Modifications:** none to skill content.

**Security review.** Two skills are gated in code, not merely documented:
`payroll-processing` and `tax-compliance-management` are excluded from
`active_skills()` and from `search()`, and their instruction text is prefixed
with a reference-only notice. Per the brief, they are imported as knowledge but
not activated until the required legal and accounting configuration and
professional review process exist. Skill content is inert Markdown; the registry
performs no execution and the API is read-only.

---

### 4. Outreachr — investor pipeline and send controls

| Field | Value |
|---|---|
| Upstream | `lalalune/outreachr` @ `203b66ad` |
| Licence | Apache-2.0. Licence and `NOTICE` kept in `licenses/third_party/`, and named in the root `NOTICE` |
| Source | `packages/core`: `migrations.ts` and its targets, pipeline, messages, suppression and ledger logic |
| Destination | Tables in `src/database/models.py`; `src/investors/pipeline.py`, `src/investors/scoring.py`, `src/outreach/sending.py` |
| Method | Port from TypeScript to Python and PostgreSQL. No upstream file is copied |
| Tests | `test_investor_pipeline`, `test_outreach_sending`, `test_sending`, `test_acceptance` |
| Commit | `60822bd` |

**Changed since:** sixteen pipeline stages, separate figures for each kind of
money, customers as well as investors, follow-ups under conditions, sending modes,
and a claim that is committed before Gmail is called. Each ported file names its
origin in its header.

**Not taken:** the hosted and desktop applications, billing, connectors, bundled
third-party code and the sample investor database.

### 5. VC fundraising skill — investor research

| Field | Value |
|---|---|
| Upstream | `Overdrive-Consulting/vc-fundraising-skill` @ `04c37723` |
| Licence | MIT |
| Destination | `src/ai_engine/skills/investor_research/` (8 skills and schemas, unmodified); ideas adapted in `src/investors/research/`, `src/investors/enrichment/`, `src/investors/scoring.py` |
| Tests | `test_skill_registry`, `test_fundraising`, `test_agents_run` |
| Commit | `f3607b5` |

Apify and Exa are not needed; the platform's own search providers are used.

### 6. IR Kit — investor relations skills

11 skills from the repository in section 1, under
`src/ai_engine/skills/investor_relations/`, with `ATTRIBUTION.md`.

### 7. Docling and Crawl4AI — adapters

`src/documents/docling_adapter.py` and `src/crawler/adapters/crawl4ai_adapter.py`
call the published packages and are tested with stand-ins
(`test_document_and_crawler_adapters`). Neither library is installed in the
development container, so **neither has processed a real document or page here**.
Without them, text files and plain web pages still work.

### 8. grant-writer-agent — weighing and reviewing applications

| Field | Value |
|---|---|
| Upstream | `darylalim/grant-writer-agent` @ `b31f87d0` |
| Licence | MIT, Copyright (c) 2026 Daryl Lim. Kept in `licenses/third_party/` |
| Destination | `src/funding/grants.py`, `src/funding/writing.py` |
| Method | Method and section guidance adapted. The platform's own model access, records, approvals and storage are used |
| Tests | `test_funding_ai` |

**Changed:** quotations are compared with the page word for word, figures that nobody
recorded are refused, and nothing is submitted.

## How the skills are used

The 70 skills give instructions. `src/agents/registry.py` pairs them with 30
agents, which receive only the records their tools read, and whose output is saved
as a run to be reviewed. A skill cannot call a tool or reach a record by itself.

## Notes for future adoption

**Docling and Crawl4AI must be pinned dependencies, not vendored source.** Both
are maintained Python packages. Copying their source into the runtime would take
on their full maintenance burden for no benefit.

**Crawl4AI prints a promotional cloud banner.** `crawl4ai/cloud_notice.py`
writes to stderr on first crawler start, after setup, and when a crawl is
blocked by anti-bot protection. Set `CRAWL4AI_NO_CLOUD_NOTICE=1` in production.
That banner is only advertising, but its licence does require a credit, which is in
the root `NOTICE`.

**Apache-2.0 obligations** apply to `outreachr` and `crawl4ai`: on adoption,
retain the licence, state modifications, and preserve any `NOTICE` content.

## Upstream update procedure

1. `git -C .upstream/<repo> fetch --depth 1 origin <branch>`
2. Diff only the adopted paths against the recorded SHA, for example:
   `git -C .upstream/ir-kit diff 5f1c0b93..FETCH_HEAD -- public/js/metrics.js`
3. If adopted paths are unchanged, update the SHA here and stop.
4. If they changed, port the change by hand, re-run the equivalence tests, and
   update both the SHA and the modification notes above.

Never overwrite an adopted file wholesale from upstream. Every adopted file
carries deliberate local modifications that a blind copy would silently revert.
