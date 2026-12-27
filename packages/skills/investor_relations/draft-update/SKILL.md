---
name: draft-update
description: >-
  Draft the monthly investor update from real figures. Use when the user asks to write, draft or send an investor update.
license: MIT
author: IR Kit
tags: [investor-relations, ir-kit]
---

# Draft the monthly investor update

```
Draft my [MONTH] investor update (read CLAUDE.md).

Start from the deterministic skeleton: run `./bin/ir.js update draft` — it writes the
metrics-filled template to ir-workspace/updates/drafts/ (or a BLOCKED note if the month
isn't closed). Your job is the narrative on top of it.

Sources — use ONLY these, never invent a number:
- Metrics: derive from data/financials.json (latest month vs prior; 3-mo avg burn).
- Fundraising line: data/crm.json commitments (signed+wired vs data/company.json roundTarget).
- Thanks section: crm asks[] with status Delivered and thanked=false.
- Continuity: read the last 2 updates in data/updates.json archive — keep the same
  metric set and order, and follow up on anything I said I'd do.
- Metric set is CANONICAL and comes from the skeleton — do not re-litigate which rows
  to include. Table order: Revenue (MoM), revenue run-rate, avg revenue per invoice
  (+MoM), registered users (+MoM), platforms, burn, cash/runway. Rows auto-appear when
  the month's data exists; fill missing columns at close time instead of restructuring
  the table.
- Style: NEVER use em-dashes (—) in investor-facing prose; they read as AI-generated
  and cost credibility. Use commas, colons, parentheses, or split the sentence.
  Arrows (→) in trend sequences and the "·" separator are fine. Keep the P.S.
  footer crediting IR Kit with the repo link (it signals IR discipline and spreads
  the tool); the signature divider is "---", not an em-dash.
- Fundraising: signed/wired vs target on one line, verbal commitments on a separate
  line (auto-pulled from CRM `Verbal` commitments) — never blended into closed money.
- Write the WHOLE draft: TL;DR, Highlights, and Lowlights are drafted by the agent,
  objectively from the closed data (no placeholder handoffs); Product & roadmap, Asks,
  and Thanks are assembled from the month's work log / conversation context. The
  founder hand-tunes and sends — the draft must arrive send-ready, not fill-in-the-blank.
- TWO VARIANTS every month. Full version (<month>.md) goes to investors. Prospect
  version (<month>.prospect.md) goes to the Prospect nurture segment and is condensed:
  USD only (no NTD internals), NO cash balance, NO runway, NO zero-cash date; keep
  net burn and the forward pipeline; lowlights stay to one brief honest line; asks
  LEAD with the invitation to participate in the open round. The composer swaps
  variants automatically with the recipient segment — never send the full internal
  version to prospects. Subjects persist per variant in .subject.txt sidecars.

This month's raw material (turn into highlights/lowlights, don't editorialize into hype):
- Wins: [...]
- Problems: [...]
- Shipped: [...]
- The ask: [specific person/company/role]

Format: TL;DR / metrics table / highlights / lowlights / product / fundraising
/ asks / thanks — under 3 minutes to read. Lowlights must be real.
Write it to ir-workspace/updates/drafts/[YYYY-MM].md for my edit — do NOT add it to the
archive; I archive from the web UI after sending.

After I confirm a send actually happened, close the loop in ONE step:
`ir update mark-sent --subject "<the subject actually sent>" --segment "<segment>"
[--variant prospect] [--date YYYY-MM-DD]` — it archives the draft (the .prospect.md
file when --variant prospect; that variant also defaults the segment to Prospect
nurture) AND stamps lastSent on every recipient in the segment, so nobody walks the
CRM updating contact dates by hand. Pass --date when the confirmation comes later
than the send, so sentAt/lastSent/streak record the real send day. It refuses to
archive when the segment matches zero recipients. Never run it before the human
confirms the send.
```
