# Implementation status

Updated 2026-12-23. Earlier work is described in
[history/STATUS_2026-12-20.md](history/STATUS_2026-12-20.md).

**The company platform is partly built.** Identity, approvals, fundraising, email
campaigns, grants, B2B sales and the ERPNext connection work end to end. Several modules in the specification have not
been started; they are listed below as such. Sections 1 to 5 of the
specification were not in the text received, so nothing here was checked against
them.

States used: **Verified** (existed before and still passes), **Incomplete**
(works in part), **New** (built and tested in this work), **External** (done by
ERPNext, exercised against a running instance), **Blocked**, **Not started**.

## Feature matrix

| § | Feature | State | Where | Tests | Limits |
|---|---|---|---|---|---|
| 5 | Rounds, investors with sourced facts, scoring, introductions, meetings, diligence, commitments, received funds, analytics | New | `src/investors`, Fundraising | `test_fundraising`, `test_investor_pipeline`, UI walkthrough | Investor search needs a provider key |
| 5 | Investor messages: approval of the exact text, send once, Gmail drafts, replies | New | `src/investors/outreach.py`, `src/outreach` | `test_fundraising`, `test_outreach_sending`, `test_gmail_dispatch` | Tested against a stand-in mailbox. Drafts and automatic replies need wider Gmail permissions; without them replies are logged by hand |
| 5, 6.4 | Email campaigns to customers or investors: up to several timed messages, approval of every text, daily limits, working hours, stop on reply, bounce or opt-out, results up to orders and commitments | New | `src/outreach/campaigns.py`, Campaigns | `test_campaigns`, UI walkthrough | Same stand-in mailbox. No open or click tracking, by design |
| 5 | Grants: discovery, eligibility, application, checklist with evidence, budget, approval, submission, questions, award, milestones, instalments, spending | New | `src/grants`, Grants | `test_grants`, UI walkthrough | A person submits on the funder's portal. Spending is entered with its invoice number, not read from ERPNext |
| 6.1 | Segments, search, sourced leads, reading a company's website for published addresses, tender and vendor pages | New | `src/sales`, Sales › Segments | `test_leadgen`, `test_sales`, UI walkthrough | Search needs a provider key. Names are never worked out from an address. Procurement portals are not integrated |
| 6.2 | Qualification, separate estimate and budget | New | `src/sales/pipeline.py` | `test_sales`, UI walkthrough | |
| 6.3 | Accounts, people, timeline, opportunities, forecast | New | `/api/sales`, Sales | `test_sales`, UI walkthrough | |
| 6.4 | Single sales messages, basis, unsubscribe, do-not-contact list | New | `src/sales/outreach.py` | `test_sales`, `test_campaigns` | LinkedIn is a manual task list by design |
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
| 17 | Investor data room: clearance, links for one named person, expiry, visit log | New | `src/investors`, Fundraising › Data room | `test_fundraising`, UI walkthrough | Kept in the database, up to 15 MB each, not virus-scanned or watermarked |
| 17 | General document store | Not started | | | |
| 18 | Links between lead, quotation, order and ERP records | New | `erp_links`, foreign keys | `test_sales`, `test_erpnext_live` | |
| 19 | Drafting agents, 70 skills, review | Verified | `src/ai_engine` | `test_agents_api`, `test_cfo_agent` | Never run against a real model |
| 19 | Agent registry and command centre | Not started | | | |
| 20 | Scheduled jobs | Verified | `src/scheduler` | `test_cli_and_startups` | |
| 20 | Weekly company report: thirteen parts by role, compared with the week before, comments, review | New | `src/reports`, Weekly report | `test_weekly_report`, `test_erpnext_live`, UI walkthrough | Engineering changes, warranty and HR are named as missing until those modules exist. No separate project report |
| 20 | Configurable workflows | Not started | | | |
| 21 | Overview, inbox, approvals, search, role-based menus | New | `src/dashboard/frontend` | UI walkthrough, `test_ui_serving` | The calendar covers compliance dates only |
| 22–24 | Accounts, roles, sessions, audit, startup migrations | New | `src/core` | `test_platform_core` | No second factor or single sign-on |
| 24 | Customer and vendor portals | Not started | | | No portal role exists, so nobody outside has access |
| 27 | Reports from the ledger | External | Operations | `test_erpnext_live` | |
| 28 | Account import: preview, duplicates, undo | New | `/api/sales/imports` | `test_sales` | Accounts only. Financial CSV import exists on the command line |

## Verification on 2026-12-23

| Check | Result |
|---|---|
| Unit tests | 644 passed |
| Integration tests, PostgreSQL | 177 passed |
| ERPNext 16.64.0, running instance | 8 passed |
| Interface walkthrough in Chromium, including ERPNext | passed |
| Migrations: empty, adopted, concurrent, reversed | passed |
| Known vulnerabilities in dependencies | 1, ignored by name: Pillow `ImageMath`, no fix released, not used here |
| Static security scan, high severity | none |
| `mypy` | not run in this work; previously 271 errors, advisory in CI |

Fewer unit tests than before: the old fundraising API tests ran on SQLite and were
replaced by integration tests on PostgreSQL.

Not verified: real email delivery or mailbox reading, a real search provider, a real language model, production deployment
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

1. **Feed closed ERPNext months into finance periods as drafts** (§7). *Next task.*
   Burn and runway, also in the weekly report, use these once approved.
2. General document store with access levels (§17). Move compliance evidence and
   data-room files into it.
3. Engineering change requests and test records (§11).
4. RFQ and quotation comparison, quality inspection, serial numbers (§8, 9, 12).
5. After-sales, HR, marketing (§13, 15, 14).
6. Agent registry and workflow screens (§19, 20, 26).
7. Second factor, then customer and vendor portals (§24).

## Decisions only the company can make

- **ERPNext hosting.** It needs about 4 GB of memory and does not fit on the
  present t3.medium, so a larger or second server has a monthly cost.
- **GST and TDS treatment**, from an accountant.
- **Compliance rules and dates**, from the CA, company secretary, lawyer and drone
  consultant. The register starts empty of them on purpose.
- **Gmail permissions.** `gmail.send` sends. `gmail.compose` adds drafts and
  `gmail.readonly` adds automatic replies; both are wider.
- **A search provider key**, and whether to search every night. It may be charged per search.
- **Technology readiness level and verified product claims.** Grant drafts leave them
  blank until recorded.
- **Opening cash**: the cash held before the first recorded month. The weekly report
  leaves runway out until `OPENING_CASH` is set.
- **Release.** Nothing here has been deployed.
