# Operations manual

## What runs

| Service | Check |
|---|---|
| API and interface | `GET /health` |
| Worker | `celery -A src.scheduler.celery_app inspect ping` |
| Beat | Exactly one instance, or jobs run twice |
| PostgreSQL, Redis | Container health |
| HTTPS, once on | `docker ps` shows `caddy` healthy; it renews the certificate itself |
| Backups, once on | `systemctl list-timers platform-backup.timer` |
| ERPNext | `GET /api/erp/status`, or Operations in the interface |

If ERPNext is down, sales, approvals and tasks keep working. Operations says it is
unreachable.

## Regular checks

- **Ambiguous sends.** A message whose outcome is unknown is never retried. Look
  in the sender's mailbox and settle it by hand.
- **Automation centre › Problems.** Jobs that gave up. Read why, then **Try again** or **Close**.
- **Overdue tasks and approvals** on the overview.
- **Audit trail**, Admin › Audit: entries marked *unverified* came from the shared key.

- **Administration › Security.** Every check should say yes. Look at failed sign-ins and locked
  accounts.
- **The server's own software**, once a month: `sudo dnf check-release-update` shows newer
  releases of Amazon Linux. Take a disk copy, upgrade with the release it names, restart, and
  see that the site answers. Then `docker compose pull db redis caddy` for theirs.

## Upgrading

`docker-compose.prod.yml`, `Caddyfile`, `deploy.sh` and `backup.sh` are not part of the image.
When one changes, copy it to the server, then run `sudo ./deploy.sh restart`.


Migrations run when the API starts, under a lock, so several processes are safe.
Back up first. To go back, restore the backup with the previous image; `alembic
downgrade` works but discards data in the tables it removes.

## Problems

| Symptom | Cause |
|---|---|
| 403 "not allowed" | The role lacks the permission; see the API reference |
| "changed after it was approved" | The document was edited. Ask for approval again |
| "carries the reference … but is for …" | ERPNext and the platform were restored to different times. Compare the two records before linking |
| Settings refuses to save | `SECRET_ENCRYPTION_KEY` is not set |
| Sales invoice refused | GST has not been classified; see the administrator guide |
| Nothing is sent | Gmail credentials missing, or the worker is stopped |
| "Too many requests" | One address made too many calls, or showed a wrong key too often. It ends by itself within ten minutes |
