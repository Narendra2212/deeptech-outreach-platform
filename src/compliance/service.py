"""Rules of the compliance register."""

from __future__ import annotations

import calendar
import hashlib
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.models import (
    Applicability,
    Evidence,
    EvidenceKind,
    Filing,
    FilingState,
    Obligation,
)
from src.compliance.starter import STARTER
from src.config.settings import get_settings
from src.core.audit import apply_changes, record
from src.core.enums import WorkPriority, WorkState
from src.core.identity import Principal
from src.core.models import User, WorkItem
from src.core.work import CLOSED, create_task, notify, notify_permission, update_task
from src.database.types import utcnow

#: A rule nobody has checked for this long is shown for checking again.
STALE_AFTER = timedelta(days=365)
MAX_FILE = 15 * 1024 * 1024

#: Changing any of these changes the question the professional answered.
_ASSESSED = ("requirement", "details", "jurisdiction", "authority", "rule", "source_url")


class ComplianceError(ValueError):
    """The register refused the change. The message is shown to the user."""


def _zone() -> ZoneInfo:
    return ZoneInfo(get_settings().company_timezone)


def today() -> date:
    """The company's date. The server's is hours behind it."""
    return datetime.now(_zone()).date()


def add_months(start: date, months: int) -> date:
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    return date(year, month + 1, min(start.day, calendar.monthrange(year, month + 1)[1]))


def next_due(repeats_from: date, every: int, after: date) -> date:
    """The first repeat after a date, counted from the original day of the month."""
    steps = 1
    while (due := add_months(repeats_from, steps * every)) <= after:
        steps += 1
    return due


def dismissed(item: Obligation) -> bool:
    """Whether a professional agreed that this does not apply."""
    return (
        item.applicability == Applicability.DOES_NOT_APPLY
        and item.applicability_reviewed_at is not None
    )


def responsible(item: Obligation) -> int | None:
    """Whoever looks after this, unless their account has been suspended."""
    return item.owner_id if item.owner and item.owner.is_active else None


def current_filing(item: Obligation) -> Filing | None:
    """The earliest one still to do."""
    pending = [f for f in item.filings if f.state != FilingState.COMPLETED]
    return min(pending, key=lambda f: f.due_on, default=None)


def attention(item: Obligation, on: date) -> list[str]:
    """Why somebody should look at this, most pressing first."""
    if dismissed(item):
        return []
    reasons = []
    filing = current_filing(item)
    if filing and filing.due_on < on:
        reasons.append("overdue")
    if item.renews_on and item.renews_on < on:
        reasons.append("expired")
    if filing and on <= filing.due_on <= on + timedelta(days=item.notice_days):
        reasons.append("due_soon")
    if item.renews_on and on <= item.renews_on <= on + timedelta(days=item.notice_days):
        reasons.append("renewal_due")
    if item.applicability == Applicability.UNDETERMINED:
        reasons.append("applicability_undetermined")
    elif item.applicability_reviewed_at is None:
        reasons.append("applicability_not_reviewed")
    if filing and not filing.due_confirmed:
        reasons.append("date_to_confirm")
    if responsible(item) is None:
        reasons.append("no_owner")
    if item.applicability == Applicability.APPLIES:
        if not item.rule or not item.source_url:
            reasons.append("rule_or_source_missing")
        if not filing and not item.renews_on and not item.filings:
            reasons.append("no_date")
        if item.last_verified_on is None or item.last_verified_on < on - STALE_AFTER:
            reasons.append("rule_to_recheck")
    return reasons


def visible(caller: Principal):
    """Obligations a caller may see.

    An outside professional can review but not write, and sees only what they
    were asked to review.
    """
    query = select(Obligation)
    if caller.can("compliance.approve") and not caller.can("compliance.write"):
        query = query.where(Obligation.reviewer_id == caller.user_id)
    return query


