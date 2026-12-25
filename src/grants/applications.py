"""Grant applications: from a discovered programme to money received and spent.

Nothing here submits anything. The platform prepares an application, has it
approved, and records what a person did on the funder's own portal.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.company.profile import CompanyProfile, load_profile
from src.config.constants import OpportunityType
from src.config.settings import Settings
from src.core.approvals import ApprovalService
from src.core.audit import apply_changes, record
from src.core.enums import WorkPriority
from src.core.identity import Principal
from src.core.models import ApprovalRequest
from src.core.work import create_task
from src.database.models import Opportunity
from src.database.types import utcnow
from src.grants.extraction import ExtractedGrant
from src.grants.matching import CompanyEligibility, EligibilityResult, assess_grant
from src.grants.models import (
    GrantApplication,
    GrantBudgetLine,
    GrantDetail,
    GrantExpense,
    GrantMilestone,
    GrantRequirement,
    GrantState,
)
from src.grants.rules import country_name
from src.sales.outreach import verified_claims

SUBMIT = "grant.submit"
#: The rules must have been checked with the funder this recently.
VERIFIED_WITHIN = timedelta(days=30)
OPEN = (GrantState.PREPARING, GrantState.PENDING_APPROVAL)
RUNNING = (GrantState.AWARDED,)


class GrantError(ValueError):
    """The application's records do not allow this."""


# -- what discovery found ------------------------------------------------------


def grant_of(row: Opportunity) -> ExtractedGrant:
    """The extraction as it was stored, unresolved fields included."""
    held = (row.raw_data or {}).get("grant") or {}
    return ExtractedGrant(
        name=row.name,
        source_url=row.application_url or row.website or "",
        country=row.country if row.country != "unknown" else None,
        description=row.description,
        funding_min=Decimal(held["funding_min"]) if held.get("funding_min") else None,
        funding_max=Decimal(held["funding_max"]) if held.get("funding_max") else None,
        currency=held.get("currency"),
        deadline=row.application_closes,
        is_rolling=bool(row.is_rolling),
        trl_min=held.get("trl_min"),
        trl_max=held.get("trl_max"),
        eligibility=row.eligibility,
        sectors=tuple(row.sectors or ()),
        unresolved=tuple(held.get("unresolved") or ()),
    )


def company_profile(
    settings: Settings, profile: CompanyProfile | None = None
) -> CompanyEligibility:
    known = profile or CompanyProfile()
    return CompanyEligibility(
        country=known.value("country", settings.company_country),
        sectors=tuple(known.value("sectors", settings.company_sectors)),
        trl_level=known.value("trl", settings.company_trl),
    )


def assess(
    row: Opportunity, settings: Settings, profile: CompanyProfile | None = None
) -> EligibilityResult:
    """How relevant a programme is. Whether we may apply is :mod:`src.grants.eligibility`."""
    company = company_profile(settings, profile)
    grant = grant_of(row)
    # The country is the funder's. It says nothing about who may apply, so it
    # counts towards relevance at home and against nothing abroad.
    if country_name(grant.country or "") != country_name(company.country):
        grant = replace(grant, country=None)
    else:
        grant = replace(grant, country=company.country)
    return assess_grant(grant, company)


async def save_discovered(
    session: AsyncSession, grants: Iterable[ExtractedGrant], settings: Settings
) -> dict[str, int]:
    """Keep what a crawl found. A person's verified record is never overwritten."""
    counts = {"new": 0, "updated": 0, "kept": 0}
    profile = await load_profile(session, settings)
    for grant in grants:
        if not grant.source_url:
            continue
        url = grant.source_url[:500]
        row = await session.scalar(
            select(Opportunity).where(
                Opportunity.opportunity_type == OpportunityType.GRANT,
                Opportunity.application_url == url,
            )
        )
        if row is not None and row.is_verified:
            counts["kept"] += 1
            continue
        if row is None:
            row = Opportunity(
                slug=await _slug(session, grant.name),
                opportunity_type=OpportunityType.GRANT,
                application_url=url,
                is_verified=False,
            )
            session.add(row)
            counts["new"] += 1
        else:
            counts["updated"] += 1
        row.name = grant.name[:500]
        row.country = (grant.country or "unknown")[:100]
        row.sectors = [str(s) for s in grant.sectors]
        row.website = url
        row.description = grant.description
        row.eligibility = grant.eligibility
        row.application_closes = grant.deadline
        row.is_rolling = grant.is_rolling
        row.funding_min = float(grant.funding_min) if grant.funding_min else None
        row.funding_max = float(grant.funding_max) if grant.funding_max else None
        row.funding_currency = grant.currency or "INR"
        # The exact amounts and the gaps. The float columns are for old lists.
        row.raw_data = {"grant": grant.as_dict()}
        row.last_scraped_at = utcnow()
        row.opportunity_score = assess(row, settings, profile).score
        await session.flush()
    return counts


