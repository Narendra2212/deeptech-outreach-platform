# Reuse decisions

Licences were read from each repository on 2026-12-22 at the commit shown.
Components adopted earlier are in [upstream/](upstream/UPSTREAM_COMPONENTS.md).

| Project | Commit | Licence | Decision |
|---|---|---|---|
| ERPNext | `1b8efb12d1` | GPL-3.0 | **Used**, unmodified, as a separate service (image v16.64.0) |
| Frappe Framework | `433f8f9057` | MIT | Used as part of ERPNext |
| India Compliance | `96f728a246` | GPL-3.0 | Candidate for GST, inside ERPNext, once an accountant sets the rules |
| Frappe HR | `d6a884eb24` | GPL-3.0 | Candidate if payroll is wanted |
| Docling | `090c784658` | MIT | Adapter exists; library not installed |
| Paperless-ngx | `af44a00277` | GPL-3.0 | Candidate document store, as a service |
| Superset | `eb127ab94c` | Apache-2.0 | Not needed yet; ERPNext reports cover it |
| Odoo Community | `6e81340f00` | LGPL-3.0, Enterprise separate | No: a second ledger |
| Dolibarr | `bc6e3254bc` | GPL-3.0 | No: a second ledger |
| GnuCash | `6301106e3a` | GPL-2.0 or later | No: single user, second ledger |
| Akaunting | `3ca1adde33` | Business Source Licence | No: not open source, limits users and invoices |
| Frappe CRM | `740da683aa` | AGPL-3.0 | No: sales shares approvals and send safety with fundraising |
| Twenty | `78cb60459e` | AGPL-3.0 with Enterprise files | No: a second CRM |
| OpenProject | `691481b9c2` | GPL-3.0 | No: ERPNext projects are linked to orders |
| Plane | `2707a6bb43` | AGPL-3.0 | No: as above |
| Taiga | `105f952885` | MPL-2.0 | No: as above |
| Leantime | `d4c3e24904` | AGPL-3.0 | No: as above |
| Focalboard | `a84bbb65e3` | AGPL or commercial source | No: no commits since June 2025 |
| n8n | `0240373f1e` | Sustainable Use Licence | No: not open source, second job system |
| Activepieces | `0ab0b9b60c` | MIT, `ee` commercial | No: second job system |
| Windmill | `dd4337e843` | AGPL, Apache and proprietary | No: second job system |
| Metabase | `67d93c9c95` | AGPL, `enterprise` commercial | No: Superset is the better licence if needed |
| Papermark | `ed19717ec0` | AGPL, `ee` commercial | No: the data room needs platform permissions |
| OrangeHRM | `230e9cfbe3` | GPL-3.0 | No: Frappe HR shares ERPNext's data |

## Fundraising, sales and outreach, checked 2026-12-23

What each need was measured against, and what the platform uses. Licences were
read from the repository at the commit shown.

