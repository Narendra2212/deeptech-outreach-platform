# Implementation status

Updated 2026-12-25. Earlier work is described in
[history/STATUS_2026-12-20.md](history/STATUS_2026-12-20.md).

**Release 1 is fundraising, investor outreach, B2B sales and the shared CRM.** It is
built and tested with stand-ins for the outside world. It has **not** sent a real
email, searched with a paid provider, used a real language model or been used by
staff, so it is not yet proven in daily work. The rest of the company platform is
partly built and waits for a later release.

## Release 1, against its definition of done

*Tested* means automated tests on PostgreSQL drive the real API, and fail without
the feature. *Screen* means the browser walkthrough uses it. The five acceptance
workflows are in `tests/integration/test_acceptance.py`.

| # | Requirement | State | Evidence | What is still open |
|---|---|---|---|---|
| 1 | Investor discovery | Tested | Acceptance A, `test_fundraising`, `test_agents_run` | A search provider key. Until then investors are added or imported |
| 2 | Grant discovery | Tested, screen | Acceptance B, `test_grants`, `test_grant_eligibility` | Real funder pages change; each find must be checked. The list is never complete |
| 3 | Investor research and scoring | Tested, screen | Acceptance A, `test_automations`, `test_investor_research` | Facts are matched by words and stay unverified until a person agrees |
| 4 | Explained grant eligibility | Tested, screen | Acceptance B, `test_company_profile`, `test_grant_eligibility` | Needs the company's own facts with evidence |
| 5 | Personalised investor outreach | Tested, screen | Acceptance A, `test_fundraising`, `test_agents_run` | Better wording needs a model key |
| 6 | Sequences | Tested, screen | Acceptance A, C, D, `test_campaigns`, `test_sending` | |
| 7 | Gmail connection and sync | **Stand-in only** | `test_gmail_dispatch`, `test_campaigns`, `test_sending` | The owner's permission, then one supervised message to an own address |
| 8 | Replies found and classified | Tested | Acceptance A, C, `test_sending` | Rules, not a model. Anyone can correct a meaning |
| 9 | Follow-ups stop on reply or opt-out | Tested | Acceptance A, C, D, `test_campaigns` | Without `gmail.readonly`, replies are entered by hand |
| 10 | Investor history | Tested, screen | `test_fundraising`, `test_directory` | |
| 11 | Meetings and due diligence | Tested, screen | `test_meetings`, `test_fundraising` | Google Calendar tested with a stand-in |
| 12 | Funding commitments | Tested, screen | Acceptance E, `test_investor_pipeline` | |
| 13 | B2B discovery | Tested | Acceptance C, `test_leadgen` | A search provider key |
| 14 | Lead qualification | Tested, screen | Acceptance C, `test_sales` | |
| 15 | Customer outreach | Tested, screen | Acceptance C, D, `test_campaigns` | As 7 |
| 16 | Sales CRM connected | Tested, screen | Acceptance C, `test_sales`, `test_directory` | |
| 17 | Proposals and meetings | Tested, screen | Acceptance C, `test_sales`, `test_meetings` | No e-signature |
| 18 | Automation and approvals | Tested, screen | `test_automations`, `test_platform_core`, Acceptance D | Run once with a real worker and Redis, not in production |
| 19 | Dashboard from records | Tested, screen | Acceptance A, B, C, E | |
| 20 | Tests pass, documents match | Done | Below | |

Also in this release: 30 agents with their own tools, limits and run history
(`test_agents_run`); tags, own fields, saved lists, duplicates and export
(`test_directory`); erasing a person (`test_directory`).

By design there is no LinkedIn automation, open or click tracking, guessed
addresses, or sending without approval unless an approver switches it on.

States used: **Verified** (existed before and still passes), **Incomplete**
(works in part), **New** (built and tested in this work), **External** (done by
ERPNext, exercised against a running instance), **Blocked**, **Not started**.

## Whole platform

Section numbers are those of the earlier company-wide specification. Its sections 1
to 5 were not in the text received, so nothing here was checked against them.