async def _slug(session: AsyncSession, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:440] or "grant"
    slug, number = base, 1
    while await session.scalar(select(Opportunity.id).where(Opportunity.slug == slug)):
        number += 1
        slug = f"{base}-{number}"
    return slug


#: Closing dates sit next to the conditions on many pages, but are not one.
_DATE_LINE_RE = re.compile(
    r"(application |submission )?(deadline|closing date|last date|cut-off date)\b", re.I
)


def requirements_in(text: str | None) -> list[str]:
    """The separate conditions in an eligibility passage, in the funder's words."""
    parts = re.split(
        r"[\n\r•●▪]+|(?<=[.;])\s+(?=[A-Z(0-9])|\s(?=\(?[0-9ivx]{1,4}[).]\s)", text or ""
    )
    found = []
    for part in parts:
        clean = re.sub(r"^[\s\-–*]*(?:\(?[0-9ivxa-e]{1,4}[).]\s*)?", "", part).strip(" ;")
        if _DATE_LINE_RE.match(clean):
            continue
        if len(clean) >= 15 and clean not in found:
            found.append(clean[:2000])
    return found[:40]


def _company_lines(profile: CompanyProfile) -> list[str]:
    """Statements about the company. One nobody has verified is marked for checking."""
    said = (
        ("incorporated_on", "Incorporated on {}"),
        ("state", "Based in {}"),
        ("dpiit_recognised", "Recognised as a startup by DPIIT"),
        ("udyam_registered", "Registered as an MSME (Udyam)"),
        ("incubator", "Incubated at {}"),
        ("stage", "Stage: {}"),
        ("product", "Product: {}"),
    )
    lines = []
    for key, words in said:
        known = profile.get(key)
        if known is None or known.value is False:
            continue
        line = "- " + words.format(str(known.value).replace("_", " "))
        lines.append(line if known.verified else f"{line} [Verify this in the company profile]")
    return lines or ["[Describe the company: incorporation and registrations.]"]


def _support_lines(profile: CompanyProfile) -> list[str]:
    known = profile.get("prior_support")
    if known is None:
        return ["[State any earlier grants or assistance, or that there were none.]"]
    if not known.value:
        return ["None."]
    return [
        f"- {s['currency']} {s['amount']} from {s['source']}"
        + (f", {s['programme']}" if s.get("programme") else "")
        + (f", for {s['purpose']}" if s.get("purpose") else "")
        + (f", received on {s['received_on']}" if s.get("received_on") else "")
        for s in known.value
    ]


# -- one application -------------------------------------------------------------


