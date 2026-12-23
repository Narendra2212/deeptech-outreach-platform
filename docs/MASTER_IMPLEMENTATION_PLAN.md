# Implementation plan

Follows the twelve phases of the specification. Progress is in
[IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md); this file gives the approach.

| Phase | Approach | State |
|---|---|---|
| 0 Audit | Read, run, record | Done |
| 1 Foundation | Extend the FastAPI application with accounts, permissions, approvals, audit, tasks | Done |
| 2 Fundraising | Keep the existing pipeline; add grant applications, meeting entry | Existing part done |
| 3 Sales | Build in the platform, because it shares approvals and send safety with fundraising | Done, except mailbox reading and portals |
| 4 Finance | ERPNext is the ledger; the existing engine stays for runway and rounds | Ledger connected; feed and tax outstanding |
| 5 ERP and purchasing | ERPNext, with platform approval before each submission | Order to payment works |
| 6 Projects | ERPNext projects for customer work; platform tasks for people | Basic part done |
| 7 Engineering and manufacturing | ERPNext BOM and work orders; change requests in the platform | Production works; change control outstanding |
| 8 HR and compliance | Compliance register in the platform first; Frappe HR if payroll is wanted | Register done; HR not started |
| 9 AI operating system | Registry over the existing agent runner | Not started |
| 10 Dashboards | Overview links figures to records | First version done |
| 11 Validation | Live tests, browser walkthrough, restore rehearsal | Done for what exists; repeat per phase |

## Rules that shape the work

- One owner per kind of record. ERPNext owns money, stock, purchasing and
  production. The platform owns people, approvals, sales and links.
- Every commitment to someone outside passes an approval of its exact content by
  someone other than the person asking.
- AI output is a draft. It cannot approve, submit or complete anything.
- A module is finished when it has a migration, service, API, screen, and a test
  that would fail without it.
