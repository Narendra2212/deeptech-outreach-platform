# Security model

## Who may do what

Roles are defined in `src/core/permissions.py`; the permission for each route is
in [API_REFERENCE.md](API_REFERENCE.md). `approve` never follows from `write`.

| Role | Can do |
|---|---|
| founder | Everything |
| administrator | Accounts and settings; reads the rest, commits nothing |
| finance, accountant | Finance and the compliance register; the accountant only reads finance |
| fundraising | Investors and agents; cannot approve sending |
| sales, sales_manager | Sales; only the manager approves |
| procurement, manufacturing, engineering, quality, project_manager | Their part of ERPNext |
| compliance | The compliance register; cannot review |
| professional | Reviews the compliance items that name them, and sees no others |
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
| Reviewing one's own compliance work | Refused, also for a founder. A recorded outside opinion names the professional and who recorded it |
| Uploaded files | Sent only as downloads with a generic type; never opened on this address |
| Editing history | The audit table refuses updates and deletes |
| Keeping personal data for ever | An approver can erase a person; the address stays blocked |
| Leaked credentials | Encrypted at rest; the API returns only the last four characters |
| Markup in names | Interface values are escaped; the content policy blocks inline scripts |
| Passwords read on the way | HTTPS, once switched on; port 8000 then answers only on the server. **Not on yet** |
| Losing the data, or an intruder deleting the backups | Nightly backup that is restored as a check; the server cannot read or delete those in the bucket. **Not on yet** |
| New vulnerable dependency | `pip-audit` fails the build |

## AI

Each agent runs with the permissions of the person who started it, and only with the
tools named for it. No tool sends, approves, submits or runs a shell, SQL or file
command; the two that search or read the web use the platform's own readers. Text is
refused if it has a figure, link or claim that is not in the records. Runs keep
their inputs, tools, tokens and errors, and changes of a failed run are undone. Web pages, documents and email are data to them. Company figures come from
approved records, and a missing model key raises an error rather than producing text.

## Gaps

Uploaded files are not scanned for viruses. No second factor, single sign-on, request rate limit across the API, or outside
penetration test. The master encryption key has no rotation path. ERPNext logins
bypass platform approvals (see the status file).
