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

Teams and grants add permissions to these, for a person or a team, with a reason and
an end date (`src/core/access.py`). They end by themselves, and count only while the
team is open. Tasks have their own rule per record: the people on it, their team and
its lead, the project's people; a private task only the people on it.

There is no customer or vendor role. They need isolation per record, which does
not exist yet.

## Controls

| Risk | Control |
|---|---|
| Stolen password table | Salted `scrypt`; session tokens stored only as hashes |
| Password guessing | An account locks for 15 minutes after 5 failures; an address is held back after 30 in 15 minutes. Common and personal passwords are refused |
| Stolen password | Optional second step with an authenticator app, which can be made a duty. A code works once; five wrong ones end the attempt. The secret is encrypted, recovery codes are hashed |
| Stolen session | It ends after a set time and when unused. People see and end their own. A new password ends all of them |
| Links in mail | One use, stored as a hash, removed from the address bar, and built only from `PUBLIC_BASE_URL`. A new password takes one hour at most |
| Finding out who has an account | Sign-in, sign-up and reset give the same answer either way |
| Strangers signing up | An account needs a confirmed address and an administrator's yes |
| Flooding | Sign-up, reset and links are limited by address and by email, and account mail by day |
| Flooding the whole platform | 600 calls a minute from one address, 60 to pages without sign-in, and a ten-minute pause after 100 refused ones (`src/core/limits.py`). Without a sign-in a request can be 64 KB at most |
| Someone keeps trying passwords | Administrators are told once a day when 20 or more sign-ins failed; Administration › Security shows the count and locked accounts |
| Addresses in search results, feeds and webhooks that lead into our own network | Only public addresses are connected to, checked on the connection itself and after every redirect (`src/utils/public_net.py`) |
| Another website using a person's sign-in | No other site is allowed to call the API; studio forms must come from the same address |
| Formulas in exported lists | Neutralised in every CSV and Excel file |
| A guessable signing secret | The live server does not start without a random `SECRET_KEY` |
| An intruder inside a container | An ordinary user, no system rights, no way to gain any, a process limit; the web server reaches only the API |
| Build steps changed by somebody else | Actions are pinned to a commit and may only read the code; only the deploy steps can ask for AWS access |
| Old access | Grants and accounts can have an end date; unused access is pointed out each month |
| Someone leaves | Suspending an account ends its sessions |
| Giving oneself power | A person can only grant permissions they hold |
| Approving one's own request | Refused unless a founder's rule allows it for that action |
| Changing something after approval | The approval is bound to a hash of the content |
| The shared key | Switched off on the live server. Where it is on, it cannot decide approvals or open the content studio |
| Content studio: a post in the company's name that nobody read | Review by default, a wording gate checked again before posting, and automatic approval only by an owner, per schedule |
| Content studio: keys | Kept encrypted, shown only as set or not set, removed from logs, and not given to the video renderer |
| Reviewing one's own compliance work | Refused, also for a founder. A recorded outside opinion names the professional and who recorded it |
| Uploaded files | Sent only as downloads with a generic type; never opened on this address |
| Editing history | The audit table refuses updates and deletes |
| Keeping personal data for ever | An approver can erase a person; the address stays blocked |
| Leaked credentials | Encrypted at rest; the API returns only the last four characters |
| Markup in names | Interface values are escaped; the content policy blocks inline scripts |
| Passwords read on the way | HTTPS, on since 2026-12-24; port 8000 answers only on the server |
| Losing the data, or an intruder deleting the backups | Nightly backup that is restored as a check; the server cannot read or delete those in the bucket. On since 2026-12-24 |
| New vulnerable dependency | `pip-audit` fails the build |

## AI

Each agent runs with the permissions of the person who started it, and only with the
tools named for it. No tool sends, approves, submits or runs a shell, SQL or file
command; the two that search or read the web use the platform's own readers. Text is
refused if it has a figure, link or claim that is not in the records. Runs keep
their inputs, tools, tokens and errors, and changes of a failed run are undone. Web pages, documents and email are data to them. Company figures come from
approved records, and a missing model key raises an error rather than producing text.

## Gaps

Uploaded files are not scanned for viruses. No single sign-on or outside
penetration test. Limits are per address, so they do not stop a flood from very many. The master encryption key has no rotation path.
The second step works by code, which a convincing fake page could still ask for; passkeys are not built. ERPNext logins
bypass platform approvals (see the status file).
