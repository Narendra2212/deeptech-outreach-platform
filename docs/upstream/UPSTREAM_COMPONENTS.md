# Upstream Component Manifest

Aerora Dynamics Private Limited — DeepTech Outreach Platform

All checkouts live in `.upstream/`, which is git-ignored. Nothing in `.upstream/`
ships. Only code explicitly listed as **Adopted** below has been integrated.

Retrieval date for every checkout: **2026-12-17**

## Pinned checkouts

| Repository | Commit SHA | Default branch | Licence | Status |
|---|---|---|---|---|
| [lalalune/outreachr](https://github.com/lalalune/outreachr) | `203b66adbcb1109d2435aea01b2c0695b1e6e4fe` | `main` | Apache-2.0 | Cloned + inspected |
| [howieyoung/ir-kit](https://github.com/howieyoung/ir-kit) | `5f1c0b93c29c5171be9de9ae6fef97d9ac2edddf` | `main` | MIT | **Partially adopted** |
| [Kalibrio/fundraising-os](https://github.com/Kalibrio/fundraising-os) | `5a17f8f038fbf69ca24fa88ddcfba48fe03c81b9` | `master` | MIT | Cloned + inspected |
| [Overdrive-Consulting/vc-fundraising-skill](https://github.com/Overdrive-Consulting/vc-fundraising-skill) | `04c377235dc3adecaa38d861ec9127854c314602` | `main` | MIT | Cloned + inspected |
| [gokulsvision/crewm8-cfo-skills](https://github.com/gokulsvision/crewm8-cfo-skills) | `c814ff97743e465d5b8470994d93ada12fc9921c` | `main` | MIT | Cloned + inspected |
| [docling-project/docling](https://github.com/docling-project/docling) | `75bbd034f05c967a1b38e63995f78b447acf34e2` | `main` | MIT | Cloned + inspected |
| [unclecode/crawl4ai](https://github.com/unclecode/crawl4ai) | `67b33bd827ca110c171d1e28100c26c03de0946f` | `main` | Apache-2.0 | Cloned + inspected |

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

---

## Not yet adopted

The following were cloned and inspected only. No code from them is in the
application. Claims of integration would be false.

| Upstream | Verified contents | Intended destination |
|---|---|---|
| `outreachr` | 398 files; TypeScript monorepo (`apps/`, `packages/`) | `src/investors/`, `src/crm/`, `src/outreach/` |
| `fundraising-os` | **15** `SKILL.md` files under `skills/` | `src/ai_engine/skills/fundraising/` |
| `vc-fundraising-skill` | 8 skills under `.claude/skills/` (the 6 named in the brief, plus `export-csv` and `reset`) | `src/investors/research/`, `src/ai_engine/skills/investor_research/` |
| `crewm8-cfo-skills` | **36** `SKILL.md` files | `src/ai_engine/skills/cfo/` |
| `docling` | 2,141 files; Python package | `src/documents/docling_adapter.py` (pinned dependency, not vendored) |
| `crawl4ai` | 1,036 files; Python package | `src/crawler/adapters/crawl4ai_adapter.py` (pinned dependency, not vendored) |

Skill counts were verified by counting `SKILL.md` files in each checkout and
match the figures in the engineering brief.

## Notes for future adoption

**Docling and Crawl4AI must be pinned dependencies, not vendored source.** Both
are maintained Python packages. Copying their source into the runtime would take
on their full maintenance burden for no benefit.

**Crawl4AI prints a promotional cloud banner.** `crawl4ai/cloud_notice.py`
writes to stderr on first crawler start, after setup, and when a crawl is
blocked by anti-bot protection. Set `CRAWL4AI_NO_CLOUD_NOTICE=1` in production.
This is advertising only and carries no licence obligation; Crawl4AI is
Apache-2.0.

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
