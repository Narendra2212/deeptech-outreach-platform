"""The agents. Each does one thing, with the tools listed beside it and no others."""

from __future__ import annotations

import re
from collections import Counter
from typing import Annotated, Any, Literal

from pydantic import Field

from src.agents.base import Agent, Changes, Context, Draft, Inputs, Line, Report, pick
from src.agents.tools import CLEARED
from src.config.constants import CommitmentStatus, TargetStage
from src.investors.outreach import Purpose as InvestorPurpose
from src.marketing.channels import ANGLES, CHANNELS, how
from src.outreach.replies import SUGGESTED, classify_reply
from src.sales.enums import CanMeet
from src.sales.models import FindingKind
from src.sales.outreach import Purpose as SalesPurpose

FUNDRAISING, SALES, CRM = "Fundraising", "Sales", "CRM and operations"
MARKETING = "Marketing"


class ForContent(Inputs):
    output_id: Annotated[int, pick("content", "Planned content")]
    instruction: Annotated[str, Field(title="What to change", max_length=500)] = ""


class ForSource(Inputs):
    source_id: Annotated[int, pick("grant_source", "Funding page")]


class ForGrant(Inputs):
    opportunity_id: Annotated[int, pick("grant", "Grant programme")]


class ForApplication(Inputs):
    application_id: Annotated[int, pick("application", "Grant application")]


class ForRound(Inputs):
    round_id: Annotated[int, pick("round", "Round")]


class ForFirm(Inputs):
    firm_id: Annotated[int, pick("investor", "Investor")]


class ForTarget(Inputs):
    target_id: Annotated[int, pick("target", "Investor in a round")]


class ToInvestor(ForTarget):
    person_id: Annotated[int, pick("investor_person", "Person to write to")]
    purpose: InvestorPurpose = InvestorPurpose.INTRODUCTION


class FollowInvestor(ForTarget):
    person_id: Annotated[int, pick("investor_person", "Person to write to")]


class ForInvestorReply(Inputs):
    reply_id: Annotated[int, pick("investor_reply", "Reply")]


class ForCustomerReply(Inputs):
    reply_id: Annotated[int, pick("customer_reply", "Reply")]


class ForInvestorMeeting(Inputs):
    meeting_id: Annotated[int, pick("investor_meeting", "Meeting")]


class ForCustomerMeeting(Inputs):
    meeting_id: Annotated[int, pick("customer_meeting", "Meeting")]


class ForSegment(Inputs):
    segment_id: Annotated[int, pick("segment", "Market segment")]


class ForAccount(Inputs):
    account_id: Annotated[int, pick("account", "Company")]


class ForLead(Inputs):
    lead_id: Annotated[int, pick("lead", "Lead")]


class ToCustomer(ForLead):
    contact_id: Annotated[int, pick("contact", "Person to write to")]
    purpose: SalesPurpose = SalesPurpose.INTRODUCTION


class FollowCustomer(ForLead):
    contact_id: Annotated[int, pick("contact", "Person to write to")]
    after: Literal["message", "proposal"] = "message"


class ForDeal(Inputs):
    opportunity_id: Annotated[int, pick("deal", "Deal")]


class Quiet(Inputs):
    days: Literal[14, 30, 60, 90] = 30


class Nothing(Inputs):
    """No choices to make."""


# -- fundraising ---------------------------------------------------------------


async def grant_discovery(ctx: Context, given: ForSource) -> Changes:
    source, counts = await ctx.use("read_grant_source", given.source_id)
    return Changes(
        summary=f"Read {source.name}: {source.last_result or 'nothing was read'}",
        lines=[Line(text=f"Page read: {source.name}", source=source.url)],
        warnings=["Programmes found are unverified until a person compares them with the page. "
                  "No list of grants is complete."],
        saved={k: counts[k] for k in ("new", "updated")},
    )  # fmt: skip


async def grant_research(ctx: Context, given: ForGrant) -> Report:
    row, detail, rules, _ = await ctx.use("grant_programme", given.opportunity_id)
    url = row.website or row.application_url
    lines = [
        Line(text=f"{label}: {value}", source=url)
        for label, value in (
            ("Funder", detail and detail.funder),
            ("Amount", _amounts(row)),
            ("Closes", row.application_closes or ("any time" if row.is_rolling else None)),
            ("Country", row.country),
        )
        if value
    ] + [
        Line(text=f"{r.kind.value.replace('_', ' ')}: {r.quote or r.value}",
             source=r.source_url or url, checked=r.confirmed)
        for r in rules
    ]  # fmt: skip
    missing = [
        words for words, absent in (
            ("The closing date is not recorded", not row.application_closes and not row.is_rolling),
            ("No rule has been read or entered", not rules),
            ("Some rules were read by a machine and not confirmed",
             any(not r.confirmed for r in rules)),
        ) if absent
    ]  # fmt: skip
    return Report(summary=f"What is recorded about {row.name}", lines=lines, warnings=missing)


