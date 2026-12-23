# Security model

## Who may do what

Roles are defined in `src/core/permissions.py`; the permission for each route is
in [API_REFERENCE.md](API_REFERENCE.md). `approve` never follows from `write`.

| Role | Can do |
|---|---|
| founder | Everything |
| administrator | Accounts and settings; reads the rest, commits nothing |
| finance, accountant | Finance; the accountant only reads |
| fundraising | Investors and agents; cannot approve sending |
| sales, sales_manager | Sales; only the manager approves |
| procurement, manufacturing, engineering, quality, project_manager | Their part of ERPNext |
| advisor | Reads fundraising, sales, finance and projects |

There is no customer or vendor role. They need isolation per record, which does
not exist yet.

## Controls

| Risk | Control |
|---|---|
| Stolen password table | Salted `scrypt`; session tokens stored only as hashes |
| Password guessing | Accounts lock for a time after repeated failures |
| Someone leaves | Suspending an account ends its sessions |
| Giving oneself power | A person can only grant permissions they hold |
| Approving one's own request | Refused unless a founder's rule allows it for that action |
| Changing something after approval | The approval is bound to a hash of the content |
| The shared key | Cannot decide approvals; switch off with `ALLOW_SHARED_API_KEY=false` |
| Editing history | The audit table refuses updates and deletes |
| Leaked credentials | Encrypted at rest; the API returns only the last four characters |
| Markup in names | Interface values are escaped; the content policy blocks inline scripts |
| New vulnerable dependency | `pip-audit` fails the build |

## AI

Agents receive text and return drafts. They have no shell, SQL, file or network
tool. Web pages, documents and email are data to them. Company figures come from
approved records, and a missing model key raises an error rather than producing text.

## Gaps

No second factor, single sign-on, request rate limit across the API, or outside
penetration test. The master encryption key has no rotation path. ERPNext logins
bypass platform approvals (see the status file).
