# Attribution — Crewm8 CFO skill pack

The `SKILL.md` files in this directory, together with `SKILL_GRAPH.md` and
`GLOSSARY.md`, are imported verbatim from an upstream project. They are
third-party content, not Aerora-authored material.

| Field | Value |
|---|---|
| Upstream | https://github.com/gokulsvision/crewm8-cfo-skills |
| Commit | `c814ff97743e465d5b8470994d93ada12fc9921c` (branch `main`) |
| Retrieved | 2026-12-17 |
| Licence | MIT — Copyright (c) 2026 Gokul |
| Source paths | `skills/`, `SKILL_GRAPH.md`, `GLOSSARY.md` |
| Licence text | `licenses/third_party/crewm8-cfo-skills-LICENSE.txt` |

Individual skills also carry `author: Crewm8`, `maintainer: Gokul`, and
`license: MIT` in their own frontmatter, which is preserved.

## Skills (36 across 7 categories)

| Category | Count |
|---|---|
| `cash-treasury` | 5 |
| `cfo-orchestrator` | 1 |
| `financial-operations` | 6 |
| `financial-planning-analysis` | 6 |
| `fundraising-capital` | 6 |
| `reporting-compliance` | 6 |
| `strategic-advisory` | 6 |

The upstream directory structure is preserved so the dependency graph in
`SKILL_GRAPH.md` stays meaningful.

## Modifications

None. Files are byte-identical to upstream so they can be diffed against future
releases.

## Mandatory platform controls

These skills are **knowledge, not calculators**. The following controls are
enforced by `src/ai_engine/skills/registry.py` and must not be bypassed:

1. **Deterministic arithmetic only.** Every authoritative financial figure comes
   from `src/finance/`. An LLM must never compute a balance, burn rate, runway,
   cap-table position or dilution outcome that is then reported as fact.
2. **Restricted skills are inactive by default.** `payroll-processing` and
   `tax-compliance-management` are gated. They require the relevant legal and
   accounting configuration plus a professional review process before
   activation, and remain available as reference knowledge meanwhile.
3. **Actuals versus assumptions.** Forecast and scenario skills must label
   projected figures as projections and never present them as actuals.
4. **Review before external representation.** Any financial figure leaving the
   company — investor update, board report, data room document — requires human
   review.

## Demo data

No upstream sample or demo financial data has been imported. Nothing in this
directory represents Aerora's actual financial records.