def _amounts(row: Any) -> str | None:
    if row.funding_min is None and row.funding_max is None:
        return None
    ends = ["?" if v is None else f"{v:,.0f}" for v in (row.funding_min, row.funding_max)]
    return f"{row.funding_currency} {' to '.join(ends)}"


async def grant_eligibility(ctx: Context, given: ForGrant) -> Report:
    row, _, _, result = await ctx.use("grant_programme", given.opportunity_id)
    found = result.as_dict()
    return Report(
        summary=f"{row.name}: {found['outcome'].replace('_', ' ')}. {found['summary']}",
        lines=[
            Line(text=f"{c['finding'].replace('_', ' ')}: {c['reason']}",
                 source=c["source_url"], checked=c["confirmed"])
            for c in found["checks"]
        ],
        warnings=[f"Disclose: {d}" for d in found["disclosures"]],
    )  # fmt: skip


async def grant_preparation(ctx: Context, given: ForApplication) -> Draft:
    from src.grants.applications import Applications

    item = await ctx.use("grant_application", given.application_id)
    warnings = []
    if (item.draft or "").strip():
        warnings.append("There was already a text, so it was left alone")
    else:
        item = await ctx.use("draft_grant", item)
    gaps = Applications(ctx.session, ctx.by, ctx.settings).gaps(item)
    return Draft(
        summary=f"{item.programme}: {len(gaps)} things to do before it can be submitted",
        lines=[Line(text=g) for g in gaps],
        warnings=warnings,
        text=item.draft or "",
    )


async def investor_discovery(ctx: Context, given: ForRound) -> Changes:
    found = await ctx.use("find_investors", given.round_id)
    return Changes(
        summary=f"Found {len(found['created'])} new firms in {len(found['queries'])} searches",
        lines=[Line(text=c["name"], source=c["source_url"], checked=False)
               for c in found["created"]],
        warnings=found["errors"],
        saved={"firms": len(found["created"])},
    )  # fmt: skip


async def investor_research(ctx: Context, given: ForFirm) -> Changes:
    firm, found = await ctx.use("read_investor_site", given.firm_id)
    return Changes(
        summary=f"Read {len(found['pages'])} pages of {firm.name}'s website",
        lines=[Line(text=f"Recorded: {f}", checked=False) for f in found["facts_added"]]
        + [Line(text=f"Published address: {e['address']}", source=e["page_url"])
           for e in found["emails"]],
        warnings=["Compare each new fact with the quoted passage before relying on it"]
        if found["facts_added"] else [],
        saved={"facts": len(found["facts_added"])},
    )  # fmt: skip


async def investor_scoring(ctx: Context, given: ForTarget) -> Changes:
    score = await ctx.use("score_investor", given.target_id)
    brief = await ctx.use("investor_brief", given.target_id)
    name = brief["firm"].name if brief["firm"] else "This investor"
    lines = [
        Line(text=f"{c['label']}: {c['points']} of {c['weight']}. {c['detail']}")
        for c in score["contributions"]
    ]
    return Changes(
        summary=f"{name} scores {brief['target'].fit_score} of 100",
        lines=lines,
        warnings=brief["gaps"],
        saved={"scores": 1},
    )


def _middle(body: str) -> tuple[str, str, str]:
    """The greeting, what we say, and the sign-off with its opt-out line."""
    start = body.index("\n\n") + 2
    end = body.index("\n\nRegards,")
    return body[:start], body[start:end], body[end:]


async def _write_message(ctx: Context, service: Any, message: Any, facts: list[Line], task: str):
    before, said, after = _middle(message.body_text)
    text, writer, warnings = await ctx.write(task, facts, said, limit=1500)
    if text != said:
        await service.edit(message, {"body_text": before + text + after})
    if "[" in text:
        warnings.append("Fill in the parts in square brackets before asking for approval")
    return Draft(
        summary=f"Draft saved for {message.recipient_address}. Nothing has been sent.",
        lines=[f for f in facts if f.checked],
        warnings=warnings,
        text=message.body_text,
        subject=message.subject,
        message_id=message.id,
        written_by=writer,
    )


