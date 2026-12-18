# Attribution — Fundraising OS skill pack

The `SKILL.md` files in this directory are imported verbatim from an upstream
project. They are third-party content, not Aerora-authored material.

| Field | Value |
|---|---|
| Upstream | https://github.com/Kalibrio/fundraising-os |
| Commit | `5a17f8f038fbf69ca24fa88ddcfba48fe03c81b9` (branch `master`) |
| Retrieved | 2026-12-17 |
| Licence | MIT — Copyright (c) 2026 Ludovic Bodin |
| Source path | `skills/` |
| Licence text | `licenses/third_party/fundraising-os-LICENSE.txt` |

## Skills (15)

`raise-decision`, `raise-context`, `fundraising-plan`, `investor-list`,
`warm-intro-map`, `deck`, `financial-projection`, `pitch-rehearsal`,
`investor-brief`, `outreach`, `pipeline`, `data-room`, `investor-comms`,
`pace`, `closing`.

## Modifications

None. Files are byte-identical to upstream so they can be diffed against future
releases. Adaptation to this platform happens in
`src/ai_engine/skills/registry.py`, not by editing skill text.

## Platform deviations from upstream guidance

These skills were written for a file-based workflow where artifacts such as
`raise-context.md` and `investor-list.md` live in a project folder. In this
platform:

- **PostgreSQL is authoritative.** Skill outputs become database records and API
  responses. Markdown artifacts may be produced as downloadable deliverables,
  but they are never the source of truth for pipeline state.
- **Financial figures come from `src/finance/`.** Where a skill reasons about
  burn, runway, dilution or cap-table maths, the numbers must be computed by the
  deterministic engine and passed in. The agent does not calculate them.
- **No outreach is sent without human approval**, regardless of what the
  `outreach` skill describes.
