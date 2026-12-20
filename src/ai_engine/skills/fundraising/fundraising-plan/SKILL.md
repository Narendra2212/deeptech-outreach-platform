---
name: fundraising-plan
description: "Plan the raise before running it — choose the fundraising MODE (passive vs. active vs. hybrid), set the timeline, intensity, and decision gates, and configure how hard every downstream skill should run. Use this skill whenever the user is deciding HOW to raise, asks \"should I run a process\", wants a fundraising plan or strategy, asks about passive vs. active fundraising, is weighing a structured raise against staying opportunistically open, or is unsure how aggressive to be. Trigger it after the raise decision and raise context exist and BEFORE building the investor list — the mode you choose changes the list size, the outreach intensity, the pipeline cadence, and the close mechanics. (Whether to raise at all is the raise-decision skill; this one plans a raise the team has already said yes to.)"
---

# Fundraising Plan

Before you build a single list or write a single email, decide *how* you're
raising. The biggest strategic choice in a raise isn't which funds — it's whether
you run a sharp, time-boxed **active process** or stay in a low-intensity
**passive** mode. Pick wrong and you either leak a stalled process to the market
or leave leverage and valuation on the table. This skill makes that call
deliberately and then configures the rest of the machine to match.

Use the user's instructions and existing decisions as the authority. Read and write
raise artifacts in the user's project folder, not the installed skill directory.
In chat-only sessions, use the supplied files and return updated artifacts inline
or as downloads; do not claim a project file was saved unless it was.

## Prerequisites

1. Read `raise-decision.md` from the project folder. If it's missing, run
   `raise-decision` first — this skill plans a raise the team has already
   decided to make. If the verdict is **NOT YET** or **DON'T RAISE**, stop and
   say so: either the milestone gate has been hit (update the decision file
   first) or the team is overriding its own decision, which deserves a
   conversation, not a quiet plan.
2. Read `raise-context.md` — especially §2 (amount, runway, committed),
   §4 (traction strength), §10 (whether right-fit leads even exist now), and §11
   (do you have warm inbound / an anchor?). If runway or traction are `TBD`,
   resolve them via `raise-context` first — you cannot choose a mode without them.

Suggested cadence: once at raise kickoff; re-run at each decision gate.

## The two modes

### Passive ("always slightly raising")
You are *not* running a structured process. You keep a rolling instrument (often a
SAFE) quietly open, take warm inbound and opportunistic meetings, accept angels
and strategics as they come, and otherwise stay heads-down building.
- **Use when:** runway is long, traction is compounding (every month makes you
  more raisable), you have inbound, you don't need a lead, or the amount is small
  and angel-fillable. Also the right default when timing is bad and you'd rather
  wait for a stronger position.
- **Pros:** the founders stay focused on the company; no public "in-market" signal to
  leak; no hard failure event; you raise into strength as it appears.
- **Cons:** little competitive tension, so weaker terms; slow; can drift for
  months; hard to land a true lead without a window.
- **Machine config:** small curated target set, not 40. Light, opportunistic
  outreach. Loose pipeline (relationship-tracking, not a sprint). No artificial
  close window. Investor-comms run continuously to convert warmth over time.

### Active (a real process)
A structured, time-boxed sprint: full target list, all conversations launched in a
tight window, parallel meetings, competitive tension engineered, driven to a lead
and a close inside weeks.
- **Use when:** you have a clear milestone-backed story, enough traction to
  withstand scrutiny *now*, a defined amount that needs an institutional lead, and
  a founder who can go near-full-time on it for 4–8 weeks (on a multi-founder
  team, name that founder in the plan — the others keep the company running).
  Also when you need the money on a clock (runway pressure makes the window
  real, not manufactured).
- **Pros:** competitive tension → better terms and valuation; fast; a real close
  window; momentum compounds across threads.
- **Cons:** consumes the raising founder; "in-market" is visible and a stalled or
  failed process leaks; the round becomes a public success/failure event.
- **Machine config:** full ~40 target list with tiers; warm-intro mapping on every
  Circle 1–2; personalised outreach launched in waves; tight weekly pipeline with
  same-day follow-ups; data room ready *before* launch; a deliberately engineered
  close window.

### Hybrid (most common reality)
Run passive to build relationships and a soft-circle, then flip to a sharp active
process once you have an anchor or a momentum trigger. The plan should name the
**trigger** that flips passive → active (e.g. "first Circle-1 term sheet", "MRR
crosses €X", "runway hits 9 months").

## Decision procedure

1. **Score the readiness signals** from context, each pushing toward active or
   passive:
   - Runway: short → active (clock is real). Long → passive (raise into strength).
   - Traction *now*: strong enough to survive a 40-fund gauntlet → active. Thin but
     compounding → passive until stronger.
   - Lead needed: institutional lead required → active. Angel/strategic-fillable →
     passive.
   - Inbound/anchor: have warm inbound or a soft-circled anchor → passive or
     hybrid. Cold start, no inbound → active to manufacture a market.
   - Team bandwidth: one founder can disappear into the raise for 6 weeks while
     the others hold the business → active. Nobody can → passive (or wait).
   - Market timing: hot window for your category → active. Soft → passive and wait.
2. **Make the call** — state the recommended mode and the 2–3 signals that drove
   it. If hybrid, name the explicit flip trigger.
3. **Set the plan** — timeline, intensity, sequencing of downstream skills, and the
   decision gates (the points where you re-evaluate: keep going, pause, or flip).
4. **Define the kill / pause criteria** — for active: how many passes before you
   stop, regroup, and protect the company from a leaked failed process. For
   passive: the trigger to escalate to active.
5. **Write the plan** to `fundraising-plan.md` in the project folder. This file
   is the contract every downstream skill starts by reading — `investor-list`
   sizes the target set from it, `outreach` takes its wave structure,
   `pipeline` its cadence, `data-room` its readiness deadline, `investor-comms`
   its track intensity, `closing` its window mechanics. Also name the **raise
   lead** — the founder who owns the process day-to-day.

## Output format

```
FUNDRAISING PLAN
Mode: [PASSIVE / ACTIVE / HYBRID]   (drivers: [2–3 signals])
Raise lead: [founder who owns the process]
Amount & instrument: [...]          Window: [time-box or "open"]
Flip trigger (if hybrid): [...]
Sequence & intensity:
  investor-list   → [size: ~40 / curated 10]  [tiers? y/n]
  warm-intro-map  → [all Circle 1–2 / inbound only]
  deck, financial-projection → [ready before launch / iterate live]
  outreach        → [waves / opportunistic]
  pipeline        → [weekly sprint / relationship-tracking]
  data-room       → [ready pre-launch / build as asked]
  investor-comms  → [continuous]   closing → [engineer window / take as it comes]
Decision gates: [date/metric → re-evaluate]
Kill / pause criteria: [...]
One-line strategy: [the plan in a sentence]
```

## Principles

- **Mode before targets.** Choosing active-by-reflex is the most common founder
  error. The default for most early companies with runway is passive-until-trigger,
  not a full process.
- **An active process is a public event.** Once you're "in market," a stall is
  visible. Only launch active when you're ready to finish — readiness of the data
  room and deck is a precondition, not a parallel task.
- **The window must be real.** Active processes work because of a genuine clock
  (runway, a lead's timeline). Manufactured urgency with nothing behind it is
  transparent and burns trust — see `closing`.
- **Passive is not passive about relationships.** Staying out of a formal process
  doesn't mean going quiet — `investor-comms` runs the whole time, turning
  warmth into the anchor that eventually lets you flip to active from strength.