async def _to_investor(ctx: Context, given: Any, purpose: InvestorPurpose) -> Draft:
    service, message = await ctx.use("draft_to_investor", given.person_id, given.target_id, purpose)
    brief = await ctx.use("investor_brief", given.target_id)
    facts = await ctx.use("company_for_investors") + [
        Line(text=f"The investor's {key.replace('_', ' ')}: {fact.value}", checked=fact.is_verified)
        for key, fact in brief["facts"].items()
    ]
    task = f"Improve this message to an investor. Purpose: {purpose.value.replace('_', ' ')}."
    return await _write_message(ctx, service, message, facts, task)


async def investor_writer(ctx: Context, given: ToInvestor) -> Draft:
    return await _to_investor(ctx, given, given.purpose)


async def investor_follow_up(ctx: Context, given: FollowInvestor) -> Draft:
    return await _to_investor(ctx, given, InvestorPurpose.FOLLOW_UP)


def _reply_report(entry: Any) -> Report:
    kind = classify_reply(entry.summary)
    warnings = []
    if kind != entry.reply_class:
        warnings.append(f"A person recorded it as {entry.reply_class.value.replace('_', ' ')}")
    said = SUGGESTED.get(entry.reply_class)
    return Report(
        summary=f"This reads as {kind.value.replace('_', ' ')}",
        lines=[Line(text=f"They wrote: {entry.summary[:500]}")]
        + ([Line(text=f"Possible answer: {said}")] if said else []),
        warnings=warnings,
    )


async def investor_replies(ctx: Context, given: ForInvestorReply) -> Report:
    return _reply_report(await ctx.use("investor_reply", given.reply_id))


async def customer_replies(ctx: Context, given: ForCustomerReply) -> Report:
    return _reply_report(await ctx.use("customer_reply", given.reply_id))


def _meeting_report(meeting: Any, sheet: dict[str, Any]) -> Report:
    lines = [
        Line(text=f"{title}: {item}", checked=checked)
        for title, key, checked in (
            ("Who", "who", None), ("Known", "known", None), ("Ask", "ask", None),
            ("Open", "open", None), ("We can say", "we_can_say", True),
            ("Do not claim", "do_not_claim", False),
        )
        for item in sheet[key]
    ]  # fmt: skip
    warnings = [] if sheet["deck"] else ["No presentation has been chosen for this meeting"]
    return Report(
        summary=f"{meeting.title}, {meeting.starts_at:%d %b %Y, %H:%M} UTC, "
        f"with {sheet.get('about') or 'an investor'}",
        lines=lines,
        warnings=warnings,
    )


async def investor_meeting_prep(ctx: Context, given: ForInvestorMeeting) -> Report:
    return _meeting_report(*await ctx.use("investor_meeting", given.meeting_id))


async def customer_meeting_prep(ctx: Context, given: ForCustomerMeeting) -> Report:
    return _meeting_report(*await ctx.use("customer_meeting", given.meeting_id))


_SMALL = {"and", "for", "the", "your", "our", "last", "with", "copy", "latest", "document"}


def _key_words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", text.lower())) - _SMALL


async def diligence_assistant(ctx: Context, given: ForTarget) -> Report:
    brief = await ctx.use("investor_brief", given.target_id)
    files = await ctx.use("data_room_files")
    lines, warnings = [], []
    waiting = [d for d in brief["diligence"] if not d.provided_at]
    for request in waiting:
        wanted = _key_words(request.item)
        matches = [f for f in files if wanted & _key_words(f"{f.title} {f.category}")]
        due = f", due {request.due_at:%d %b}" if request.due_at else ""
        if not matches:
            lines.append(Line(text=f"{request.item}{due}: nothing like it is in the data room"))
        for file in matches[:3]:
            cleared = file.access == CLEARED
            lines.append(Line(
                text=f"{request.item}{due}: {file.title} ({file.filename}), "
                     f"{'cleared for investors' if cleared else 'NOT cleared to be shown'}",
            ))  # fmt: skip
            if not cleared:
                warnings.append(f"A person must clear {file.title} before it is shared")
    return Report(
        summary=f"{len(waiting)} requests are open. Matches go by title only; open the file "
        "before sending it.",
        lines=lines,
        warnings=list(dict.fromkeys(warnings)),
    )


def _money(currency: str, value: Any) -> str:
    return f"{currency} {value or 0:,.2f}"


