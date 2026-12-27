# Attribution — VC Fundraising Skill pack

The `SKILL.md` files and `schemas/` in this directory are imported verbatim from
an upstream project. They are third-party content, not Aerora-authored material.

| Field | Value |
|---|---|
| Upstream | https://github.com/Overdrive-Consulting/vc-fundraising-skill |
| Commit | `04c377235dc3adecaa38d861ec9127854c314602` (branch `main`) |
| Retrieved | 2026-12-17 |
| Licence | MIT — Copyright (c) 2026 Overdrive |
| Source paths | `.claude/skills/`, `schemas/` |
| Licence text | `licenses/third_party/vc-fundraising-skill-LICENSE.txt` |

## Skills (8)

The six named in the engineering brief — `clarify-thesis`, `find-vcs`,
`map-investors`, `enrich-vc-contacts`, `score-vc-fit`, `draft-investor-outreach`
— plus `export-csv` and `reset`.

## Schemas (6)

`company_profile`, `fund_candidates`, `fund_match`, `investor_contact`,
`investor_list`, `final_output`.

## Modifications

None to the imported files. Adaptation happens in Python:

| Upstream concept | Platform implementation |
|---|---|
| `company_profile.schema.json` | `src/investors/research/profiles.py::CompanyProfile` |
| `fund_candidates.schema.json` | `src/investors/research/profiles.py::FundCandidate` |
| `investor_contact.schema.json` | `src/investors/enrichment/contacts.py::EnrichedContact` |
| `fund_match` scoring breakdown | `src/investors/scoring.py` |
| `find-vcs` workflow | `src/investors/research/discovery.py` |

## Platform deviations from upstream guidance

**Apify and Exa are not required.** Upstream reaches for both. Discovery here
runs on the platform's existing `SearchEngineManager` (Google CSE, Bing, SerpAPI,
DuckDuckGo). Apify and Exa can be added later as optional adapters behind the
`SearchProvider` protocol; nothing in `discovery.py` assumes them.

**Stage vocabulary differs.** The upstream schema uses `pre-seed` / `series-a`;
our `InvestmentStage` enum uses underscores. Translation happens at the
serialisation boundary only.

**Contact provenance is enforced, not just recorded.** Upstream's `source_type`
(`public` / `probabilistic` / `not_found`) and `contact_tier` (`confirmed` /
`inferred` / `not_found`) are preserved exactly, and
`EnrichedContact.may_contact()` refuses inferred addresses unless inference is
explicitly permitted. A pattern-guessed address cannot become a send by default.

**Enrichment consumes already-retrieved pages.** Nothing here fetches a site
directly. Page text comes from the platform's crawler, which applies its own
robots and terms controls.

**PostgreSQL holds state.** Upstream writes JSON artefacts to a project folder.
Those shapes are reproduced as typed records; the database remains
authoritative.
