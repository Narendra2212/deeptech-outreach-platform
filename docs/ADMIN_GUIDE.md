# Administrator guide

## First start

1. Open `/ui`, choose **Use the shared API key instead**, and enter `API_KEY`.
2. Admin › People › **Add person**, role *founder*. The shared key can create
   this one account only.
3. Sign out, sign in as that person, and add everyone else. A second founder or
   sales manager is needed before anything can be approved, because nobody
   approves their own request.
4. Set `ALLOW_SHARED_API_KEY=false` and restart.

## Approval rules

Admin › Approvals. A rule names an action, an amount it applies from, and how
many approvers it needs. The rule with the highest matching amount applies. Only
a founder can change rules.

## Connecting ERPNext

```bash
docker compose -f docker/docker-compose.erp.yml up -d
```

```bash
ERP_BASE_URL=http://localhost:8080 ERP_ADMIN_PASSWORD=... python scripts/setup_erpnext.py --company "Aerora Dynamics Private Limited" --abbr ADPL
```

The script prints a key and secret. Enter them with the address under Settings.
Running it again replaces the secret. In ERPNext, give people read and create
rights but keep submit for the integration user, or they can bypass approvals.

Tax on orders is posted to **GST To Be Classified**. Ask the accountant to set up
the CGST, SGST and IGST accounts and split it. Sales invoices are refused until then.

## Email and search

1. Set `PUBLIC_BASE_URL`, or unsubscribe and data-room links will not work.
2. Enter the Gmail credentials under Settings. `gmail.send` is enough to send. Add
   `gmail.compose` for Gmail drafts and `gmail.readonly` for automatic replies.
3. Enter one search provider's key. A search happens only when someone asks for it,
   unless `LEAD_DISCOVERY_NIGHTLY` is `true`.
4. Keep the worker and beat running: the worker sends, never the web server.

Before the first campaign, check that the sending domain has SPF, DKIM and DMARC,
and start with a small daily limit.

## Compliance

Give the person who runs the register the *compliance* role, and an outside
accountant, company secretary, lawyer or consultant the *professional* role. A
professional sees only the items that name them as reviewer. The hourly job
raises tasks and notices, so the worker and beat must be running.

## Weekly report

The worker prepares it from 07:00 on Monday, company time, and later in the week if
it was not running then. It can also be prepared by hand. Only a founder can mark
it reviewed. Set `OPENING_CASH` to the cash held before the first month recorded
under Finance, or the report leaves runway out. It is in the currency of those months.

## Someone leaves

Admin › People › **Suspend**. Their sessions end at once. Reassign their tasks
from the Inbox. Their compliance items show *no owner* until you reassign them. Suspend their ERPNext login separately.

## Settings

| Variable | Purpose |
|---|---|
| `SECRET_ENCRYPTION_KEY` | Protects stored credentials. Keep a copy apart from the database backup |
| `ALLOW_SHARED_API_KEY` | `false` once accounts exist |
| `PUBLIC_BASE_URL` | Public address, needed for unsubscribe links |
| `COMPANY_NAME` | Printed on quotations |
| `COMPANY_TIMEZONE` | Decides when a deadline has passed. `Asia/Kolkata` unless set |
| `OPENING_CASH` | Cash before the first recorded month, for runway in the weekly report |
| `OUTREACH_DAILY_LIMIT` | Most outreach emails in one day. 50 unless set |
| `LEAD_DISCOVERY_NIGHTLY` | `true` searches every segment each night |
| `COMPANY_COUNTRY`, `COMPANY_SECTORS`, `COMPANY_TRL` | Used to judge grants |
| `ERP_COMPANY` | Only if ERPNext holds more than one company |