def _round_lines(round_: Any, progress: Any, funnel: dict[str, Any]) -> list[Line]:
    money = round_.currency
    lines = [
        Line(text=f"Target: {_money(money, progress.target_amount)}", checked=True),
        Line(text=f"Money received: {_money(money, progress.received)}", checked=True),
        Line(text=f"Hard commitments, in writing and not yet received: "
                  f"{_money(money, progress.promised)}", checked=True),
        Line(text=f"Soft circles, which are not committed: "
                  f"{_money(money, progress.amounts[CommitmentStatus.SOFT_CIRCLED])}", checked=True),
        Line(text=f"Interest said aloud: {_money(money, progress.amounts[CommitmentStatus.VERBAL])}",
             checked=True),
        Line(text=f"Investors in the round: {progress.total_targets}, still active: "
                  f"{progress.active_targets}", checked=True),
        Line(text=f"Written to: {funnel['written_to']}, answered: {funnel['answered']}",
             checked=True),
    ]  # fmt: skip
    if funnel["median_days_to_meeting"] is not None:
        days = funnel["median_days_to_meeting"]
        lines.append(Line(text=f"Median days from first contact to meeting: {days}", checked=True))
    return lines


async def fundraising_strategy(ctx: Context, given: ForRound) -> Draft:
    round_, progress, funnel = await ctx.use("round_progress", given.round_id)
    lines = _round_lines(round_, progress, funnel)
    stages = {f["stage"]: f["now"] for f in funnel["funnel"]}
    early = sum(stages.get(s.value, 0) for s in (
        TargetStage.DISCOVERED, TargetStage.RESEARCH, TargetStage.QUALIFIED,
        TargetStage.PRIORITISED, TargetStage.READY_TO_CONTACT,
    ))  # fmt: skip
    advice = [
        words for words, applies in (
            ("Record the amount being raised, so progress can be measured.",
             not progress.target_amount),
            ("Add investors to the round before anything else.", not progress.total_targets),
            (f"{early} investors have not been contacted. Research and score them, and write to "
             "the best first.", early),
            ("Few answers so far: look at whom you write to and the first message before "
             "writing to more.",
             funnel["written_to"] and funnel["written_to"] >= 10
             and funnel["answered"] * 10 < funnel["written_to"]),
            ("Turn soft interest into signed commitments: agree documents and a date.",
             progress.soft_committed > progress.promised),
            ("Read why investors passed, and answer the reason that comes up most.",
             funnel["passed"] >= 3),
        ) if applies
    ] or ["The round is moving. Keep each investor's next action dated."]  # fmt: skip
    for reason, times in Counter(r for r in funnel["passed_reasons"] if r).most_common(3):
        lines.append(Line(text=f"Passed ({times}): {reason}"))
    text, writer, warnings = await ctx.write(
        f"Write what to do next in the {round_.name} round, in order of importance, from these "
        "figures. Give advice on the process, not legal, tax or valuation advice.",
        lines, "\n".join(f"{n}. {a}" for n, a in enumerate(advice, 1)),
    )  # fmt: skip
    return Draft(summary=f"{round_.name}: next steps from the recorded figures", lines=lines,
                 warnings=warnings, text=text, written_by=writer)  # fmt: skip


async def investor_update(ctx: Context, given: ForRound) -> Draft:
    round_, _, _ = await ctx.use("round_progress", given.round_id)
    company = await ctx.use("company_for_investors")
    shown = [f for f in company if f.checked]
    finished = await ctx.use("milestones_for_investors")
    baseline = "\n".join(
        [
            "What is finished and can be shown",
            *(
                [f"- {f.text}" for f in finished]
                or ["[List what was completed since the last update, with the evidence.]"]
            ),
            "",
            "Where we stand",
            *([f"- {f.text}" for f in shown] or ["[No company fact has been verified yet.]"]),
            "",
            "What we plan next",
            "[List the next steps, as plans.]",
            "",
            "Where you could help",
            "[Make one specific request.]",
        ]
    )
    text, writer, warnings = await ctx.write(
        "Improve this update to investors.", [*finished, *shown], baseline
    )
    return Draft(
        summary=f"Update for investors in {round_.name}. Money raised is left out on purpose: "
        "add it only once the founder agrees.",
        lines=[*finished, *shown],
        warnings=[
            *warnings,
            "Only verified facts and milestones cleared for investors were used",
        ],
        text=text,
        subject=f"An update from {ctx.settings.company_name}",
        written_by=writer,
    )