class Applications:
    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings

    def _log(
        self, item: GrantApplication, action: str, changes: Any = None, why: str | None = None
    ):
        record(self.session, self.by, f"grant.{action}", "grant_application", item.id, changes, why)

    async def _saved(self, item: GrantApplication) -> GrantApplication:
        await self.session.flush()
        await self.session.refresh(item)
        return item

    async def get(self, application_id: int) -> GrantApplication:
        item = await self.session.get(GrantApplication, application_id)
        if item is None:
            raise LookupError(f"No grant application {application_id}")
        return item

    async def start(
        self, opportunity: Opportunity | None = None, **values: Any
    ) -> GrantApplication:
        """Begin an application, carrying over what discovery recorded."""
        conditions: list[str] = []
        if opportunity is not None:
            existing = await self.session.scalar(
                select(GrantApplication.id).where(
                    GrantApplication.opportunity_id == opportunity.id,
                    GrantApplication.state.not_in([GrantState.WITHDRAWN, GrantState.REJECTED]),
                )
            )
            if existing:
                raise GrantError(f"Application {existing} is already being made for this grant")
            grant = grant_of(opportunity)
            detail = await self.session.get(GrantDetail, opportunity.id)
            conditions = requirements_in(grant.eligibility)
            values = {
                "programme": grant.name,
                "funder": (detail and detail.funder) or "To be confirmed from the official page",
                "source_url": grant.source_url or None,
                "closes_on": grant.deadline,
                **({"currency": grant.currency} if grant.currency else {}),
                **{k: v for k, v in values.items() if v is not None},
                "opportunity_id": opportunity.id,
            }
        if not values.get("source_url"):
            raise GrantError("Give the funder's official page")
        values.setdefault("owner_id", self.by.user_id)
        item = GrantApplication(
            **values,
            checklist=[GrantRequirement(text=c) for c in conditions],
            budget=[],
            milestones=[],
            expenses=[],
        )
        self.session.add(item)
        await self.session.flush()
        self._log(item, "started")
        if item.closes_on:
            await create_task(
                self.session,
                by=self.by,
                title=f"Finish the application: {item.programme}"[:500],
                description="Leave time for approval, and for the funder's portal being slow.",
                kind="grant",
                priority=WorkPriority.HIGH,
                assignee_id=item.owner_id,
                due_at=datetime.combine(item.closes_on, datetime.min.time()) - timedelta(days=3),
                subject_type="grant_application",
                subject_id=str(item.id),
                dedupe_key=f"grant:{item.id}:deadline",
            )
        return await self._saved(item)

    def _preparing(self, item: GrantApplication) -> None:
        if item.state != GrantState.PREPARING:
            raise GrantError(f"This application is {item.state.value.replace('_', ' ')}")

    async def update(self, item: GrantApplication, values: dict) -> GrantApplication:
        # Who looks after it can change at any time; its content cannot.
        if set(values) - {"owner_id", "project"}:
            self._preparing(item)
        changes = apply_changes(item, values)
        if changes:
            self._log(item, "saved", changes)
        return await self._saved(item)

    # -- checklist and budget --------------------------------------------------

    async def add_requirement(
        self, item: GrantApplication, text: str, is_mandatory: bool = True
    ) -> GrantApplication:
        self._preparing(item)
        item.checklist.append(GrantRequirement(text=text, is_mandatory=is_mandatory))
        self._log(item, "requirement_added", {"text": {"to": text}})
        return await self._saved(item)

    def _requirement(self, item: GrantApplication, requirement_id: int) -> GrantRequirement:
        return _one(item.checklist, requirement_id, "requirement")

    async def meet(
        self, item: GrantApplication, requirement_id: int, evidence: str | None
    ) -> GrantApplication:
        """Record how a condition is met, or clear that with no evidence."""
        self._preparing(item)
        entry = self._requirement(item, requirement_id)
        entry.evidence = (evidence or "").strip() or None
        entry.met_by = self.by.name if entry.evidence else None
        entry.met_at = utcnow() if entry.evidence else None
        self._log(item, "requirement_met", {"requirement": {"to": entry.text}}, entry.evidence)
        return await self._saved(item)

    async def remove_requirement(
        self, item: GrantApplication, requirement_id: int
    ) -> GrantApplication:
        self._preparing(item)
        entry = self._requirement(item, requirement_id)
        self._log(item, "requirement_removed", {"text": {"from": entry.text}})
        await self.session.delete(entry)
        return await self._saved(item)

    async def set_budget(
        self, item: GrantApplication, lines: list[tuple[str, Decimal]]
    ) -> GrantApplication:
        self._preparing(item)
        if len({c.strip().lower() for c, _ in lines}) < len(lines):
            raise GrantError("Each category can appear once")
        for line in list(item.budget):
            await self.session.delete(line)
        await self.session.flush()
        for category, amount in lines:
            self.session.add(
                GrantBudgetLine(application_id=item.id, category=category.strip(), amount=amount)
            )
        self._log(item, "budget_set", {c: {"to": a} for c, a in lines})
        return await self._saved(item)

    # -- the text -----------------------------------------------------------------

    async def prepare_draft(self, item: GrantApplication) -> GrantApplication:
        """A first draft from recorded facts. Gaps are marked, never filled in."""
        self._preparing(item)
        if (item.draft or "").strip():
            raise GrantError("There is already a draft. Clear it first to start again.")
        claims = await verified_claims(self.session)
        profile = await load_profile(self.session, self.settings)
        lines = [
            f"Application to {item.funder}: {item.programme}",
            f"Applicant: {profile.value('legal_name', self.settings.company_name)}",
            "",
            "1. The company",
            *_company_lines(profile),
            "[Describe the team.]",
            "",
            "2. The technology",
            *([f"- {c}" for c in claims] or ["[No product claim has been verified yet.]"]),
            f"Technology readiness level: {profile.value('trl') or '[not recorded]'}",
            "",
            "3. The problem and the proposed work",
            "[State the problem, the work, and how success will be measured.]",
            "",
            "4. How each condition is met",
            *(f"- {r.text}\n  {r.evidence or '[Not yet shown]'}" for r in item.checklist),
            "",
            "5. Budget",
            *(f"- {b.category}: {item.currency} {b.amount}" for b in item.budget),
            f"Total requested: {item.currency} {item.amount_requested or '[not set]'}",
            "",
            "6. Earlier public support",
            *_support_lines(profile),
        ]
        item.draft = "\n".join(lines)
        self._log(item, "draft_prepared")
        return await self._saved(item)

    def gaps(self, item: GrantApplication, *, today: date | None = None) -> list[str]:
        """What stands between this and being ready to submit."""
        today = today or date.today()
        found = []
        if not item.last_verified_on or today - item.last_verified_on > VERIFIED_WITHIN:
            found.append(
                "Check the rules and closing date on the funder's page, and record the date"
            )
        if item.closes_on and item.closes_on < today:
            found.append(f"It closed on {item.closes_on}")
        if not item.checklist:
            found.append("List the funder's conditions")
        missing = [r for r in item.checklist if r.is_mandatory and not r.evidence]
        if missing:
            found.append(f"{len(missing)} mandatory conditions have no evidence")
        if not item.amount_requested:
            found.append("Set the amount requested")
        elif item.budget and sum(b.amount for b in item.budget) != item.amount_requested:
            total = sum(b.amount for b in item.budget)
            found.append(f"The budget adds up to {total}, not {item.amount_requested}")
        if not item.budget:
            found.append("Set the budget")
        if not (item.draft or "").strip():
            found.append("Write the application text")
        elif re.search(r"\[[A-Z][^\]]*\]|\[not ", item.draft):
            found.append("Fill in the parts of the text in square brackets")
        return found

    # -- submission ------------------------------------------------------------------

    def _content(self, item: GrantApplication) -> dict[str, Any]:
        return {
            "programme": item.programme,
            "funder": item.funder,
            "source_url": item.source_url,
            "currency": item.currency,
            "amount_requested": item.amount_requested,
            "draft": item.draft,
            "budget": [[b.category, b.amount] for b in item.budget],
            "conditions": [[r.text, r.is_mandatory, r.evidence] for r in item.checklist],
        }

    async def request_approval(self, item: GrantApplication) -> ApprovalRequest:
        self._preparing(item)
        if gaps := self.gaps(item):
            raise GrantError("Not ready. " + "; ".join(gaps))
        request = await ApprovalService(self.session).request(
            action=SUBMIT,
            permission="fundraising.approve",
            subject_type="grant_application",
            subject_id=item.id,
            content=self._content(item),
            summary=f"Submit to {item.funder}: {item.programme}",
            by=self.by,
            amount=item.amount_requested,
            currency=item.currency,
        )
        item.state = GrantState.PENDING_APPROVAL
        await self._saved(item)
        return request

    async def reopen(self, item: GrantApplication) -> GrantApplication:
        """Back to editing. An approval of the old content no longer matches."""
        if item.state != GrantState.PENDING_APPROVAL:
            raise GrantError("Only an application waiting for approval can be reopened")
        item.state = GrantState.PREPARING
        self._log(item, "reopened")
        return await self._saved(item)

    async def record_submission(
        self, item: GrantApplication, *, submitted_on: date, reference: str, acknowledgement: str
    ) -> GrantApplication:
        """A person submitted it on the funder's portal; keep the proof."""
        if item.state != GrantState.PENDING_APPROVAL:
            raise GrantError("Have it approved first")
        _not_future(submitted_on)
        await ApprovalService(self.session).consume(
            action=SUBMIT,
            subject_type="grant_application",
            subject_id=item.id,
            content=self._content(item),
        )
        item.state = GrantState.SUBMITTED
        item.submitted_on, item.reference = submitted_on, reference
        item.acknowledgement = acknowledgement
        self._log(item, "submitted", {"reference": {"to": reference}}, acknowledgement)
        await create_task(
            self.session,
            by=self.by,
            title=f"Check the status of {item.programme}"[:500],
            description=f"Submitted on {submitted_on} with reference {reference}.",
            kind="grant",
            assignee_id=item.owner_id,
            due_at=utcnow() + timedelta(days=21),
            subject_type="grant_application",
            subject_id=str(item.id),
            dedupe_key=f"grant:{item.id}:status",
        )
        return await self._saved(item)

    async def clarify(
        self, item: GrantApplication, question: str, answer_by: date | None
    ) -> GrantApplication:
        """The funder has asked something."""
        if item.state not in (GrantState.SUBMITTED, GrantState.CLARIFICATION):
            raise GrantError("Only a submitted application can be asked about")
        item.state = GrantState.CLARIFICATION
        due = datetime.combine(answer_by, datetime.min.time()) if answer_by else utcnow()
        await create_task(
            self.session,
            by=self.by,
            title=f"Answer the funder about {item.programme}"[:500],
            description=question,
            kind="grant",
            priority=WorkPriority.HIGH,
            assignee_id=item.owner_id,
            due_at=due,
            subject_type="grant_application",
            subject_id=str(item.id),
        )
        self._log(item, "clarification", None, question)
        return await self._saved(item)

    async def clarified(self, item: GrantApplication, answer: str) -> GrantApplication:
        if item.state != GrantState.CLARIFICATION:
            raise GrantError("The funder has not asked anything")
        item.state = GrantState.SUBMITTED
        self._log(item, "clarified", None, answer)
        return await self._saved(item)

    async def decide(
        self,
        item: GrantApplication,
        outcome: GrantState,
        note: str,
        *,
        amount_awarded: Decimal | None = None,
        agreement: str | None = None,
    ) -> GrantApplication:
        """Record what happened to it."""
        if outcome == GrantState.WITHDRAWN:
            if item.state not in (*OPEN, GrantState.SUBMITTED, GrantState.CLARIFICATION):
                raise GrantError(f"An application that is {item.state.value} cannot be withdrawn")
        elif outcome in (GrantState.AWARDED, GrantState.REJECTED):
            if item.state not in (GrantState.SUBMITTED, GrantState.CLARIFICATION):
                raise GrantError("Record the submission first")
        else:
            raise GrantError(f"{outcome.value} is not an outcome")
        if outcome == GrantState.AWARDED:
            if not amount_awarded or not (agreement or "").strip():
                raise GrantError("Record the amount awarded and where the agreement is filed")
            item.amount_awarded, item.agreement = amount_awarded, agreement
        item.state, item.outcome_note = outcome, note
        self._log(item, outcome.value, {"amount_awarded": {"to": amount_awarded}}, note)
        return await self._saved(item)

    # -- after the award ---------------------------------------------------------------

    def _awarded(self, item: GrantApplication) -> None:
        if item.state != GrantState.AWARDED:
            raise GrantError("This is for a grant that has been awarded")

    async def add_milestone(
        self, item: GrantApplication, *, title: str, due_on: date, amount: Decimal | None
    ) -> GrantApplication:
        self._awarded(item)
        planned = sum(m.amount or 0 for m in item.milestones) + (amount or 0)
        if planned > item.amount_awarded:
            raise GrantError(
                f"The instalments would come to {planned}, over the {item.amount_awarded} awarded"
            )
        milestone = GrantMilestone(title=title, due_on=due_on, amount=amount)
        item.milestones.append(milestone)
        await self.session.flush()
        await create_task(
            self.session,
            by=self.by,
            title=f"{item.programme}: {title}"[:500],
            description="Complete it and record the evidence the funder asks for.",
            kind="grant",
            assignee_id=item.owner_id,
            due_at=datetime.combine(due_on, datetime.min.time()),
            subject_type="grant_application",
            subject_id=str(item.id),
            dedupe_key=f"grant-milestone:{milestone.id}",
        )
        self._log(item, "milestone_added", {title: {"to": due_on}})
        return await self._saved(item)

    async def complete_milestone(
        self, item: GrantApplication, milestone_id: int, evidence: str, completed_on: date
    ) -> GrantApplication:
        self._awarded(item)
        entry = _one(item.milestones, milestone_id, "milestone")
        if entry.completed_on:
            raise GrantError("This milestone is already complete")
        _not_future(completed_on)
        entry.completion_evidence, entry.completed_on = evidence, completed_on
        self._log(item, "milestone_completed", {entry.title: {"to": completed_on}}, evidence)
        return await self._saved(item)

    async def receive(
        self,
        item: GrantApplication,
        milestone_id: int,
        *,
        amount: Decimal,
        received_on: date,
        bank_reference: str,
    ) -> GrantApplication:
        """An instalment reached the bank. The ledger entry itself is made in ERPNext."""
        self._awarded(item)
        entry = _one(item.milestones, milestone_id, "milestone")
        if entry.received_on:
            raise GrantError("This instalment is already recorded")
        _not_future(received_on)
        already = sum(m.received_amount or 0 for m in item.milestones)
        if already + amount > item.amount_awarded:
            raise GrantError("That is more than was awarded")
        entry.received_amount, entry.received_on = amount, received_on
        entry.bank_reference = bank_reference
        self._log(item, "instalment_received", {"amount": {"to": amount}}, bank_reference)
        return await self._saved(item)

    async def spend(
        self,
        item: GrantApplication,
        *,
        budget_line_id: int,
        amount: Decimal,
        spent_on: date,
        document: str,
    ) -> GrantApplication:
        """Charge a purchase to the grant. Overspending a line is refused."""
        self._awarded(item)
        _not_future(spent_on)
        line = _one(item.budget, budget_line_id, "budget line")
        used = sum(e.amount for e in item.expenses if e.budget_line_id == line.id)
        if used + amount > line.amount:
            raise GrantError(
                f"{line.category} has {line.amount - used} left. Agree a change with the funder "
                "before spending more on it."
            )
        document = document.strip()
        taken = await self.session.scalar(
            select(GrantExpense.application_id).where(GrantExpense.document == document)
        )
        if taken:
            raise GrantError(f"{document} is already charged to grant application {taken}")
        try:
            async with self.session.begin_nested():
                self.session.add(
                    GrantExpense(
                        application_id=item.id,
                        budget_line_id=line.id,
                        amount=amount,
                        spent_on=spent_on,
                        document=document,
                        recorded_by=self.by.name,
                    )
                )
        except IntegrityError as exc:
            raise GrantError(f"{document} is already charged to a grant") from exc
        self._log(item, "expense_recorded", {line.category: {"to": amount}}, document)
        return await self._saved(item)

    async def close(self, item: GrantApplication, note: str) -> GrantApplication:
        """The funder has accepted the final report."""
        self._awarded(item)
        unfinished = [m.title for m in item.milestones if not m.completed_on]
        if unfinished:
            raise GrantError(f"Still to complete: {', '.join(unfinished)}")
        item.state, item.outcome_note = GrantState.CLOSED, note
        self._log(item, "closed", None, note)
        return await self._saved(item)

    def utilisation(self, item: GrantApplication) -> dict[str, Any]:
        """Money in and out, by budget line. The basis for a utilisation statement."""
        received = sum((m.received_amount or Decimal(0) for m in item.milestones), Decimal(0))
        spent = sum((e.amount for e in item.expenses), Decimal(0))
        lines = []
        for line in item.budget:
            used = sum((e.amount for e in item.expenses if e.budget_line_id == line.id), Decimal(0))
            lines.append(
                {
                    "id": line.id,
                    "category": line.category,
                    "budget": str(line.amount),
                    "spent": str(used),
                    "left": str(line.amount - used),
                }
            )
        return {
            "awarded": str(item.amount_awarded) if item.amount_awarded is not None else None,
            "received": str(received),
            "spent": str(spent),
            "unspent_of_received": str(received - spent),
            "lines": lines,
        }


def _one(items: list, item_id: int, what: str) -> Any:
    found = next((i for i in items if i.id == item_id), None)
    if found is None:
        raise LookupError(f"No {what} {item_id} on this application")
    return found


def _not_future(day: date) -> None:
    # A day's grace: the company's date can be ahead of the server's.
    if day > date.today() + timedelta(days=1):
        raise GrantError("That date is in the future")


async def summary(session: AsyncSession) -> dict[str, Any]:
    """The grant pipeline: how many are in each state and what money is involved."""
    rows = await session.execute(
        select(
            GrantApplication.state,
            GrantApplication.currency,
            func.count(),
            func.sum(GrantApplication.amount_requested),
            func.sum(GrantApplication.amount_awarded),
        ).group_by(GrantApplication.state, GrantApplication.currency)
    )
    return {
        "states": [
            {
                "state": state.value,
                "currency": currency,
                "count": count,
                "requested": str(requested or 0),
                "awarded": str(awarded or 0),
            }
            for state, currency, count, requested, awarded in rows
        ]
    }
