# System audit

Made on 2026-12-22, before the company-operations work, by reading the code and
running it. The right-hand column says what has been done since.

| Found | Consequence | Now |
|---|---|---|
| One shared API key; the caller typed their own name into the audit trail | Nobody could be held to an approval | Accounts, roles, sessions; approvals need a signed-in person |
| Tables created by `create_all` at startup, by several processes at once | Changes to columns never reached production | Alembic runs at startup under a lock and adopts the old database |
| Migrations did not cover the first ten tables | The chain could not build a database | Baseline added; the check script proves the chain equals the models |
| A worker could crash between sending mail and recording it, then send again | Duplicate email to an investor | The claim is committed before Gmail is called |
| Suppression was checked when queueing, not when sending | Mail to someone who had since opted out | Checked again at dispatch |
| `hidden` did not hide the sign-in form, because its class set `display` | The form showed above the application | Fixed; the walkthrough would catch it |
| No customer sales, ledger, stock, purchasing or production | | Sales built; ERPNext connected for the rest |
| No dependency scan in CI | | `pip-audit`, `bandit` and the migration check run on every build |

## Kept as it was

FastAPI, PostgreSQL, Celery with Redis, the static interface, the investor
pipeline, the send ledger, the finance engine and the skill packs. They work and
are tested. No second task queue, web framework or CRM was added.

## Still open from the audit

- `mypy` reported 271 errors when last counted and does not block.
- Dependencies have no upper bounds or lock file.
- The production host's `deploy.sh` and compose file are written at first boot;
  later changes have to be copied to it.
- No log collection, error tracking or alerts.