# -- sales ---------------------------------------------------------------------


async def lead_discovery(ctx: Context, given: ForSegment) -> Changes:
    found = await ctx.use("find_customers", given.segment_id)
    created = found["created"]
    return Changes(
        summary=f"Found {len(created)} new companies in {len(found['queries'])} searches",
        lines=[Line(text=c["name"], source=c["source_url"], checked=False) for c in created],
        warnings=found["errors"],
        saved={"companies": len(created)},
    )


async def company_research(ctx: Context, given: ForAccount) -> Changes:
    account, found = await ctx.use("read_customer_site", given.account_id)
    return Changes(
        summary=account.research_note or f"Read {account.name}'s website",
        lines=[Line(text="Page read", source=url) for url in found["pages"]],
        warnings=[found["problem"]] if found["problem"] else [],
        saved={"findings": found["new"]},
    )


async def contact_research(ctx: Context, given: ForAccount) -> Report:
    account, people, findings = await ctx.use("customer_contacts", given.account_id)
    held = {(p.email or "").lower() for p in people}
    lines = [
        Line(text=f"Known: {p.full_name}, {p.title or 'role not recorded'}, "
                  f"{p.email or 'no address'}", source=p.source_url)
        for p in people
    ] + [
        Line(text=f"Published {f.kind.value}: {f.value}. {f.context or ''}"[:500],
             source=f.page_url)
        for f in findings
        if f.kind in (FindingKind.EMAIL, FindingKind.PHONE) and f.value.lower() not in held
    ]  # fmt: skip
    decides = any(p.buying_role.value == "decision_maker" for p in people)
    return Report(
        summary=f"{account.name}: {len(people)} contacts recorded",
        lines=lines,
        warnings=([] if decides else ["Nobody is recorded as the person who decides"])
        + ["Names are never guessed from an address, nor addresses from a name"],
    )


async def lead_qualification(ctx: Context, given: ForLead) -> Report:
    lead, weights = await ctx.use("lead_assessment", given.lead_id)
    rated = {a.criterion: a for a in lead.assessments}
    ranked = sorted(weights, key=lambda c: -weights[c])
    missing = [c for c in ranked if weights[c] and c not in rated]
    lines = [
        Line(text=f"{c.value.replace('_', ' ')}: {rated[c].rating} of 5. {rated[c].basis}")
        for c in ranked
        if c in rated
    ] + [Line(text=f"Not assessed yet: {c.value.replace('_', ' ')}, weight {weights[c]}")
         for c in missing]  # fmt: skip
    score = "no score yet" if lead.score is None else f"{lead.score} of 100"
    return Report(
        summary=f"{lead.title}: {score}. " + (
            f"Assess {missing[0].value.replace('_', ' ')} next; it counts most."
            if missing else "Every criterion is assessed."
        ),
        lines=lines,
        warnings=[] if lead.confirmed_budget else ["No budget is confirmed"],
    )  # fmt: skip


async def _to_customer(ctx: Context, given: Any, purpose: SalesPurpose) -> Draft:
    service, message = await ctx.use("draft_to_customer", given.contact_id, given.lead_id, purpose)
    lead, _ = await ctx.use("lead_assessment", given.lead_id)
    facts = await ctx.use("company_for_customers")
    facts += [Line(text=f"What they may need: {t}") for t in (lead.title, lead.use_case) if t]
    task = (
        f"Improve this message to a business customer. Purpose: {purpose.value.replace('_', ' ')}."
    )
    return await _write_message(ctx, service, message, facts, task)


async def sales_writer(ctx: Context, given: ToCustomer) -> Draft:
    return await _to_customer(ctx, given, given.purpose)


async def sales_follow_up(ctx: Context, given: FollowCustomer) -> Draft:
    proposal = given.after == "proposal"
    return await _to_customer(
        ctx, given, SalesPurpose.PROPOSAL_FOLLOW_UP if proposal else SalesPurpose.FOLLOW_UP
    )