| § | Feature | State | Where | Tests | Limits |
|---|---|---|---|---|---|
| 5 | Rounds, investors with sourced facts, scoring, introductions, meetings, diligence, commitments, received funds, analytics | New | `src/investors`, Fundraising | `test_fundraising`, `test_investor_pipeline`, UI walkthrough | Investor search needs a provider key |
| 5 | Investor messages: approval of the exact text, send once, Gmail drafts, replies | New | `src/investors/outreach.py`, `src/outreach` | `test_fundraising`, `test_outreach_sending`, `test_gmail_dispatch` | Tested against a stand-in mailbox. Drafts and automatic replies need wider Gmail permissions; without them replies are logged by hand |
| 5, 6.4 | Email campaigns to customers or investors: up to several timed messages, approval of every text, daily limits, working hours, stop on reply, bounce or opt-out, results up to orders and commitments | New | `src/outreach/campaigns.py`, Campaigns | `test_campaigns`, UI walkthrough | Same stand-in mailbox. No open or click tracking, by design |
| 5, 6.4 | AI campaigns: finds companies on the web, reads their own websites, writes each email, one person's approval where the rules allow it | New | `src/outreach/assistant.py`, Campaigns | `test_campaign_assistant`, `test_searching_model` | Tested with a stand-in model and mailbox. Not yet run with a real key |
| 5 | AI for fundraising and grants: finds investors and programmes on the web, reads their own pages, scores them with quoted reasons, writes investor emails, the round summary and grant applications, checks them, repeats at night if switched on | New | `src/funding`, Fundraising, Grants | `test_funding_ai`, browser walkthrough with stand-ins | Tested with a stand-in model, websites and mailbox. Not yet run with a real key. Never submits an application |
| 5 | Grants: discovery, eligibility, application, checklist with evidence, budget, approval, submission, questions, award, milestones, instalments, spending | New | `src/grants`, Grants | `test_grants`, UI walkthrough | A person submits on the funder's portal. Spending is entered with its invoice number, not read from ERPNext |
| 6.1 | Segments, search, sourced leads, reading a company's website for published addresses, tender and vendor pages | New | `src/sales`, Sales › Segments | `test_leadgen`, `test_sales`, UI walkthrough | Search needs a provider key. Names are never worked out from an address. Procurement portals are not integrated |
| 6.2 | Qualification, separate estimate and budget | New | `src/sales/pipeline.py` | `test_sales`, UI walkthrough | |
| 6.3 | Accounts, people, timeline, opportunities, forecast | New | `/api/sales`, Sales | `test_sales`, UI walkthrough | |
| 6.4 | Single sales messages, basis, unsubscribe, do-not-contact list | New | `src/sales/outreach.py` | `test_sales`, `test_campaigns` | LinkedIn is a manual task list by design |
| 6.5 | Proposals and quotations with approval, PDF, versions | New | `src/sales/documents.py` | `test_sales`, UI walkthrough | No e-signature |
| 6.6 | Tenders, requirements, bid decision | New | `src/sales/tenders.py` | `test_sales` | Notices are entered or pasted; bids are submitted by a person |
| 7 | Double-entry ledger, invoices, payments, statements | External | ERPNext, `src/erp` | `test_erpnext_live` | GST is held in one unclassified account; sales invoices are refused until it is split |
| 7 | Management accounts, runway, round model | Verified | `src/finance` | `test_finance_*` | Not yet fed from ERPNext |
| 7 | Budgets by prototype, purchase requests, bills, payments made, planned against actual, live runway | New | `src/spending`, Spending & budgets | `test_spending`, `test_spending_outlook`, UI walkthrough | Management figures, not accounts. Balances and payments are typed in. Not passed on to ERPNext; the accountant gets a spreadsheet |
| 7 | Bank statements from CSV or Excel, matching to payments and receipts, rules, cash balance | New | `src/banking`, Banking | `test_banking`, `test_bank_statements`, UI walkthrough | It pays nobody. Tested with made-up statements in the layouts of common banks |
| 7 | Bank feed from RazorpayX, read only | New | `src/banking/feeds.py` | `test_banking` | **Stand-in only**: never run against the live service. Needs the company's key |
| 7 | GST and TDS: rates, tax on each bill, GSTR-2B comparison, customer invoices, challans, monthly papers closed by the accountant | New | `src/tax`, GST & TDS | `test_tax`, `test_tax_rules`, UI walkthrough | Working papers, not returns. Nothing is filed. It holds no rate until one is entered with its source and confirmed by a second person. The GSTR-2B reader was **not tried on a real portal file** |
| 8 | Purchase order, receipt, bill, payment, each approved | External | Operations | `test_erpnext_live` | RFQ and quote comparison exist in ERPNext but are not connected or tested |
| 9 | Items, stock, projected quantity, shortages | External | `src/erp/handoff.py` | `test_erpnext_live` | Serial numbers, calibration and assets not configured |
| 10 | Customer project created from an order | External | `src/erp/handoff.py` | `test_erpnext_live` | |
| 10 | Tasks with evidence, deadlines, reminders | New | `src/core/work.py`, Inbox | `test_platform_core` | |
| 10 | Task planner: assignment to people and teams, by skill and room, list, board, calendar, workload, repeats, parts, order, checklist, files, hours, comments, checking | New | `src/tasks`, Task planner | `test_tasks`, UI walkthrough | Assignment is by rules, not a language model. Hours are estimates people type in. No phone app |
| 10 | Time line and work plan from hours, order and days away | New | `src/tasks/timeline.py`, `planner.py` | `test_tasks`, `test_task_dates`, UI walkthrough | It proposes; a person takes the dates over. Weekends are free; public holidays must be entered as days away |
| 10 | Projects of any kind: people, milestones, order, cost, accepted proof, links to grants and investor updates | New | `src/projects`, Projects | `test_projects`, `test_schedule`, UI walkthrough | Ready plans, and a forecast of the finish and what decides it. Dates move only when a person agrees |
| 11 | Engineering change requests, revisions, test records | Not started | | | ERPNext refuses edits to a submitted BOM |
| 12 | BOM, work order, material consumption | External | Operations | `test_erpnext_live` | Quality inspection is approvable but was not tested |
| 13 | Customer support, warranty, service | Not started | | | |
| 14 | Content: one brief to posts, articles, carousels and video scripts for 12 platforms; wording checks; approval of the exact text; plans, calendar and results | New | `src/marketing`, Marketing | `test_marketing`, `test_marketing_content`, UI walkthrough | Ported from VyomQuant Growth OS. A person publishes and types in the figures: nothing is posted to or read from a social platform. Videos are scripts, not films. Never run against a real language model |
| 14 | Social posting, rendered video, website, events, partners, advertising | Not started | | | Posting needs each platform's developer approval; video needs a second server |
| 15 | HR | Not started | | | |
| 16 | Compliance register: applicability, dates, evidence, professional review, reminders, handoff pack | New | `src/compliance`, Compliance | `test_compliance`, UI walkthrough | Holds no rules or dates until people enter them. Files are kept in the database, up to 15 MB each, and are not virus-scanned |
| 17 | Document extraction | Incomplete | `src/documents` | `test_document_and_crawler_adapters` | Docling is not installed |
| 17 | Investor data room: clearance, links for one named person, expiry, visit log | New | `src/investors`, Fundraising › Data room | `test_fundraising`, UI walkthrough | Kept in the database, up to 15 MB each, not virus-scanned or watermarked |
| 17 | Company documents: versions, named readers, approval to sign, expiry reminders, opening log | New | `src/documents`, Company documents | `test_documents`, UI walkthrough | No e-signature, text search inside files or virus scan. Up to 15 MB each, in the database. Compliance evidence is still kept separately |
| 18 | Links between lead, quotation, order and ERP records | New | `erp_links`, foreign keys | `test_sales`, `test_erpnext_live` | |
| 19 | Drafting agents, 70 skills, review | Verified | `src/ai_engine` | `test_agents_api`, `test_cfo_agent` | Never run against a real model |
| 19 | Agent registry: inputs, tools, sources, cost, retries, time limit, review | New | `src/agents`, AI agents | `test_agents_run`, UI walkthrough | Fundraising, sales, marketing and CRM only |
| 20 | Scheduled jobs: history, rehearsal, retries, problems, switching off, schedule | New | `src/automation`, Automation centre | `test_automations`, UI walkthrough | |
| 20 | Weekly company report: seventeen parts by role, compared with the week before, comments, review | New | `src/reports`, Weekly report | `test_weekly_report`, `test_erpnext_live`, UI walkthrough | Engineering changes, warranty and HR are named as missing until those modules exist. No separate project report |
| 20 | Workflow rules: 29 ready recipes across all modules, and rules of one's own | New | `src/workflows`, Automation centre | `test_workflows`, UI walkthrough | A rule creates tasks and tells people. It cannot send, pay, sign, file or approve. All are off until switched on |
| 20 | Prepared papers: investor update, use of grant money, monthly money, sales, marketing and project reviews, data room check, compliance calendar | New | `src/prepared`, Prepared papers | `test_ahead_of_time`, UI walkthrough | From records only, with gaps left visible. A person finishes and uses them |
| 20 | Notices: budget nearly used, short runway, missing monthly bill, grant that may suit, waiting decisions, meetings without outcome, morning brief | New | `src/crm/watch.py` | `test_ahead_of_time` | Inside the application only |
| 20 | Reading bills, document dates and meeting notes to fill in forms | New | `src/utils/reading.py` | `test_reading`, `test_ahead_of_time`, UI walkthrough | Plain patterns on text PDFs. Scans are not read. Never tried on the company's own bills |
| 21 | Overview, next actions, approvals, search, role-based menus | New | `src/dashboard/frontend` | UI walkthrough, `test_ui_serving` | The calendar covers compliance dates only |
| 22–24 | Accounts, roles, sessions, audit, startup migrations | New | `src/core` | `test_platform_core` | No single sign-on |
| 22 | Invitations, sign-up with confirmed email and an administrator's yes, password reset, second step, own sessions, sign-in rules and notes | New | `src/core/accounts.py`, My account, Admin | `test_accounts`, UI walkthrough | Mail needs Gmail and `PUBLIC_BASE_URL`; without them an administrator hands over links. **No real mail was sent.** No passkeys |
| 22 | Teams, access by person or team with end date, requests, matrix, hand-over, reminders | New | `src/core/access.py`, Teams, Admin | `test_access`, UI walkthrough | No custom roles; reviews remind and never remove |
| 14 | Content studio: news, posts, carousels, videos, articles, review, schedules, posting to social accounts | New, **stand-ins only** | `src/content_studio`, `/admin/*` | `tests/content_studio`, `test_content_studio` | Needs an xAI key and the company's own app at each platform |
| 24 | Customer and vendor portals | Not started | | | No portal role exists, so nobody outside has access |
| 27 | Reports from the ledger | External | Operations | `test_erpnext_live` | |
| 28 | Account import: preview, duplicates, undo | New | `/api/sales/imports` | `test_sales` | Accounts only. Financial CSV import exists on the command line |

