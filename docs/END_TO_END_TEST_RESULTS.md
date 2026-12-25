# End-to-end test results

Run on 2026-12-24 in a development container: Python 3.11, PostgreSQL, Chromium.
The ERPNext 16.64.0 rows are from 2026-12-23 and were not repeated. No test sent mail, called a language model or touched production.

## Release 1 acceptance

All with invented people, stand-in websites, search and mailbox: `test_acceptance.py`.

| Workflow | Result |
|---|---|
| A. Investor: discover, research, score, write, approve, send, reply, stop, task, meeting, figures | Pass |
| B. Grant: read page, amount, eligibility, checklist, draft, approval, submission recorded, outcome | Pass |
| C. Customer: discover, read site, qualify, campaign, reply, stop, meeting, scope, proposal, pipeline | Pass |
| D. Duplicates: repeated import, second campaign, three workers at once, bounce, opt-out, refusal, repeated jobs | Pass: nobody written to twice |
| E. Money: target, requested, interest, soft, hard, signed and received stay apart everywhere | Pass |

Found and fixed while writing them: the overview counted money received as a hard
commitment and spoken interest as a soft circle, and an unwanted draft blocked every
later message to that person.

## Content studio

Run on 2026-12-24 through the real screens and the background worker, with a stand-in for the
language model and the voice (a plain tone). No social account was connected; nothing was posted.

| Workflow | Result |
|---|---|
| Sign in, open the studio, visit every page a founder sees (35) | Pass, no errors |
| Text for LinkedIn, X and Telegram, to Review | Pass |
| Carousel: words, five drawn slides with a scannable code, to Review | Pass |
| Video: pasted script, voice, drawn scenes, captions, notice, end card, to Review | Pass: 57 seconds, 1080 × 1920 |
| Worker stopped in the middle of drawing a video | Pass: the job went back on the list and finished |
| Posting, retry without posting twice, refusals, schedules | Pass in tests with stand-in platforms |

Found and fixed while looking at the results: slides carried the placeholder "@yourhandle",
the web address was shown as it is spoken, and a company name broken over two captions failed
the check on a good video.

## Whole platform

| Acceptance test (§30) | Result | Evidence |
|---|---|---|
| Fundraising: investor, research, score, draft, approval, Gmail draft, reply, follow-up task, commitment, analytics | Pass, with a stand-in mailbox | `test_fundraising.py`, `ui_walkthrough.mjs` |
| Campaign: approval, timed messages, reply stops the rest, results | Pass, with a stand-in mailbox | `test_campaigns.py`, `ui_walkthrough.mjs` |
| Grant: page read, amount, eligibility, checklist, draft, submission, instalment, spending | Pass | `test_grants.py`, `ui_walkthrough.mjs` |
| Lead generation: segment, search, website, contact, campaign | Pass, with stand-in search results | `test_leadgen.py` |
| B2B: lead to purchase order | Pass | `test_sales.py`, `ui_walkthrough.mjs` |
| ERP: order, shortage, purchase, receipt, bill, payment, delivery | Pass | `test_erpnext_live.py` |
| Sales invoice | Refused as designed until GST is classified | `test_erpnext_live.py` |
| Project created from an order | Pass | `test_erpnext_live.py` |
| Manufacturing: BOM, work order, consumption | Pass | `test_erpnext_live.py` |
| Engineering change control | Not built | |
| Finance: trial balance balances after the above | Pass | `test_erpnext_live.py` |
| Compliance: obligation, owner, evidence, deadline alert, professional review | Pass | `test_compliance.py`, `ui_walkthrough.mjs` |
| Weekly report: prepared once a week, by role, comments, review, ERPNext shortage shown | Pass | `test_weekly_report.py`, `test_erpnext_live.py`, `ui_walkthrough.mjs` |
| Banking: statement read, payment matched, charge explained by a rule | Pass, with made-up statements | `test_banking.py`, `ui_walkthrough.mjs` |
| GST and TDS: rate confirmed by a second person, bill, portal file, challan, paper approved and closed | Pass, with made-up files | `test_tax.py` |
| Workflow rules: each event answered once, only for those who may see it | Pass | `test_workflows.py`, `ui_walkthrough.mjs` |
| Prepared papers: from records, an edited one left alone | Pass | `test_ahead_of_time.py`, `ui_walkthrough.mjs` |
| HR | Not built | |
| Cross-module: company to ERPNext order in the interface | Pass | `ui_walkthrough.mjs` |

| Failure and security test (§30, §31) | Result |
|---|---|
| Three simultaneous handoffs create one order | Pass |
| Lost reply from ERPNext is settled without resending | Pass |
| ERPNext write rolled back by a collision is repeated; unknown outcome is not | Pass |
| A reused record number does not attach to another customer | Pass |
| Change after approval cancels it, in the platform and ERPNext | Pass |
| Nobody approves their own request | Pass |
| The weekly report says what is missing when ERPNext is down | Pass |
| Figures refreshed after management opened the report cannot be reviewed unseen | Pass |
| Each role sees only its part of menus, search, overview and ERPNext | Pass |
| Markup in names is shown as text | Pass |
| An outside professional sees only the items they review | Pass |
| New evidence, a new rule or a new date withdraws an earlier review | Pass |
| A data-room link shows only its own files, needs approval, expires and can be stopped | Pass |
| An uploaded web page is only ever downloaded, never run | Pass |
| Database dump and restore | Pass |
| Customer and vendor isolation | Not applicable: no such accounts |
| Load, penetration test | Not done |

## Running them

```bash
DATABASE_URL=postgresql://... pytest
```

```bash
ERP_TEST_URL=... ERP_TEST_KEY=... ERP_TEST_SECRET=... DATABASE_URL=... pytest tests/integration/test_erpnext_live.py
```

```bash
UI_URL=http://localhost:8011 UI_KEY=... WITH_ERP=1 node tests/e2e/ui_walkthrough.mjs
```

Use throwaway databases. The last two leave their records behind.