class Register:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    # -- finding things --------------------------------------------------------

    async def obligation(self, item_id: int) -> Obligation:
        """One obligation, held so that changes to it run one after another."""
        item = await self.session.scalar(
            visible(self.by)
            .where(Obligation.id == item_id)
            .with_for_update(of=Obligation)
            .execution_options(populate_existing=True)
        )
        if item is None:
            raise LookupError(f"No obligation {item_id}")
        return item

    async def filing(self, filing_id: int) -> Filing:
        parent = await self.session.scalar(
            select(Filing.obligation_id).where(Filing.id == filing_id)
        )
        if parent is None:
            raise LookupError(f"No filing {filing_id}")
        try:
            item = await self.obligation(parent)
        except LookupError:
            raise LookupError(f"No filing {filing_id}") from None
        return next(f for f in item.filings if f.id == filing_id)

    def _in_person(self) -> None:
        if not self.by.verified:
            raise ComplianceError("Sign in with your own account to do this")

    def _log(self, action: str, entity: Any, changes: dict | None = None, reason=None) -> None:
        kind = "filing" if isinstance(entity, Filing) else "obligation"
        record(self.session, self.by, f"compliance.{action}", kind, entity.id, changes, reason)

    # -- obligations --------------------------------------------------------------

    async def _check(self, values: dict[str, Any]) -> None:
        for field, permission, words in (
            ("owner_id", "compliance.write", "be responsible for"),
            ("reviewer_id", "compliance.approve", "review"),
        ):
            if values.get(field) is None:
                continue
            user = await self.session.get(User, values[field])
            if user is None or not user.is_active:
                raise ComplianceError("That person has no active account")
            if permission not in user.permissions:
                raise ComplianceError(f"{user.full_name}'s role cannot {words} compliance items")
        if values.get("needs_review") is False and not self.by.can("compliance.approve"):
            raise ComplianceError("Only someone who can review may switch off the review")
        checked = values.get("last_verified_on")
        if checked and checked > today():
            raise ComplianceError("The rule cannot have been checked in the future")

    async def add(self, values: dict[str, Any]) -> Obligation:
        await self._check(values)
        item = Obligation(filings=[], evidence=[], **values)
        self.session.add(item)
        await self.session.flush()
        self._log("added", item, {"requirement": {"to": item.requirement}})
        return item

    async def change(self, item: Obligation, values: dict[str, Any], version: int) -> None:
        if version != item.version:
            raise ComplianceError("Someone else changed this. Reload and try again.")
        await self._check(values)
        changes = apply_changes(item, values)
        if any(field in changes for field in _ASSESSED):
            self._forget_review(item)
            for filing in item.filings:
                self._reopen(filing)
        if changes:
            self._log("changed", item, changes)
        await self.session.flush()
        await self.sync(item)

    async def add_starter(self) -> int:
        """Add the subjects not yet on the register."""
        held = set(
            await self.session.scalars(
                select(Obligation.starter_key).where(Obligation.starter_key.is_not(None))
            )
        )
        added = 0
        for key, requirement, category, profession, (authority, site) in STARTER:
            if key not in held:
                await self.add(
                    {
                        "starter_key": key,
                        "requirement": requirement,
                        "category": category,
                        "profession": profession,
                        "jurisdiction": "India",
                        "authority": authority,
                        "source_url": site,
                        "next_action": "Find the specific rules and assess whether they apply",
                    }
                )
                added += 1
        return added

    # -- applicability --------------------------------------------------------------

    @staticmethod
    def _forget_review(item: Obligation) -> None:
        item.applicability_review = None
        item.applicability_reviewed_by = None
        item.applicability_reviewed_at = None

    async def assess(self, item: Obligation, value: Applicability, reason: str) -> None:
        old = item.applicability
        item.applicability = value
        item.applicability_reason = reason
        item.assessed_by = self.by.name
        self._forget_review(item)
        for filing in item.filings:
            self._reopen(filing)
        self._log("assessed", item, {"applicability": {"from": old, "to": value}}, reason)
        await self.session.flush()
        if item.reviewer_id and value != Applicability.UNDETERMINED:
            await notify(
                self.session,
                item.reviewer_id,
                kind="compliance",
                message=f"Please review whether this applies: {item.requirement}",
                link=f"#/compliance/items/{item.id}",
                dedupe_key=f"compliance:{item.id}:assessed:{utcnow():%Y%m%d%H%M%S}",
            )
        await self.sync(item)

    async def review_assessment(
        self, item: Obligation, agree: bool, note: str, professional: str | None
    ) -> None:
        if item.applicability == Applicability.UNDETERMINED:
            raise ComplianceError("Nobody has assessed whether this applies yet")
        reviewer = self._reviewer(item, item.assessed_by, professional)
        self._log("assessment_reviewed", item, {"agreed": {"to": agree}}, note)
        if agree:
            item.applicability_reviewed_by = reviewer
            item.applicability_reviewed_at = utcnow()
        else:
            item.applicability = Applicability.UNDETERMINED
            self._forget_review(item)
        item.applicability_review = note
        await self.session.flush()
        await self.sync(item)

    def _reviewer(self, item: Obligation, author: str | None, professional: str | None) -> str:
        """Who the review is by, once it is allowed.

        Either the named reviewer decides here, or someone with authority
        records the written opinion of a professional who has no account.
        """
        self._in_person()
        if author == self.by.name:
            raise ComplianceError("Someone other than the person who prepared it must review it")
        if item.reviewer_id == self.by.user_id:
            return self.by.name
        if not professional:
            raise ComplianceError(
                "You are not the reviewer of this item. To record an outside professional's "
                "opinion, give their name and membership number."
            )
        return f"{professional} (recorded by {self.by.name})"

    # -- filings ----------------------------------------------------------------------

    async def _free(self, item: Obligation, due_on: date, but: Filing | None = None) -> None:
        if any(f.due_on == due_on and f is not but for f in item.filings):
            raise ComplianceError(f"This already has an entry due on {due_on}")

    async def schedule(self, item: Obligation, due_on: date, period: str | None) -> Filing:
        await self._free(item, due_on)
        filing = Filing(obligation=item, due_on=due_on, period=period)
        if item.repeats_from is None:
            item.repeats_from = due_on
        self.session.add(filing)
        await self.session.flush()
        self._log("scheduled", filing, {"due_on": {"to": due_on}})
        await self.sync(item)
        return filing

    async def reschedule(self, filing: Filing, due_on: date, period: str | None, why: str) -> None:
        """Set or confirm the date. The one way a worked-out date becomes a real one."""
        if filing.state == FilingState.COMPLETED:
            raise ComplianceError("This is finished and can no longer change")
        await self._free(filing.obligation, due_on, but=filing)
        changes = apply_changes(filing, {"due_on": due_on, "period": period, "due_confirmed": True})
        if changes:
            self._log("date_set", filing, changes, why)
            self._reopen(filing)
        await self.session.flush()
        await self.sync(filing.obligation)

    @staticmethod
    def _reopen(filing: Filing) -> None:
        """What was reviewed has changed, so the review no longer stands."""
        if filing.state in (FilingState.PREPARED, FilingState.REVIEWED):
            filing.state = FilingState.OPEN
            filing.prepared_by = filing.prepared_at = None
            filing.reviewed_by = filing.reviewed_at = filing.review_note = None

    async def prepare(self, filing: Filing, note: str) -> None:
        """Hand the work to the reviewer."""
        item = filing.obligation
        if filing.state != FilingState.OPEN:
            raise ComplianceError(f"This is already {filing.state.value}")
        if item.applicability != Applicability.APPLIES:
            raise ComplianceError("First record that this applies to the company, and why")
        if not filing.due_confirmed:
            raise ComplianceError("First confirm the due date with the authority's notice")
        filing.state = FilingState.PREPARED
        filing.prepared_by, filing.prepared_at = self.by.name, utcnow()
        filing.preparation_note = note
        filing.review_note = None
        self._log("prepared", filing, reason=note)
        await self.session.flush()
        if item.needs_review and item.reviewer_id:
            await notify(
                self.session,
                item.reviewer_id,
                kind="compliance",
                message=f"Ready for your review: {item.requirement}, due {filing.due_on}",
                link=f"#/compliance/items/{item.id}",
                dedupe_key=f"compliance:{filing.id}:prepared:{filing.prepared_at:%Y%m%d%H%M%S}",
            )

    async def review(
        self, filing: Filing, agree: bool, note: str, professional: str | None
    ) -> None:
        if filing.state != FilingState.PREPARED:
            raise ComplianceError("This has not been handed over for review")
        item = filing.obligation
        reviewer = self._reviewer(item, filing.prepared_by, professional)
        self._log("reviewed", filing, {"agreed": {"to": agree}}, note)
        if agree:
            filing.state = FilingState.REVIEWED
            filing.reviewed_by, filing.reviewed_at = reviewer, utcnow()
        else:
            self._reopen(filing)
        filing.review_note = note
        await self.session.flush()
        if item.owner_id:
            answer = "Reviewed" if agree else "Changes asked for"
            await notify(
                self.session,
                item.owner_id,
                kind="compliance",
                message=f"{answer}: {item.requirement}, due {filing.due_on}",
                link=f"#/compliance/items/{item.id}",
                dedupe_key=f"compliance:{filing.id}:reviewed:{utcnow():%Y%m%d%H%M%S}",
            )

    async def complete(self, filing: Filing, submitted_on: date, reference: str) -> Filing | None:
        """Record that a person submitted it. Returns the next one, if it repeats."""
        self._in_person()
        item = filing.obligation
        needed = FilingState.REVIEWED if item.needs_review else FilingState.PREPARED
        if filing.state == FilingState.COMPLETED:
            raise ComplianceError("This is already finished")
        if filing.state not in (needed, FilingState.REVIEWED):
            raise ComplianceError(
                "This has not been reviewed yet" if item.needs_review else "First prepare it"
            )
        if submitted_on > today():
            raise ComplianceError("The submission date is in the future")
        if not any(
            e.filing_id == filing.id
            and e.kind == EvidenceKind.ACKNOWLEDGEMENT
            and e.withdrawn_at is None
            for e in item.evidence
        ):
            raise ComplianceError("Attach the acknowledgement first")
        filing.state = FilingState.COMPLETED
        filing.submitted_on, filing.reference = submitted_on, reference
        filing.completed_by, filing.completed_at = self.by.name, utcnow()
        self._log("completed", filing, {"reference": {"to": reference}})

        following = None
        if item.recurs_every_months:
            due = next_due(
                item.repeats_from or filing.due_on, item.recurs_every_months, filing.due_on
            )
            if all(f.due_on < due for f in item.filings):
                following = Filing(obligation=item, due_on=due, due_confirmed=False)
                self.session.add(following)
        await self.session.flush()
        await self.sync(item)
        return following

    # -- evidence -------------------------------------------------------------------------

    async def attach(
        self,
        item: Obligation,
        *,
        title: str,
        kind: EvidenceKind,
        filing_id: int | None,
        location: str | None = None,
        filename: str | None = None,
        content: bytes | None = None,
    ) -> Evidence:
        filing = next((f for f in item.filings if f.id == filing_id), None)
        if filing_id is not None and filing is None:
            raise ComplianceError("That entry belongs to a different item")
        if kind == EvidenceKind.ACKNOWLEDGEMENT and filing is None:
            raise ComplianceError("An acknowledgement belongs to one dated entry")
        if content is not None and not content:
            raise ComplianceError("The file is empty")
        entry = Evidence(
            obligation_id=item.id,
            filing_id=filing_id,
            kind=kind,
            title=title,
            location=location,
            filename=filename,
            content=content,
            size=len(content) if content else None,
            sha256=hashlib.sha256(content).hexdigest() if content else None,
            added_by=self.by.name,
        )
        item.evidence.append(entry)
        # Papers the reviewer has not seen. An acknowledgement comes afterwards.
        if filing and kind == EvidenceKind.SUPPORTING:
            self._reopen(filing)
        await self.session.flush()
        about = {"evidence": {"to": title}, "sha256": {"to": entry.sha256}}
        self._log("evidence_added", item, about)
        return entry

    async def withdraw(self, item: Obligation, evidence_id: int, reason: str) -> None:
        entry = next((e for e in item.evidence if e.id == evidence_id), None)
        if entry is None:
            raise LookupError(f"No evidence {evidence_id}")
        filing = next((f for f in item.filings if f.id == entry.filing_id), None)
        if filing and filing.state == FilingState.COMPLETED:
            raise ComplianceError("Evidence of a finished entry stays on file")
        if entry.withdrawn_at is None:
            entry.withdrawn_at, entry.withdrawn_reason = utcnow(), reason
            if filing and entry.kind == EvidenceKind.SUPPORTING:
                self._reopen(filing)
            self._log("evidence_withdrawn", item, {"evidence": {"from": entry.title}}, reason)
        await self.session.flush()

    # -- reminders ----------------------------------------------------------------------------

    async def sync(self, item: Obligation) -> None:
        """Make the owner's tasks agree with the register."""
        on = today()
        for filing in item.filings:
            key = f"compliance:{filing.id}"
            task = await self.session.scalar(select(WorkItem).where(WorkItem.dedupe_key == key))
            done = filing.state == FilingState.COMPLETED
            wanted = (
                not done
                and not dismissed(item)
                and filing.due_on <= on + timedelta(days=item.notice_days)
            )
            if wanted:
                values = {
                    "title": f"{item.requirement}, due {filing.due_on}"[:500],
                    "assignee_id": responsible(item),
                    "due_at": end_of(filing.due_on),
                }
                if task is None:
                    await create_task(
                        self.session,
                        by=self.by,
                        dedupe_key=key,
                        kind="compliance",
                        description="Closes by itself when the register entry is completed.",
                        priority=WorkPriority.HIGH,
                        subject_type="obligation",
                        subject_id=str(item.id),
                        **values,
                    )
                    continue
                if task.state in CLOSED:
                    values["state"] = WorkState.READY
                await update_task(self.session, task, values, by=self.by, from_source=True)
            elif task and task.state not in CLOSED:
                state = WorkState.COMPLETED if done else WorkState.CANCELLED
                values = {"state": state, "completion_evidence": filing.reference}
                await update_task(self.session, task, values, by=self.by, from_source=True)