async def proposal_assistant(ctx: Context, given: ForDeal) -> Draft:
    held = await ctx.use("deal", given.opportunity_id)
    item, needs, sites = held["deal"], held["needs"], held["sites"]
    lines = [
        Line(text=f"They need: {n.description} ({n.source})", checked=n.can_meet == CanMeet.YES)
        for n in needs
    ] + [
        Line(text=f"Site {s.site_name}: "
                  f"{s.outcome.value.replace('_', ' ') if s.outcome else 'not assessed'}. "
                  f"{s.outcome_note or ''}", checked=bool(s.outcome))
        for s in sites
    ] + [
        Line(text=f"We sell {p.name}: {p.currency} {p.list_price} per {p.unit}", checked=True)
        for p in held["products"] if p.list_price
    ]  # fmt: skip
    warnings = [
        words for words, applies in (
            ("No requirement is recorded", not needs),
            ("Some requirements are not confirmed as possible",
             any(n.can_meet == CanMeet.TO_CHECK for n in needs)),
            ("An essential requirement cannot be met",
             any(n.is_essential and n.can_meet == CanMeet.NO for n in needs)),
            ("No site assessment is finished", not any(s.outcome for s in sites)),
            ("No product has a list price", not any(p.list_price for p in held["products"])),
        ) if applies
    ]  # fmt: skip
    can = [f"- {n.description}" for n in needs if n.can_meet == CanMeet.YES]
    not_yet = [f"- {n.description}" for n in needs if n.can_meet != CanMeet.YES]
    baseline = "\n".join(
        [
            "What you asked for",
            *([f"- {n.description}" for n in needs] or ["[List the requirements.]"]),
            "",
            "What we propose",
            *(can or ["[Describe the work. State only what has been confirmed as possible.]"]),
            "",
            "Not included, or still to be confirmed",
            *(not_yet or ["[Say what is not included.]"]),
            "",
            "Conditions",
            *([f"- {s.outcome_note}" for s in sites if s.outcome] or ["[Site conditions.]"]),
        ]
    )
    text, writer, more = await ctx.write("Improve this scope of work.", lines, baseline)
    return Draft(
        summary=f"Scope for {item.name}. Copy it into a proposal; prices are set there and need "
        "approval before it is issued.",
        lines=lines, warnings=warnings + more, text=text, written_by=writer,
    )  # fmt: skip


async def pipeline_analyst(ctx: Context, given: Nothing) -> Report:
    forecast, deals = await ctx.use("sales_pipeline")
    from datetime import date

    late = [d for d in deals if d.expected_close_on and d.expected_close_on < date.today()]
    lines = [
        Line(
            text=f"{f['stage'].value.replace('_', ' ')}: {f['count']} deals, {f['currency']} "
            f"{f['expected_value']} expected, {f['weighted_value']} weighted by probability"
        )
        for f in forecast
    ] + [Line(text=f"Past its expected close: {d.name}, {d.expected_close_on}") for d in late]
    unvalued = sum(f["without_value"] for f in forecast)
    return Report(
        summary=f"{len(deals)} open deals, {len(late)} past their expected close",
        lines=lines,
        warnings=[f"{unvalued} deals have no value, so the totals are too low"] if unvalued else [],
    )  # fmt: skip


# -- both sides ----------------------------------------------------------------


async def relationship_manager(ctx: Context, given: Quiet) -> Report:
    rows = await ctx.use("quiet_relationships", given.days)
    return Report(
        summary=f"{len(rows)} relationships have been quiet for more than {given.days} days",
        lines=[Line(text=f"{r['name']}: last contact {r['last_at']:%d %b %Y}", source=r["link"])
               for r in rows[:100]],
    )  # fmt: skip


async def task_generator(ctx: Context, given: Nothing) -> Changes:
    counts = await ctx.use("raise_tasks")
    return Changes(
        summary=f"{sum(counts.values())} new tasks. The same cause never raises a second one.",
        lines=[Line(text=f"{k}: {n}") for k, n in counts.items()],
        saved=counts,
    )


async def daily_summary(ctx: Context, given: Nothing) -> Report:
    actions = await ctx.use("my_actions")
    late = sum(a["late"] for a in actions)
    return Report(
        summary=f"{len(actions)} things wait for you, {late} of them late",
        lines=[
            Line(text=f"{'LATE: ' if a['late'] else ''}{a['title']}. {a['why']}", source=a["link"])
            for a in actions[:50]
        ],
    )


async def pipeline_analytics(ctx: Context, given: Nothing) -> Report:
    lines = await ctx.use("pipeline_counts")
    return Report(summary="Where everything stands, by stage", lines=lines)


async def performance_reporting(ctx: Context, given: Nothing) -> Report:
    report = await ctx.use("weekly_figures")
    if report is None:
        return Report(summary="No weekly report has been prepared yet")
    lines = [
        Line(text=f"{section['title']}: {figure['label']} {figure['value']}",
             source=f"#/weekly/{report['id']}")
        for section in report["sections"]
        for figure in section["figures"]
    ]  # fmt: skip
    gaps = [f"{s['title']}: {g}" for s in report["sections"] for g in s["gaps"]]
    return Report(
        summary=f"Figures from the week that ended on {report['week_end']:%d %b %Y}",
        lines=lines,
        warnings=gaps[:20],
    )


