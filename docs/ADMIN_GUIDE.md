# Administrator guide

## First start

1. Open `/ui`, choose **Use the shared API key instead**, and enter `API_KEY`.
2. Admin › People › **Add person**, role *founder*. The shared key can create
   this one account only.
3. Sign out, sign in as that person, and add everyone else. A second founder or
   sales manager is needed before anything can be approved, because nobody
   approves their own request.
4. Set `ALLOW_SHARED_API_KEY=false` and restart.

## Letting people in

- **Invite someone** (Admin › People) sends a link for choosing a password. If Gmail or
  `PUBLIC_BASE_URL` is not set up, the link is shown to you once, to hand over yourself.
  Prefer this to *Add person*, where you would know their first password.
- **People may ask for an account** themselves only when mail is connected. They confirm
  their address, then wait under Admin › Joining until you choose their roles. You can
  switch this off, or allow only addresses at your own domain, under Admin › Security.
- Set a **last day of access** for interns, contractors and advisers. It ends by itself.
- **Help sign in** makes a link for a new password, takes off a lost second step, or signs
  someone out everywhere. Check first that it is really them who asks.

An account's email address cannot be changed. Make a new account instead.

## Teams and access

Roles give the basis. Teams and single grants add to it; nothing takes away from a role.

- Admin › **Teams**: members, a lead, what kind of work the team takes, and whether the
  platform gives that work to the member who fits and has room.
- Admin › **Access**: who can view, work on and approve what, requests waiting, and extra
  access in force. Give it to a person or a whole team, with a reason and an end date.
- You can only give what you hold yourself. There are no custom roles: use a team.
- Each month, access that is no longer used is pointed out. Nothing is removed for you.

## Sign-in rules

Admin › Security: who must use a second step (nobody, everyone who approves, or everyone),
how long a sign-in lasts, and recent attempts. It starts with *nobody*, so that no one is
locked out. **Set it to everyone who approves** once those people have an authenticator app.
Keep two founders, so that one can help the other after a lost phone.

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

Google asks for each permission separately. Leave out what you do not want; the
rest keeps working.

| Permission | Allows |
|---|---|
| `gmail.send` | Sending approved messages |
| `gmail.compose` | Leaving an approved message in Gmail drafts |
| `gmail.readonly` | Reading replies, bounces and opt-outs. Needed for sequences to stop by themselves |
| `calendar.freebusy` | Finding free times |
| `calendar.events` | Putting a meeting in the calendar, when someone chooses to |

1. Set `PUBLIC_BASE_URL`, or unsubscribe and data-room links will not work.
2. Enter the Gmail credentials under Settings. `gmail.send` is enough to send. Add
   `gmail.compose` for Gmail drafts and `gmail.readonly` for automatic replies.
3. Enter one search provider's key. A search happens only when someone asks for it,
   unless `LEAD_DISCOVERY_NIGHTLY` or `INVESTOR_DISCOVERY_WEEKLY` is `true`.
4. For AI campaigns, fundraising and grants, enter the xAI key in the content studio's
   Setup. The same key searches the web and writes, and xAI charges for both.
   Without it the OpenAI key from Settings is used (`OPENAI_SEARCH_MODEL`).
   `OUTREACH_TOKENS_A_DAY` limits the use of all three together in any 24 hours.
   The Autopilot on a round or on Grants searches again every few days at night.
   Its job is `funding-autopilot` in the Automation centre.
5. Keep the worker and beat running: the worker sends, never the web server.

Before the first campaign, check that the sending domain has SPF, DKIM and DMARC,
and start with a small daily limit.

## How much may be sent without approval

Email & communications › Sending mode, for investors and for customers separately. **Approval** is the
default: a person approves every text. **Controlled** lets approved campaigns write
to a few new people a day by themselves. An approver chooses it and gives a reason.
It can be switched back at any time.

## Automation centre

Every scheduled job, when it runs, and what came of it. **Rehearse** shows what a
job would do and keeps nothing. An administrator can switch a job off or change its
schedule. A job that fails is tried again, and then waits under **Problems**.
Jobs that search the web cost money and stay off until allowed in the settings below.

**Recipes** and **Rules** hand out tasks when something happens. All are off at first. When
switching one on, name someone who may see such records; they get the tasks nobody else
looks after.

## Banking and tax

- Give the outside accountant the Accountant role: they read the finances, confirm rates and
  approve the monthly tax papers, and change no figures.
- **RazorpayX** (optional): add its key ID, secret and account number under Settings, then
  tick the feed on the account. It has not been run against the live service yet, so
  compare the first days with a statement.