def date_of(moment: datetime) -> date:
    """The company's date at a moment kept as naive UTC."""
    return moment.replace(tzinfo=UTC).astimezone(_zone()).date()


def end_of(day: date) -> datetime:
    """The end of a day in the company's time, as naive UTC."""
    return datetime.combine(day, time(23, 59), _zone()).astimezone(UTC).replace(tzinfo=None)


async def sweep(session: AsyncSession) -> dict[str, int]:
    """Raise tasks and notices for what is coming up. Safe to run any number of times."""
    on = today()
    register = Register(session, Principal(name="compliance-reminders"))
    counts = {"tasks": 0, "renewals": 0, "escalated": 0}
    waiting = select(Filing.obligation_id).where(Filing.state != FilingState.COMPLETED)
    items = await session.scalars(
        select(Obligation).where(or_(Obligation.id.in_(waiting), Obligation.renews_on.is_not(None)))
    )
    tasks = select(func.count()).select_from(WorkItem).where(WorkItem.kind == "compliance")
    before = await session.scalar(tasks)
    for item in items.unique().all():
        await register.sync(item)
        if dismissed(item):
            continue
        link = f"#/compliance/items/{item.id}"
        if item.renews_on and item.renews_on <= on + timedelta(days=item.notice_days):
            word = "Expired" if item.renews_on < on else "Expires"
            notice = {
                "kind": "compliance",
                "message": f"{word} {item.renews_on}: {item.requirement}",
                "link": link,
                "dedupe_key": f"compliance:{item.id}:{word}:{item.renews_on}",
            }
            owner = responsible(item)
            if owner and word == "Expires":
                counts["renewals"] += await notify(session, owner, **notice)
            else:
                counts["renewals"] += await notify_permission(session, "compliance.write", **notice)
        filing = current_filing(item)
        # Overdue, or coming up with nobody to do it, is everyone's business.
        if filing and (
            filing.due_on < on
            or (
                responsible(item) is None and filing.due_on <= on + timedelta(days=item.notice_days)
            )
        ):
            word = "Overdue since" if filing.due_on < on else "No one is responsible for this, due"
            counts["escalated"] += await notify_permission(
                session,
                "compliance.write",
                kind="compliance",
                message=f"{word} {filing.due_on}: {item.requirement}",
                link=link,
                dedupe_key=f"compliance:{filing.id}:{word[:7]}:{filing.due_on}",
            )
    counts["tasks"] = await session.scalar(tasks) - before
    return counts