| Need | Project | Commit | Licence | Decision |
|---|---|---|---|---|
| CRM | Twenty | `e5a165a611` | AGPL-3.0, some files commercial | No: a second CRM and database |
| CRM | EspoCRM | `f79a8cc00b` | AGPL-3.0 | No: as above |
| CRM | SuiteCRM | `2da3c4684c` | AGPL-3.0 | No: as above |
| CRM | Frappe CRM | `740da683aa` | AGPL-3.0 | No: as above |
| CRM | erxes | `3e6b467477` | AGPL-3.0 by its README, with enterprise-only parts; no licence file at the root | No |
| CRM, pipeline | Atomic CRM | `06572fa83c` | MIT | No code taken: a React and Supabase application. The licence would allow it later |
| CRM | Krayin | `d8f5615021` | MIT | No: PHP and MySQL |
| CRM | Django-CRM | `4bb955c4c0` | MIT | No: Django with its own accounts and database |
| CRM platform | Corteza | `be30823831` | Apache-2.0 | No: a second platform |
| Email campaigns | Mautic | `b0e64389e5` | GPL-3.0 | No: bulk marketing; approval of each text cannot be enforced |
| Email campaigns | listmonk | `1c53af7370` | AGPL-3.0 | No: newsletters, not letters to one person |
| Email campaigns | BillionMail | `fc36c76c05` | AGPL-3.0 | No: runs its own mail server for bulk mail |
| Email sequences | Dittofeed | `91277939a9` | MIT | No: needs ClickHouse and Temporal |
| Email sequences | Plunk | `357ffd5770` | AGPL-3.0 | No |
| Email sequences | OpenOutreach | `fe956a7c20` | Apache-2.0 | No code taken: a command-line tool with its own contact store. Approval of each text would have to be added |
| Email sequences | Email-automation | `05f55f849f` | AGPL-3.0 with extra clauses | No |
| Reply sync | Nylas sync engine | `50698996ae` | AGPL-3.0 | No: the Gmail API is used directly |
| Email check | python-email-validator | `47b3a303b7` | Unlicense | **Used**, as a dependency |
| Email check | check-if-email-exists | `f971568195` | Stated as MIT | No: probes other people's mail servers |
| Email check | AfterShip email-verifier | `11082a2b6b` | MIT | No: Go; same probing |
| Scheduling | Cal.com | `ae027bb70e` | MIT | Candidate for a public booking page. Google Calendar covers what is needed now |
| Workflow | n8n | `6e95b37b7a` | Sustainable Use Licence | No: not open source, second job system |
| Workflow | Activepieces | `2adc155ace` | MIT, `ee` commercial | No: second job system |
| Business intelligence | Superset | `7671804447` | Apache-2.0 | Candidate, not needed yet |
| Business intelligence | Metabase | `4b6788247e` | AGPL-3.0, `enterprise` commercial | No |
| Enrichment | None suitable | | | Published pages are read by the platform itself, with the page kept as source |
| Marketing content | VyomQuant Growth OS | `acd6dd6d7d` | No licence file; the owner's own code, used at their request | **Ported**: brief to separate outputs, platform rules, wording gate, slide drawing, tagged links. Not taken: its database layer, trading rules, video worker and direct posting |

Why no CRM was taken: approvals bound to the exact text, one do-not-contact list,
the send record that prevents a second email, and the audit trail all have to cover
investors and customers together. A second CRM would hold a second copy of people
outside those rules.

The content studio (`src/content_studio`, `desktop_agent`, `tests/content_studio`) is the
owner's VyomQuant Growth OS application at commit `2b03205`, brought over whole: its screens,
database tables (in their own `content_studio` schema), job list and platform connections.
Its subject matter was rewritten for this company. Sign-in, access and key storage are this
platform's. Its CRM and email parts were left out, so there is still one CRM.

The image also installs, without copying, HyperFrames (Apache-2.0) and GSAP. GSAP is free to
use under its own "no charge" licence, which is not an open-source licence: it may not be used
in a tool that competes with Webflow's animation builder. The company should read it once:
https://gsap.com/standard-license.

Apart from the marketing content and the studio, no source from a project in this file was
copied into this repository. Code that
was adopted is listed in [upstream/UPSTREAM_COMPONENTS.md](upstream/UPSTREAM_COMPONENTS.md).

## AI research for investors and grants, checked 2026-12-25

| Project | Commit | Licence | Decision |
|---|---|---|---|
| [grant-writer-agent](https://github.com/darylalim/grant-writer-agent) | `b31f87d08e` | MIT | **Adapted**: verdicts in words with the arithmetic in code, quotations traced to the page, section guidance, reviewer levels. In `src/funding` |
| [gpt-researcher](https://github.com/assafelovic/gpt-researcher) | `972de01cdb` | Apache-2.0 | Pattern only: several planned searches, then reading each page. No code copied |
| [trafilatura](https://github.com/adbar/trafilatura) | package 2.x | Apache-2.0 | **Used**, as a dependency, to take the main text from a funder's page |
| [vcfind](https://github.com/hirodefi/vcfind) | — | MIT | No: the repository holds a description of a hosted service, no code. Its terms forbid copying the list |
| [grant-capture-agent](https://github.com/kb2326/grant-capture-agent) | — | None stated | No: without a licence nothing may be copied |
| [grant-finder-agent](https://github.com/Zyphron01/grant-finder-agent) | — | None stated | No: as above |
| [crawl4ai](https://github.com/unclecode/crawl4ai) | — | Apache-2.0 | Optional adapter exists already; needs a browser on the server |
| [open_deep_research](https://github.com/langchain-ai/open_deep_research) | — | MIT | No: archived, and it needs its own agent service |