F, C = "fundraising", "sales"


async def content_writer(ctx: Context, given: ForContent) -> Draft:
    from src.marketing.service import ContentError, findings

    output, baseline = await ctx.use("content_brief", given.output_id)
    if given.instruction and output.body:
        if ctx.model is None:
            raise ContentError("Changing a text on request needs a language model. Edit it here.")
        baseline = output.body
    run, spec, before = output.run, CHANNELS[output.channel], output.written_by
    version = output.version
    facts = [Line(text=f["text"], source=f["source"], checked=f["checked"]) for f in run.facts]
    facts += [
        Line(text=p["text"], source=p.get("source_url"), checked=bool(p.get("source_url")))
        for p in run.points
    ]
    wishes = [
        f"Write for {spec.label}. {how(output.channel, output.format)} At most {spec.limit} characters.",
        ANGLES[run.angle],
        f"Readers: {run.audience}." if run.audience else "",
        "Start with the reader's problem and mention the company once, near the end.",
        "Start each slide with a line '## Heading', and put the line 'Caption:' before the caption."
        if output.format == "carousel" else "",
        run.instructions or "",
        given.instruction,
    ]  # fmt: skip
    text, writer, warnings = await ctx.write(
        " ".join(w for w in wishes if w), facts, baseline, limit=spec.limit + 2000
    )
    if writer == "template" and baseline == output.body:
        writer = before
    output = await ctx.use("save_content", output.id, version, text, writer, "; ".join(warnings))
    found = findings(output)
    return Draft(
        summary=f"{spec.label}: {output.title}",
        text=text,
        subject=output.title,
        output_id=output.id,
        written_by=writer,
        lines=facts,
        warnings=[*warnings, *found.problems, *found.warnings],
    )


