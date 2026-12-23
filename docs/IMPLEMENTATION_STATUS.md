# Implementation status

Updated 2026-12-23. Earlier work is described in
[history/STATUS_2026-12-20.md](history/STATUS_2026-12-20.md).

**The company platform is partly built.** Identity, approvals, B2B sales and the
ERPNext connection work end to end. Several modules in the specification have not
been started; they are listed below as such. Sections 1 to 5 of the
specification were not in the text received, so nothing here was checked against
them.

States used: **Verified** (existed before and still passes), **Incomplete**
(works in part), **New** (built and tested in this work), **External** (done by
ERPNext, exercised against a running instance), **Blocked**, **Not started**.

## Feature matrix

| § | Feature | State | Where | Tests | Limits |
|---|---|---|---|---|---|
| 5 | Fundraising rounds, investor pipeline, scoring | Verified | `src/investors`, `/api/fundraising` | `test_investor_pipeline`, `test_fundraising_api` | Meetings and diligence can be read but not created over the API |
| 5 | Investor outreach with approval and send-once | Verified | `src/outreach`, `src/integrations/gmail` | `test_outreach_sending`, `test_gmail_dispatch` | No message has been sent through a real Gmail account |
| 5 | Grant discovery and eligibility | Verified | `src/grants` | `test_grants` | No application drafting workflow or submission tracking |
| 6.1 | Segments, search, sourced leads | New | `src/sales/pipeline.py`, Sales › Segments | `test_sales` | Search needs a provider key; procurement portals are not integrated |
| 6.2 | Qualification, separate estimate and budget | New | `src/sales/pipeline.py` | `test_sales`, UI walkthrough | |
| 6.3 | Accounts, people, timeline, opportunities, forecast | New | `/api/sales`, Sales | `test_sales`, UI walkthrough | |
| 6.4 | Sales email sequences, basis, unsubscribe, suppression | New | `src/sales/outreach.py` | `test_sales` | Replies are logged by hand: reading the mailbox needs a wider Gmail permission. LinkedIn is a manual task list by design |
| 6.5 | Proposals and quotations with approval, PDF, versions | New | `src/sales/documents.py` | `test_sales`, UI walkthrough | No e-signature |
| 6.6 | Tenders, requirements, bid decision | New | `src/sales/tenders.py` | `test_sales` | Notices are entered or pasted; bids are submitted by a person |
| 7 | Double-entry ledger, invoices, payments, statements | External | ERPNext, `src/erp` | `test_erpnext_live` | GST is held in one unclassified account; sales invoices are refused until it is split |
| 7 | Management accounts, runway, round model | Verified | `src/finance` | `test_finance_*` | Not yet fed from ERPNext |
| 7 | GST/TDS configuration, bank feeds, budgets | Not started | | | Needs an accountant and a bank provider |
| 8 | Purchase order, receipt, bill, payment, each approved | External | Operations | `test_erpnext_live` | RFQ and quote comparison exist in ERPNext but are not connected or tested |
| 9 | Items, stock, projected quantity, shortages | External | `src/erp/handoff.py` | `test_erpnext_live` | Serial numbers, calibration and assets not configured |
| 10 | Customer project created from an order | External | `src/erp/handoff.py` | `test_erpnext_live` | |
| 10 | Tasks with evidence, deadlines, reminders | New | `src/core/work.py`, Inbox | `test_platform_core` | No Gantt, Kanban or critical path in the platform |
| 11 | Engineering change requests, revisions, test records | Not started | | | ERPNext refuses edits to a submitted BOM |
| 12 | BOM, work order, material consumption | External | Operations | `test_erpnext_live` | Quality inspection is approvable but was not tested |
| 13 | Customer support, warranty, service | Not started | | | |
| 14 | Marketing | Not started | | | |
| 15 | HR | Not started | | | |
| 16 | Compliance register: applicability, dates, evidence, professional review, reminders, handoff pack | New | `src/compliance`, Compliance | `test_compliance`, UI walkthrough | Holds no rules or dates until people enter them. Files are kept in the database, up to 15 MB each, and are not virus-scanned |
| 17 | Document extraction | Incomplete | `src/documents` | `test_document_and_crawler_adapters` | Docling is not installed |
| 17 | Document store and data room | Not started | | | Only a checklist audit exists |
| 18 | Links between lead, quotation, order and ERP records | New | `erp_links`, foreign keys | `test_sales`, `test_erpnext_live` | |
| 19 | Drafting agents, 70 skills, review | Verified | `src/ai_engine` | `test_agents_api`, `test_cfo_agent` | Never run against a real model |
| 19 | Agent registry and command centre | Not started | | | |
| 20 | Scheduled jobs | Verified | `src/scheduler` | `test_cli_and_startups` | |
| 20 | Configurable workflows, weekly company report | Not started | | | |
| 21 | Overview, inbox, approvals, search, role-based menus | New | `src/dashboard/frontend` | UI walkthrough, `test_ui_serving` | The calendar covers compliance dates only |
| 22–24 | Accounts, roles, sessions, audit, startup migrations | New | `src/core` | `test_platform_core` | No second factor or single sign-on |
| 24 | Customer and vendor portals | Not started | | | No portal role exists, so nobody outside has access |
| 27 | Reports from the ledger | External | Operations | `test_erpnext_live` | |
| 28 | Account import: preview, duplicates, undo | New | `/api/sales/imports` | `test_sales` | Accounts only. Financial CSV import exists on the command line |

## Verification on 2026-12-23

| Check | Result |
|---|---|
| Unit tests | 669 passed |
| Integration tests, PostgreSQL | 106 passed |
| ERPNext 16.64.0, running instance | 8 passed |
| Interface walkthrough in Chromium, including ERPNext | passed |
| Migrations: empty, adopted, concurrent, reversed | passed |
| Known vulnerabilities in dependencies | 1, ignored by name: Pillow `ImageMath`, no fix released, not used here |
| Static security scan, high severity | none |
| `mypy` | not run in this work; previously 271 errors, advisory in CI |

Not verified: real email delivery, a real language model, production deployment
of this version, load, and use by actual staff.

## Known limits

- A person with their own ERPNext login can submit documents there without the
  platform's approval. Until ERPNext roles are restricted, give submit rights
  only to the integration user.
- ERPNext report figures are floating point in transit. The ledger is
  ERPNext's; the platform displays its reports and calculates nothing from them.
- The shared API key still works until `ALLOW_SHARED_API_KEY=false`. It cannot
  approve anything that goes through the approval service.

## Backlog, in order

1. **Weekly company report** (§20 F). *Next task.* From the overview figures,
   the compliance register and ERPNext reports.
2. Feed approved ERPNext months into finance periods as drafts (§7).
3. Document store with access levels, then the investor data room (§17).
   Move compliance evidence into it.
4. Engineering change requests and test records (§11).
5. RFQ and quotation comparison, quality inspection, serial numbers (§8, 9, 12).
6. Grant application workflow, meeting and diligence entry (§5).
7. After-sales, HR, marketing (§13, 15, 14).
8. Agent registry and workflow screens (§19, 20, 26).
9. Second factor, then customer and vendor portals (§24).

## Decisions only the company can make

- **ERPNext hosting.** It needs about 4 GB of memory and does not fit on the
  present t3.medium, so a larger or second server has a monthly cost.
- **GST and TDS treatment**, from an accountant.
- **Compliance rules and dates**, from the CA, company secretary, lawyer and drone
  consultant. The register starts empty of them on purpose.
- **Gmail mailbox reading**, a wider permission than sending.
- **Release.** Nothing here has been deployed.