## AI agents

An agent has the permissions of the person who runs it, and only the tools shown
beside it. None can send, approve or submit. With an `OPENAI_API_KEY`, some write
better text; without one they use the platform's own. Text with a figure, link or
claim that is not in the records is refused. `AGENT_TOKENS_A_DAY` caps use.

## Marketing

Give the Marketing role to people who prepare content. Only a founder can approve
it. A rule for `content.publish` can ask for more than one approver. The wording checks catch
common mistakes; they are not legal advice. Platform limits are in
`src/marketing/channels.py` and need changing when a platform changes them.

## Content studio

Open Content studio › Setup. Nothing is posted until all of this is done:

1. **AI writing model.** An xAI key. The same key writes and speaks. Both are charged by xAI.
2. **Public address.** `https://` and the address of this platform. Platforms send people back
   to it after connecting. Read the privacy, terms and data-deletion pages, change what is
   not true, and give a contact address: they stay marked as drafts until then.
3. **Platforms.** For each one, the app id and secret from its developer site, then Connect.
   Never give the studio an account password. Some platforms review an app before it may post.
4. **Destinations.** Verify each account and choose whether its posts need approval. Leave
   approval on until you trust the results.
5. **News.** Check the feeds on Industry news › Sources & Health. The default feeds have not
   been tried from the server; turn off any that show errors or do not allow this use.

**Automatic from start to finish:** turn on "Let scheduled plans fire" in Automation switches,
make a schedule, and set it to approve itself. Then posts go out without anybody reading them,
in the company's name. Only an owner can do this. Start with one platform.

Voices: Hindi is offered, but has not been tried with a real key. A Pixabay key adds stock
footage. The paid graphics server is off and stays off unless `VIDEO_GPU` settings are added.

Videos and pictures are kept on the server's disk. The web server refuses uploads over 25 MB,
so upload longer recordings in smaller parts. A video uses most of the worker while it is
drawn; other background work can wait a few minutes.

## Projects, spending and documents

| Role | Can |
|---|---|
| Engineering, manufacturing, procurement | Ask for purchases and record bills. Engineering also plans milestones |
| Project manager | The same, and accept the proof of a milestone |
| Finance | Approve spending, record payments, balances and monthly costs, see confidential budgets |
| Accountant | Read bills, export them and read open documents |
| Founder | All of these, approve signing, and read every document |

Approval rules by amount for `spending.purchase`, `spending.bill` and `spending.budget`
are set under Admin › Approvals, as are `milestone.complete` and `document.sign`.
Nobody approves their own request, so at least two people need an approving role.

An administrator does not see confidential documents, and the audit log never holds
their titles. Someone with access to the database or its backups can read every file:
files are not encrypted one by one, and they are not virus-scanned. A file removed by a
founder is still in backups made before. The hourly deadline job sends the reminders,
so the worker and beat must be running.

## Company profile

Fundraising › Company profile holds the facts that grants and messages rely on.
**Import from a file** adds many at once. Only a fact marked *verified*, with its
evidence, makes a grant *eligible* or may be claimed in a message.

## Personal data

An approver can **Erase** a person in the Directory. Their name, contact details,
notes, replies and the text of messages are removed, and nobody can write to them
again. What stays: the address on the do-not-contact list and in the record of what
was sent, and the audit trail, which cannot be edited. Meeting notes, lead notes,
files, Gmail and backups must be checked by hand. Nothing is erased by age alone;
decide with your adviser how long to keep people who never answered, and use the
last-verified date in the Directory export to find them.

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

Admin › People › **Suspend**. Their sessions end at once. **Hand over
tasks** gives their open work to someone else or back to everyone. Private tasks are not
moved, only counted. Their compliance items show *no owner* until you reassign them. Suspend their ERPNext login separately.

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
| `LEAD_DISCOVERY_NIGHTLY` | `true` searches two customer segments each night |
| `INVESTOR_DISCOVERY_WEEKLY` | `true` searches for investors for each active round on Mondays |
| `AGENT_TOKENS_A_DAY` | Most model tokens agents may use in 24 hours. 200,000 unless set |
| `OPENAI_PRICE_IN`, `OPENAI_PRICE_OUT` | Price of a million tokens, so runs show a cost |
| `COMPANY_COUNTRY`, `COMPANY_SECTORS`, `COMPANY_TRL` | Used to judge grants |
| `ERP_COMPANY` | Only if ERPNext holds more than one company |