_ALL = (
    Agent("grant-discovery", "Grant discovery", FUNDRAISING, F,
          "Reads one official funding page and saves the programmes on it.",
          ForSource, Changes, grant_discovery, ("read_grant_source",), seconds=180),
    Agent("grant-research", "Grant research", FUNDRAISING, F,
          "Gathers what is recorded about a programme, and what is missing.",
          ForGrant, Report, grant_research, ("grant_programme",)),
    Agent("grant-eligibility", "Grant eligibility", FUNDRAISING, F,
          "Compares each rule of a programme with the company profile.",
          ForGrant, Report, grant_eligibility, ("grant_programme",)),
    Agent("grant-application", "Grant application preparation", FUNDRAISING, F,
          "Writes the first draft of an application and lists what is still missing.",
          ForApplication, Draft, grant_preparation, ("grant_application", "draft_grant")),
    Agent("investor-discovery", "Investor discovery", FUNDRAISING, F,
          "Searches the web for firms that may suit a round. Finds firms, never people.",
          ForRound, Changes, investor_discovery, ("find_investors",), seconds=120),
    Agent("investor-research", "Investor research", FUNDRAISING, F,
          "Reads an investor's own website for what it says it invests in.",
          ForFirm, Changes, investor_research, ("read_investor_site",), seconds=120),
    Agent("investor-scoring", "Investor scoring", FUNDRAISING, F,
          "Scores how well an investor fits, with the reason for every point.",
          ForTarget, Changes, investor_scoring, ("score_investor", "investor_brief")),
    Agent("investor-writer", "Investor outreach writer", FUNDRAISING, F,
          "Drafts a message to an investor from recorded facts.",
          ToInvestor, Draft, investor_writer,
          ("draft_to_investor", "investor_brief", "company_for_investors"), ("outreach",),
          seconds=150),
    Agent("investor-follow-up", "Investor follow-up", FUNDRAISING, F,
          "Drafts a short follow-up to an investor who has not answered.",
          FollowInvestor, Draft, investor_follow_up,
          ("draft_to_investor", "investor_brief", "company_for_investors"), ("outreach",),
          seconds=150),
    Agent("investor-replies", "Investor reply classifier", FUNDRAISING, F,
          "Says what a reply means and what could be answered.",
          ForInvestorReply, Report, investor_replies, ("investor_reply",)),
    Agent("investor-meeting", "Investor meeting preparation", FUNDRAISING, F,
          "Gathers who, what is known, what to ask and what may be claimed.",
          ForInvestorMeeting, Report, investor_meeting_prep, ("investor_meeting",)),
    Agent("diligence", "Due diligence assistant", FUNDRAISING, F,
          "Matches what an investor asked for with files in the data room. Shares nothing.",
          ForTarget, Report, diligence_assistant, ("investor_brief", "data_room_files")),
    Agent("fundraising-strategy", "Fundraising strategy", FUNDRAISING, F,
          "Says what to do next in a round, from its own figures.",
          ForRound, Draft, fundraising_strategy, ("round_progress",), ("pace",), seconds=150),
    Agent("investor-update", "Investor update", FUNDRAISING, F,
          "Drafts an update to investors from verified facts and finished milestones cleared for it.",
          ForRound, Draft, investor_update,
          ("round_progress", "company_for_investors", "milestones_for_investors"),
          ("investor-comms",), seconds=150),
    Agent("lead-discovery", "B2B lead discovery", SALES, C,
          "Searches the web for companies in a market segment.",
          ForSegment, Changes, lead_discovery, ("find_customers",), seconds=120),
    Agent("company-research", "Company research", SALES, C,
          "Reads a company's own website for published addresses, tenders and vendor pages.",
          ForAccount, Changes, company_research, ("read_customer_site",), seconds=120),
    Agent("contact-research", "Contact research", SALES, C,
          "Lists known contacts and what the company publishes. Guesses nothing.",
          ForAccount, Report, contact_research, ("customer_contacts",)),
    Agent("lead-qualification", "Lead qualification", SALES, C,
          "Shows what a lead's score rests on, and what to find out next.",
          ForLead, Report, lead_qualification, ("lead_assessment",)),
    Agent("sales-writer", "Sales outreach writer", SALES, C,
          "Drafts a message to a customer from recorded facts.",
          ToCustomer, Draft, sales_writer,
          ("draft_to_customer", "lead_assessment", "company_for_customers"), seconds=150),
    Agent("sales-replies", "Customer reply classifier", SALES, C,
          "Says what a reply means and what could be answered.",
          ForCustomerReply, Report, customer_replies, ("customer_reply",)),
    Agent("sales-meeting", "Customer meeting preparation", SALES, C,
          "Gathers who, what is known, what to ask and what may be claimed.",
          ForCustomerMeeting, Report, customer_meeting_prep, ("customer_meeting",)),
    Agent("proposal", "Proposal assistant", SALES, C,
          "Drafts a scope of work from recorded requirements and site assessments.",
          ForDeal, Draft, proposal_assistant, ("deal",), seconds=150),
    Agent("sales-follow-up", "Sales follow-up", SALES, C,
          "Drafts a follow-up to a message or a proposal.",
          FollowCustomer, Draft, sales_follow_up,
          ("draft_to_customer", "lead_assessment", "company_for_customers"), seconds=150),
    Agent("sales-pipeline", "Sales pipeline analyst", SALES, C,
          "Sums up open deals by stage, and those past their date.",
          Nothing, Report, pipeline_analyst, ("sales_pipeline",)),
    Agent("content-writer", "Content writer", MARKETING, "marketing",
          "Drafts a post, article, carousel or video script from its brief and recorded facts.",
          ForContent, Draft, content_writer, ("content_brief", "save_content"),
          seconds=150, approved_elsewhere=True),
    Agent("relationships", "Relationship manager", CRM, "agents",
          "Finds people in progress nobody has been in touch with for a while.",
          Quiet, Report, relationship_manager, ("quiet_relationships",)),
    Agent("task-generator", "Task generator", CRM, "agents",
          "Turns due dates, unanswered proposals and stalled deals into tasks.",
          Nothing, Changes, task_generator, ("raise_tasks",)),
    Agent("daily-summary", "Daily action summary", CRM, "agents",
          "Lists what waits for you, late things first.",
          Nothing, Report, daily_summary, ("my_actions",)),
    Agent("pipeline-analytics", "Pipeline analytics", CRM, "agents",
          "Counts investors, grants, leads and deals at each stage.",
          Nothing, Report, pipeline_analytics, ("pipeline_counts",)),
    Agent("performance", "Performance reporting", CRM, "agents",
          "Shows the figures of the latest weekly report you may see.",
          Nothing, Report, performance_reporting, ("weekly_figures",)),
)  # fmt: skip
AGENTS: dict[str, Agent] = {a.key: a for a in _ALL}