## Verification on 2026-12-25

| Check | Result |
|---|---|
| Unit tests | 817 passed |
| Integration tests, PostgreSQL, acceptance A to E included | 388 passed |
| Content studio tests | 2245 run, all passed; two that draw real video were run with HyperFrames installed, one needs a paid service |
| ERPNext 16.64.0, running instance | 8 passed; not repeated since Marketing and later modules were added |
| Interface walkthrough in Chromium | passed |
| Migrations: empty, adopted, concurrent, reversed | passed |
| Known vulnerabilities in dependencies | 1, ignored by name: Pillow `ImageMath`, no fix released, not used here |
| Static security scan, high severity | none |
| `mypy` | not run in this work; previously 271 errors, advisory in CI |

Not verified: real email delivery or mailbox reading, a real search provider, a real language model, production deployment
of this version, load, and use by actual staff.

## Known limits

- A person with their own ERPNext login can submit documents there without the
  platform's approval. Until ERPNext roles are restricted, give submit rights
  only to the integration user.
- ERPNext report figures are floating point in transit. The ledger is
  ERPNext's; the platform displays its reports and calculates nothing from them.
- The content studio has not been used with a real language model, voice, news feed or social
  account. Tests use stand-ins. Its default news feeds and the Hindi voice are unconfirmed.
