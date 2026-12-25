# Architecture

```mermaid
flowchart LR
  B[Browser /ui] --> A[FastAPI]
  A --> P[(PostgreSQL)]
  A --> R[(Redis)]
  W[Celery worker and beat] --> P
  W --> R
  W --> G[Gmail]
  A -- REST --> E[ERPNext, separate service]
  A --> M[Language model]
```

| Package | Holds |
|---|---|
| `src/core` | Accounts, sign-in, teams, access, permissions, approvals, audit, notifications |
| `src/tasks` | Task planner: visibility, assignment, workload, repeats, time line, work plan |
| `src/sales` | Leads to purchase orders, tenders, sales email |
| `src/erp` | ERPNext client, controlled submission, order handoff |
| `src/investors`, `src/outreach`, `src/grants` | Fundraising, send safety, grants |
| `src/finance` | Monthly figures, runway, round modelling |
| `src/crm` | Directory, tags, duplicates, erasure, follow-ups, next actions |
| `src/marketing` | Content briefs, drafts, checks, slides, plans and results |
| `src/content_studio` | The content studio: news, posts, carousels, videos, articles, review, posting |
| `src/projects` | Projects of any kind, their people, milestones, their order and proof |
| `src/spending` | Budgets, purchases, bills, payments made, cash and runway |
| `src/banking` | Bank lines from files or a read-only feed, matched to payments |
| `src/tax` | GST and TDS details, comparison with the portal, monthly papers |
| `src/documents` | Company papers: versions, readers, approval to sign, reminders |
| `src/meetings`, `src/company` | Meetings and calendar; the company profile |
| `src/automation` | Scheduled jobs, their runs and problems |
| `src/workflows` | Rules that hand out tasks when something happens or a date comes up |
| `src/prepared` | Papers written each month from the records |
| `src/agents` | The 30 agents, their tools and runs |
| `src/ai_engine` | Model provider, finance agents and skill packs |
| `src/scheduler` | Background jobs |
| `src/dashboard` | HTTP routes and the interface |

## Content studio

An application of its own inside the platform, at `/admin/*`, with its own server-made pages.
`gateway.py` stands in front: it answers studio addresses only to a person who is signed in to
the platform, checks that session on every request, and ends the studio session with it. Only
people who may see Marketing get in; a founder is its owner, Marketing its administrator.

Its tables are in the PostgreSQL schema `content_studio`, set up by `migrate.py` when the SQL
changes, not by Alembic. Slow work is in its own `jobs` table. Celery runs that list each
minute: `studio_tick` publishes and writes, `studio_media` renders one video or carousel at a
time. A job whose process died goes back on the list.

A post passes the wording gate when it is made, when it is approved and again just before it
goes out. Each destination has its own rule for approval. Plans run only after the owner turns
them on, and file their work for review unless the owner sets that plan to approve itself.

## A request

1. `src/core/middleware.py` finds the caller and the permission the path needs.
   A path with no rule is refused.
2. The route calls a service. Services hold the rules; routes only translate.
3. The service writes an audit entry in the same transaction as the change.

## Approvals

`ApprovalService.request` stores a hash of the content to be approved. Executing
compares the hash again, so a change after approval cancels it. Rules by amount
and number of approvers are set under Admin › Approvals. By default one approver
other than the requester is needed.

## Workflow rules

A rule listens to the audit log or to a date on a record, every five minutes. Each
event is answered once, kept by a unique key. A rule runs with no permission at all:
it can only create a task for someone who may see the record, or tell those who may.
Confidential documents and private budgets never start one. Tasks do not start
rules, so there are no loops.

## ERPNext

The platform drafts documents over REST. Each carries `aerora_ref`, a unique
field, so a retry or double click finds the first document rather than making a
second. Submission is the point of commitment and needs an approval. If the
reply to a submission is lost, the platform asks ERPNext what happened instead of
sending it again.

If a reference is found on a document for a different customer, item or order,
which can follow restoring an old backup, nothing is linked and the error says why.

## Money

`Decimal` in Python, `NUMERIC(20,2)` in PostgreSQL, strings in JSON. The
interface groups digits as text and does no arithmetic on them.
