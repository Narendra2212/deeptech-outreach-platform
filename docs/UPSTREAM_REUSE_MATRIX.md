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

No source from any project in this table was copied into this repository.
