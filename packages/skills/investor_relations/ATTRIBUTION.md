# Attribution — IR Kit prompt playbooks

The `SKILL.md` bodies in this directory are imported from an upstream project.
They are third-party content, not Aerora-authored material.

| Field | Value |
|---|---|
| Upstream | https://github.com/howieyoung/ir-kit |
| Commit | `5f1c0b93c29c5171be9de9ae6fef97d9ac2edddf` (branch `main`) |
| Retrieved | 2026-12-17 |
| Licence | MIT — Copyright (c) 2026 Howie Young |
| Source path | `prompts/` |
| Licence text | `licenses/third_party/ir-kit-LICENSE.txt` |

## Skills (11)

`board-meeting`, `data-room-audit`, `draft-update`, `investor-sourcing`,
`meeting-prep`, `monthly-close`, `onboard`, `round-kickoff`, `safe-signed`,
`schedule-updates`, `shareholder-meeting`.

`prompts/README.md` was not imported; it documents the upstream CLI rather than
describing a workflow.

## Modifications

Prompt bodies are copied unchanged. YAML frontmatter was **added** — upstream
ships these as bare Markdown, and the registry requires a name and description.
Descriptions were written locally so each skill routes on the phrasing a founder
would actually use. The import is reproducible via
`scripts/import_ir_prompts.py`.

## Platform deviations from upstream guidance

These playbooks assume IR Kit's own layout: a JSON data directory, an
`ir-workspace/` folder and a `./bin/ir.js` CLI. None of that exists here.

| Upstream instruction | Platform equivalent |
|---|---|
| `./bin/ir.js close-month` | `src/finance/reporting.py::close_month` |
| `./bin/ir.js status` | `GET /api/finance/metrics` |
| Audit against `playbooks.en.js` checklists | `src/finance/reporting.py::audit_data_room`, with the tier-1/tier-2 items ported as data |
| Compare `data/captable.json` | Cap table in PostgreSQL; mismatches reported as inconsistencies |
| Write `ir-workspace/.../AUDIT-[date].md` | `DataRoomAudit.punch_list()` returned inline |
| `data/financials.json` | `financial_periods` table |

The `InvestorRelationsAgent` system prompt states that no file is written and
that output is returned inline, so an agent does not claim an artefact exists
on disk.

## Controls carried over from upstream

Three upstream rules are implemented in `src/finance/reporting.py` rather than
left as prose, because each prevents a specific failure in front of investors:

1. **Real data only.** A metric row appears only where the month has that
   figure. Upstream: "no placeholder dashes, no ad-hoc row debates".
2. **Prospect-safe variant.** Burn is disclosed; cash and runway are not.
   Upstream's `includeCash: false` set.
3. **Gaps stay visibly open.** The data-room audit never invents a placeholder
   document.

Also preserved: the monthly close reports unset fields rather than treating
them as zero ("Missing values stay unset, never invented"), and flags
month-on-month movement at the 20% threshold upstream uses.

## Demo data

No upstream demo financial data was imported. Nothing here represents Aerora's
actual financial records.