- Drawing a video needs about 650 MB of memory and most of the worker for some minutes. This
  has not been measured on the server.
- On 2026-12-25 the website's container was found using 542 MB of its own memory and touching
  its 768 MB limit. The cause was a machine-learning model that lead ranking loaded and never
  used. It and its libraries (PyTorch, transformers, scikit-learn) are removed; the website
  starts at about 250 MB, measured outside the server. `test_startup_weight.py` guards it.

## Next for release 1

1. Connect the owner's Gmail and send one supervised message to an own address, reply
   to it, and see the sequence stop. **Next task**, and it needs the owner.
2. Load the company facts and attach their evidence.
3. Add a search provider key and run one search on each side.
4. Set up the content studio: xAI key, public address, platform accounts, news feeds
   ([ADMIN_GUIDE.md](ADMIN_GUIDE.md#content-studio)).

## Backlog for later releases, in order

1. **Feed closed ERPNext months into finance periods as drafts** (§7).
   Burn and runway, also in the weekly report, use these once approved.
2. Keep compliance evidence and data-room files in the company documents (§17).
3. Engineering change requests and test records (§11) belong to the separate
   engineering software and are not planned here.
4. RFQ and quotation comparison, quality inspection, serial numbers (§8, 9, 12).
5. After-sales, HR (§13, 15).
6. Customer and vendor portals (§24).

## Decisions only the company can make

- **ERPNext hosting.** It needs about 4 GB of memory and does not fit on the
  present t3.medium, so a larger or second server has a monthly cost.
- **GST and TDS rates and treatment**, entered with their official source and confirmed by
  the accountant. The platform decides none of it.
- **Bank feed.** Statements work without one. RazorpayX needs its key and account number.
- **Compliance rules and dates**, from the CA, company secretary, lawyer and drone
  consultant. The register starts empty of them on purpose.
- **Google permissions.** `gmail.send` sends. `gmail.compose` adds drafts,
  `gmail.readonly` reads replies, and `calendar.freebusy` and `calendar.events` add
  the calendar. All are wider than sending alone.
- **A search provider key**, and whether to search every night. It may be charged per search.
- **Technology readiness level and verified product claims.** Grant drafts leave them
  blank until recorded.
- **Opening cash**: the cash held before the first recorded month. The weekly report
  leaves runway out until `OPENING_CASH` is set.
- **Approval with one founder.** Nobody approves their own request unless a rule in
  Admin › Approvals allows it.
- **Release.** Release 1 is on the server since 2026-12-23. Merging to `main` deploys.
  HTTPS, nightly backups and the founder's account are in place since 2026-12-24, and the
  shared key is off.
