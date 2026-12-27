"""Investors: who they are, what they invest in, and working a round."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.compliance.service import today
from src.config.constants import (
    TARGET_STAGE_ORDER,
    TERMINAL_TARGET_STAGES,
    ClaimStatus,
    CommitmentStatus,
    DispatchStatus,
    InvestmentStage,
    MeetingStatus,
    RoundStatus,
    TargetStage,
    TaskStatus,
)
from src.config.settings import Settings
from src.core.audit import apply_changes, json_safe, record
from src.core.identity import Principal
from src.core.work import create_task
from src.database.models import (
    Commitment,
    DiligenceRequest,
    FundraisingRound,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
    OutreachMessage,
    PipelineEvent,
    ResearchClaim,
    ResearchSource,
    SendLedger,
    WarmIntroduction,
)
from src.database.types import utcnow
from src.investors.models import InvestorActivity
from src.investors.pipeline import InvalidTransitionError, PipelineService
from src.investors.research.discovery import (
    InvestorDiscoveryService,
    _is_aggregator,
)
from src.investors.scoring import score_investor_fit
from src.sales.enums import ActivityKind, Confidence, LawfulBasis, ReplyClass
from src.sales.pipeline import normalize_domain, normalize_name
from src.startups.collector import _host, _is_publisher
from src.utils.site import SiteError, around, published_emails, read_site

LISTS = {"sectors", "stages", "geographies", "portfolio", "related_portfolio"}
AMOUNTS = {"cheque_min", "cheque_max"}
FACTS = (
    LISTS | AMOUNTS
    | {"thesis", "strategic_value", "last_investment_on", "contact_route", "application_process"}
)  # fmt: skip

#: How sure a matched word makes us.
WORD_MATCH = Decimal("0.40")

_SECTOR_WORDS = (
    "drones", "drone", "robotics", "deep tech", "deeptech", "artificial intelligence", "hardware",
    "aerospace", "defence", "defense", "space", "manufacturing", "industrial", "climate",
    "logistics", "semiconductors", "mobility", "construction", "infrastructure", "energy", "iot",
    "enterprise", "saas", "fintech", "healthcare", "consumer", "agritech",
)  # fmt: skip
_STAGE_WORDS = {
    "pre-seed": "pre_seed",
    "pre seed": "pre_seed",
    "seed": "seed",
    "series a": "series_a",
    "series b": "series_b",
    "series c": "series_c",
    "growth stage": "growth",
}
_INVESTOR_RE = re.compile(
    r"\b(ventures?|capital|funds?|invest\w*|angels?|accelerators?|vc)\b", re.I
)

#: Commitments move forward one way. Money received is never un-received here.
_COMMITMENT_MOVES = {
    CommitmentStatus.VERBAL: {
        CommitmentStatus.SOFT_CIRCLED,
        CommitmentStatus.HARD,
        CommitmentStatus.SIGNED,
        CommitmentStatus.WITHDRAWN,
    },
    CommitmentStatus.SOFT_CIRCLED: {
        CommitmentStatus.HARD,
        CommitmentStatus.SIGNED,
        CommitmentStatus.WITHDRAWN,
    },
    CommitmentStatus.HARD: {CommitmentStatus.SIGNED, CommitmentStatus.WITHDRAWN},
    CommitmentStatus.SIGNED: {CommitmentStatus.WIRED, CommitmentStatus.WITHDRAWN},
    CommitmentStatus.WIRED: set(),
    CommitmentStatus.WITHDRAWN: set(),
}
#: Where an investor stands once their money reaches each step.
_STAGE_OF = {
    CommitmentStatus.SOFT_CIRCLED: TargetStage.SOFT_CIRCLE,
    CommitmentStatus.HARD: TargetStage.COMMITTED,
    CommitmentStatus.SIGNED: TargetStage.DOCUMENTATION,
    CommitmentStatus.WIRED: TargetStage.CLOSED,
}
#: Stages that claim something about money, and the records that would show it.
_NEEDS = {
    TargetStage.SOFT_CIRCLE: (
        {"soft_circled", "hard", "signed", "wired"}, "Record the amount they expect to invest first"
    ),
    TargetStage.COMMITTED: ({"hard", "signed", "wired"}, "Record their written commitment first"),
    TargetStage.DOCUMENTATION: ({"signed", "wired"}, "Record their signed agreement first"),
    TargetStage.CLOSED: ({"wired"}, "Record the money received first"),
}  # fmt: skip
_ROUND_MOVES = {
    RoundStatus.PLANNING: {RoundStatus.ACTIVE, RoundStatus.CLOSED},
    RoundStatus.ACTIVE: {RoundStatus.PAUSED, RoundStatus.CLOSED},
    RoundStatus.PAUSED: {RoundStatus.ACTIVE, RoundStatus.CLOSED},
    RoundStatus.CLOSED: set(),
}


class InvestorError(ValueError):
    """The records do not allow this."""


@dataclass(frozen=True)
class Fact:
    """One thing recorded about an investor, with where it came from."""

    id: int
    value: Any
    status: ClaimStatus
    source_url: str | None
    excerpt: str | None
    observed_at: datetime | None
    confidence: Decimal | None = None

    @property
    def is_verified(self) -> bool:
        return self.status == ClaimStatus.VERIFIED


async def known_facts(session: AsyncSession, firm_id: int) -> dict[str, Fact]:
    """The best current claim for each field. A verified one beats a newer one."""
    rows = await session.execute(
        select(ResearchClaim, ResearchSource)
        .outerjoin(ResearchSource, ResearchSource.id == ResearchClaim.source_id)
        .where(
            ResearchClaim.entity_type == "firm",
            ResearchClaim.entity_id == firm_id,
            ResearchClaim.status.in_([ClaimStatus.ASSERTED, ClaimStatus.VERIFIED]),
        )
        .order_by(ResearchClaim.id)
    )
    best: dict[str, Fact] = {}
    for claim, source in rows:
        fact = Fact(
            id=claim.id,
            value=(claim.value_json or {}).get("value"),
            status=claim.status,
            source_url=source.canonical_url if source else None,
            excerpt=(claim.value_json or {}).get("excerpt"),
            observed_at=claim.observed_at,
            confidence=claim.confidence,
        )
        held = best.get(claim.field)
        if held is None or fact.is_verified or not held.is_verified:
            best[claim.field] = fact
    return best


def _clean(field: str, value: Any) -> Any:
    if field not in FACTS:
        raise InvestorError(f"{field} is not something recorded about investors")
    if field in LISTS:
        items = value.split(",") if isinstance(value, str) else value
        items = [str(v).strip() for v in items if str(v).strip()]
        if field not in ("portfolio", "related_portfolio"):
            items = [v.lower() for v in items]
        if field == "stages":
            items = [v.replace(" ", "_").replace("-", "_") for v in items]
            wrong = set(items) - {s.value for s in InvestmentStage}
            if wrong:
                raise InvestorError(f"Not a funding stage: {', '.join(sorted(wrong))}")
        if not items:
            raise InvestorError("Give at least one")
        return list(dict.fromkeys(items))
    if field in AMOUNTS:
        try:
            amount = Decimal(str(value).replace(",", ""))
        except InvalidOperation as exc:
            raise InvestorError(f"{value!r} is not an amount") from exc
        if not amount.is_finite() or amount < 0:
            raise InvestorError("The amount must be zero or more")
        return str(amount)
    if field == "last_investment_on":
        try:
            day = date.fromisoformat(str(value).strip())
        except ValueError as exc:
            raise InvestorError("Give the date as year-month-day") from exc
        if day > today():
            raise InvestorError("That date has not happened yet")
        return day.isoformat()
    if not str(value).strip():
        raise InvestorError("Give the text")
    return str(value).strip()


class InvestorDesk:
    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings
        self.pipeline = PipelineService(session)

    def note(
        self,
        *,
        firm_id: int | None,
        summary: str,
        kind: ActivityKind = ActivityKind.NOTE,
        **links: Any,
    ) -> InvestorActivity:
        entry = InvestorActivity(
            firm_id=firm_id, summary=summary, kind=kind, actor=self.by.name, **links
        )
        self.session.add(entry)
        return entry

    # -- firms and people -------------------------------------------------

    async def similar(self, name: str, website: str | None = None) -> Sequence[InvestorFirm]:
        condition = InvestorFirm.normalized_name == normalize_name(name)
        if website:
            host = normalize_domain(website)
            condition = condition | InvestorFirm.website.in_(
                [f"https://{host}", f"https://www.{host}", f"http://{host}", host]
            )
        return (await self.session.scalars(select(InvestorFirm).where(condition))).all()

    async def create_firm(self, *, allow_similar: bool = False, **values: Any) -> InvestorFirm:
        if not (values.get("source_url") or (values.get("evidence") or "").strip()):
            raise InvestorError("Give the source: a link, or a note of how this is known")
        if values.get("website"):
            values["website"] = f"https://{normalize_domain(values['website'])}"
        similar = await self.similar(values["name"], values.get("website"))
        if similar and not allow_similar:
            raise InvestorError(
                f"{similar[0].name} (investor {similar[0].id}) looks like the same firm. Use it, "
                "or confirm that this one is separate."
            )
        firm = InvestorFirm(normalized_name=normalize_name(values["name"]), **values)
        self.session.add(firm)
        await self.session.flush()
        record(self.session, self.by, "investor.created", "investor_firm", firm.id)
        return firm

    async def update_firm(self, firm: InvestorFirm, values: dict) -> InvestorFirm:
        if values.get("website"):
            values["website"] = f"https://{normalize_domain(values['website'])}"
        if "name" in values:
            values["normalized_name"] = normalize_name(values["name"])
        return await self._save(firm, values, "investor", "investor_firm")

    async def save_person(self, person: InvestorPerson | None, values: dict) -> InvestorPerson:
        creating = person is None
        person = person or InvestorPerson(firm_id=values.pop("firm_id", None))

        def after(name: str) -> Any:
            return values.get(name, getattr(person, name))

        if values.get("work_email"):
            values["work_email"] = values["work_email"].strip().lower()
        basis = after("lawful_basis") or LawfulBasis.NONE
        note = (after("lawful_basis_note") or "").strip()
        if after("work_email") and not (after("source_url") or note):
            raise InvestorError("Say where this email address came from")
        if basis == LawfulBasis.PUBLISHED_BUSINESS_CONTACT and not after("source_url"):
            raise InvestorError("Give the page where the address is published")
        if basis in (LawfulBasis.CONSENT, LawfulBasis.EXISTING_RELATIONSHIP) and not note:
            raise InvestorError("Record how and when consent or the relationship arose")
        if "work_email" in values and values["work_email"] != person.work_email:
            values["email_invalid_at"] = None
            if values["work_email"] and await self.session.scalar(
                select(InvestorPerson.id).where(
                    InvestorPerson.work_email == values["work_email"],
                    InvestorPerson.id != (person.id or 0),
                )
            ):
                raise InvestorError("Someone else already has this email address")
        if "full_name" in values:
            values["normalized_name"] = " ".join(values["full_name"].lower().split())
        if creating:
            for name in ("full_name", "normalized_name"):
                setattr(person, name, values[name])
            self.session.add(person)
        return await self._save(person, values, "investor_person", "investor_person")

    async def _save(self, item: Any, values: dict, label: str, entity: str) -> Any:
        changes = apply_changes(item, values)
        await self.session.flush()
        if changes:
            record(self.session, self.by, f"{label}.saved", entity, item.id, changes)
        return item

    # -- what is known about them -------------------------------------------

    async def add_fact(
        self,
        firm: InvestorFirm,
        field: str,
        value: Any,
        *,
        source_url: str,
        excerpt: str | None = None,
        confidence: str = "0.50",
    ) -> ResearchClaim:
        value = _clean(field, value)
        source = await self.session.scalar(
            select(ResearchSource).where(ResearchSource.canonical_url == source_url)
        )
        if source is None:
            source = ResearchSource(
                canonical_url=source_url, source_type="web_page", retrieved_at=utcnow()
            )
            self.session.add(source)
        source.retrieved_at = utcnow()
        await self.session.flush()
        claim = ResearchClaim(
            entity_type="firm",
            entity_id=firm.id,
            field=field,
            value_json={"value": value, "excerpt": (excerpt or "")[:500] or None},
            source_id=source.id,
            confidence=Decimal(confidence),
            observed_at=utcnow(),
            status=ClaimStatus.ASSERTED,
        )
        self.session.add(claim)
        await self.session.flush()
        record(
            self.session,
            self.by,
            "investor.fact_added",
            "investor_firm",
            firm.id,
            {field: {"to": value}, "source_url": {"to": source_url}},
        )
        return claim

    async def judge_fact(self, claim: ResearchClaim, status: ClaimStatus) -> ResearchClaim:
        """A person confirms a fact against its source, or rejects it."""
        if status == ClaimStatus.VERIFIED:
            if claim.source_id is None:
                raise InvestorError("A fact without a source cannot be verified")
            for other in await self.session.scalars(
                select(ResearchClaim).where(
                    ResearchClaim.entity_type == claim.entity_type,
                    ResearchClaim.entity_id == claim.entity_id,
                    ResearchClaim.field == claim.field,
                    ResearchClaim.id != claim.id,
                    ResearchClaim.status == ClaimStatus.VERIFIED,
                )
            ):
                other.status = ClaimStatus.STALE
        before, claim.status = claim.status, status
        claim.confidence = Decimal("0.95") if status == ClaimStatus.VERIFIED else Decimal("0.10")
        await self.session.flush()
        record(
            self.session,
            self.by,
            "investor.fact_judged",
            f"investor_{claim.entity_type}",
            claim.entity_id,
            {claim.field: {"from": before, "to": status}},
        )
        return claim

    async def research(self, firm: InvestorFirm, *, read: Any = read_site) -> dict[str, Any]:
        """Read the firm's own website for what it says it invests in.

        Matches words, so everything found is unverified until a person has
        looked at the quoted passage. Addresses are listed, never assigned to a
        person.
        """
        if not firm.website:
            raise InvestorError("Record the firm's website first")
        domain = normalize_domain(firm.website)
        try:
            pages = await read(domain)
        except SiteError as exc:
            firm.researched_at, firm.research_note = utcnow(), str(exc)[:2000]
            await self.session.flush()
            raise
        firm.researched_at, firm.research_note = utcnow(), None
        found: dict[str, tuple[list[str], str, str]] = {}
        for page in pages:
            lowered = page.text.lower()
            if not _INVESTOR_RE.search(lowered):
                continue
            for field, words in (("sectors", _SECTOR_WORDS), ("stages", tuple(_STAGE_WORDS))):
                for word in words:
                    match = re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", lowered)
                    if match is None:
                        continue
                    values, _, _ = found.setdefault(
                        field, ([], page.url, around(page.text, *match.span()))
                    )
                    value = _STAGE_WORDS.get(word, word) if field == "stages" else word
                    if value not in values:
                        values.append(value)
        held = await known_facts(self.session, firm.id)
        added = []
        for field, (values, url, excerpt) in found.items():
            now = held.get(field)
            # A passage that was read beats a word that was matched.
            if now and (now.is_verified or now.value == values or now.confidence > WORD_MATCH):
                continue
            await self.add_fact(
                firm, field, values, source_url=url, excerpt=excerpt, confidence=str(WORD_MATCH)
            )
            added.append(field)
        emails = [
            {"address": address, "page_url": page.url, "context": context}
            for address, (page, context) in published_emails(pages, domain).items()
        ]
        if emails:
            listed = "; ".join(f"{e['address']} ({e['page_url']})" for e in emails)
            self.note(firm_id=firm.id, summary=f"Published on their website: {listed}")
        record(
            self.session,
            self.by,
            "investor.researched",
            "investor_firm",
            firm.id,
            {"pages": {"to": [p.url for p in pages]}, "facts": {"to": added}},
        )
        await self.session.flush()
        return {"pages": [p.url for p in pages], "facts_added": added, "emails": emails}

    # -- finding and importing ------------------------------------------------

    async def discover(
        self, round_: FundraisingRound, search: Any, *, max_queries: int = 6
    ) -> dict[str, Any]:
        """Search for firms that may suit a round. Finds firms, never people."""
        if not round_.sectors:
            raise InvestorError("Record the round's sectors first, so there is something to match")
        stage = round_.stage.value.replace("_", " ")
        place = round_.country or "India"
        queries = [
            q
            for sector in round_.sectors
            for q in (f"{sector} {stage} venture capital {place}", f"{sector} investors {place}")
        ]
        created, errors = [], []
        skipped = {"not_an_investor_site": 0, "already_known": 0}
        for query in queries[:max_queries]:
            try:
                hits = await search.search(query, num_results=10)
            except Exception as exc:  # noqa: BLE001 - one failed query is reported, not fatal
                errors.append(f"{query}: {type(exc).__name__}")
                continue
            for hit in hits:
                name = InvestorDiscoveryService._fund_name_from(hit.title or "", hit.url)
                if (
                    not name
                    or _is_aggregator(hit.url)
                    or _is_publisher(hit.url)
                    or not _INVESTOR_RE.search(f"{hit.title} {_host(hit.url)}")
                ):
                    skipped["not_an_investor_site"] += 1
                    continue
                if await self.similar(name, _host(hit.url)):
                    skipped["already_known"] += 1
                    continue
                firm = await self.create_firm(
                    name=name,
                    website=_host(hit.url),
                    investor_type="unknown",
                    source_url=hit.url,
                    evidence=f"Search result for {query!r}: {hit.snippet or hit.title}",
                    confidence=Confidence.UNVERIFIED,
                )
                await self.add_target(round_, firm_id=firm.id, stage=TargetStage.DISCOVERED)
                created.append({"id": firm.id, "name": firm.name, "source_url": hit.url})
        return {
            "queries": queries[:max_queries],
            "queries_not_run": max(0, len(queries) - max_queries),
            "created": created,
            "skipped": skipped,
            "errors": errors,
        }

    async def import_csv(
        self, text: str, *, source: str, commit: bool, round_: FundraisingRound | None = None
    ) -> dict[str, Any]:
        """Check a CSV of investors and, if asked, add the valid rows.

        Several rows may name the same firm, one per person.
        """
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
        headers = [h.strip().lower() for h in reader.fieldnames or []]
        if "firm" not in headers:
            raise InvestorError(f"The file needs a 'firm' column; it has: {', '.join(headers)}")
        rows, firms, people = [], 0, 0
        for number, raw in enumerate(reader, start=2):
            row = {
                (k or "").strip().lower(): v.strip()
                for k, v in raw.items()
                if isinstance(v, str) and v.strip()
            }
            problem = None
            point = await self.session.begin_nested()
            try:
                added = await self._import_row(row, f"Imported from {source}, row {number}", round_)
                firms, people = firms + added[0], people + added[1]
                await point.commit()
            except ValueError as exc:
                await point.rollback()
                problem = str(exc)
            rows.append({"row": number, "name": row.get("firm"), "problem": problem})
        result = {
            "rows": rows,
            "valid": sum(r["problem"] is None for r in rows),
            "ignored_columns": sorted(set(headers) - IMPORT_COLUMNS),
            "firms": firms,
            "people": people,
        }
        if commit:
            record(
                self.session,
                self.by,
                "investors.imported",
                "import",
                source[:140],
                {"firms": {"to": firms}, "people": {"to": people}},
            )
        else:
            # The same work as the real thing, then undone, so the preview is honest.
            await self.session.rollback()
        return result

    async def _import_row(
        self, row: dict[str, str], origin: str, round_: FundraisingRound | None
    ) -> tuple[int, int]:
        if not row.get("firm"):
            raise InvestorError("No firm name")
        long = [k for k, v in row.items() if len(v) > (3000 if k == "evidence" else 300)]
        if long:
            raise InvestorError(f"Too long: {', '.join(long)}")
        url = row.get("source_url")
        if url and not re.match(r"https?://", url):
            raise InvestorError("source_url must be a web link")
        evidence = row.get("evidence") or origin
        known = await self.similar(row["firm"], row.get("website"))
        firm = known[0] if known else None
        if firm is None:
            firm = await self.create_firm(
                name=row["firm"],
                website=row.get("website"),
                investor_type=row.get("type") or "unknown",
                headquarters=row.get("headquarters"),
                source_url=url,
                evidence=evidence,
            )
        elif not row.get("person"):
            raise InvestorError(f"Already have {firm.name} ({firm.id})")
        facts = {f: row[f] for f in FACTS if row.get(f)}
        if facts and not url:
            raise InvestorError("Give source_url for what the firm invests in")
        for field, value in facts.items():
            await self.add_fact(firm, field, value, source_url=url)
        person_id = None
        if row.get("person"):
            full_name = row["person"]
            if await self.session.scalar(
                select(InvestorPerson.id).where(
                    InvestorPerson.firm_id == firm.id,
                    InvestorPerson.normalized_name == " ".join(full_name.lower().split()),
                )
            ):
                raise InvestorError(f"Already have {full_name} at {firm.name}")
            email = row.get("email")
            if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                raise InvestorError(f"{email} is not an email address")
            person = await self.save_person(
                None,
                {
                    "firm_id": firm.id,
                    "full_name": full_name,
                    "title": row.get("title"),
                    "work_email": email,
                    "linkedin_url": row.get("linkedin"),
                    "source_url": url,
                    "evidence": evidence,
                    # Where the address came from. The basis is for a person to record.
                    "lawful_basis_note": None if url else origin,
                },
            )
            person_id = person.id
        if round_ and not known:
            await self.add_target(round_, firm_id=firm.id)
        return int(not known), int(person_id is not None)

    # -- the round ----------------------------------------------------------

    async def move_round(
        self, round_: FundraisingRound, status: RoundStatus, reason: str | None
    ) -> FundraisingRound:
        if status not in _ROUND_MOVES[round_.status]:
            raise InvestorError(f"A round that is {round_.status.value} cannot be {status.value}")
        if status == RoundStatus.ACTIVE and not round_.target_amount:
            raise InvestorError("Set the amount being raised first")
        if status == RoundStatus.CLOSED and not (reason or "").strip():
            raise InvestorError("Say how the round ended")
        before, round_.status = round_.status, status
        if status == RoundStatus.ACTIVE and not round_.opened_on:
            round_.opened_on = date.today()
        if status == RoundStatus.CLOSED:
            round_.closed_on = date.today()
        await self.session.flush()
        record(
            self.session,
            self.by,
            "round.status",
            "fundraising_round",
            round_.id,
            {"status": {"from": before, "to": status}},
            reason,
        )
        return round_

    async def add_target(
        self, round_: FundraisingRound, *, firm_id: int | None = None, person_id: int | None = None,
        **values: Any,
    ) -> InvestorTarget:  # fmt: skip
        exists = await self.session.scalar(
            select(InvestorTarget.id).where(
                InvestorTarget.round_id == round_.id,
                InvestorTarget.firm_id.is_not_distinct_from(firm_id),
                InvestorTarget.person_id.is_not_distinct_from(person_id),
            )
        )
        if exists:
            raise InvestorError("This investor is already a target in the round")
        target = InvestorTarget(
            round_id=round_.id,
            firm_id=firm_id,
            person_id=person_id,
            **{"stage": TargetStage.RESEARCH, **values},
        )
        self.session.add(target)
        await self.session.flush()
        record(self.session, self.by, "target.created", "investor_target", target.id)
        return target

    async def move(
        self,
        target: InvestorTarget,
        stage: TargetStage,
        reason: str | None = None,
        *,
        allow_regression: bool = False,
    ) -> PipelineEvent:
        if stage in _NEEDS:
            states, missing = _NEEDS[stage]
            if not await self.session.scalar(
                select(Commitment.id).where(
                    Commitment.target_id == target.id, Commitment.status.in_(states)
                )
            ):
                raise InvestorError(missing)
        event = await self.pipeline.transition(
            target, stage, actor=self.by.name, reason=reason, allow_regression=allow_regression
        )
        record(
            self.session,
            self.by,
            "target.stage",
            "investor_target",
            target.id,
            {"stage": {"from": event.from_stage, "to": stage}},
            reason,
        )
        return event

    async def advance(self, target: InvestorTarget | None, stage: TargetStage, why: str) -> None:
        """Move forward if that is forward. Never back, and never out of an end."""
        if target is None or target.is_terminal:
            return
        if _rank(target.stage) < _rank(stage):
            await self.move(target, stage, why)

    async def score(self, target: InvestorTarget) -> dict[str, Any]:
        """Score fit from recorded facts, and store the explanation."""
        round_ = await self.session.get(FundraisingRound, target.round_id)
        firm_id = target.firm_id
        if firm_id is None and target.person_id:
            person = await self.session.get(InvestorPerson, target.person_id)
            firm_id = person.firm_id
        facts = await known_facts(self.session, firm_id or 0)
        intros = await self.session.scalars(
            select(WarmIntroduction).where(
                WarmIntroduction.target_id == target.id, WarmIntroduction.declined_at.is_(None)
            )
        )
        people = await self.session.scalars(
            select(InvestorPerson).where(
                InvestorPerson.id == target.person_id
                if target.person_id
                else InvestorPerson.firm_id == firm_id
            )
        )
        firm = await self.session.get(InvestorFirm, firm_id or 0)
        value = {k: f.value for k, f in facts.items()}
        result = score_investor_fit(
            {
                "investor_type": firm.investor_type if firm else "angel",
                "thesis": value.get("thesis"),
                "portfolio": value.get("portfolio"),
                "related_portfolio": value.get("related_portfolio"),
                "strategic_value": value.get("strategic_value"),
                "last_investment_on": value.get("last_investment_on"),
                "reachable_people": sum(
                    bool(p.work_email)
                    and p.email_invalid_at is None
                    and p.lawful_basis != LawfulBasis.NONE
                    for p in people
                ),
                "sectors": value.get("sectors"),
                "investment_stages": value.get("stages"),
                "geographies": value.get("geographies"),
                "ticket_size_min": value.get("cheque_min"),
                "ticket_size_max": value.get("cheque_max"),
                "claim_count": len(facts),
                # Only what a person has checked counts as evidenced.
                "evidenced_claim_count": sum(f.is_verified for f in facts.values()),
                "warm_introductions": [
                    {"connector_name": i.connector_name, "strength": i.strength} for i in intros
                ],
            },
            {
                "stage": round_.stage.value,
                "country": round_.country,
                "minimum_check": round_.minimum_check,
                "maximum_check": round_.maximum_check,
            },
        )
        target.fit_score, target.fit_rationale = result.score, result.rationale
        await self.session.flush()
        return result.as_dict()

    async def rank(self, round_: FundraisingRound) -> int:
        count = 0
        for target in await self.pipeline.targets_for_round(round_.id):
            if not target.is_terminal:
                await self.score(target)
                count += 1
        record(self.session, self.by, "round.ranked", "fundraising_round", round_.id)
        return count

    # -- introductions -------------------------------------------------------

    async def ask_introduction(self, intro: WarmIntroduction, sender: str) -> None:
        """A task to ask the connector by hand, with a suggested text."""
        target = await self.session.get(InvestorTarget, intro.target_id)
        firm = await self.session.get(InvestorFirm, target.firm_id or 0)
        name = firm.name if firm else "the investor"
        company = self.settings.company_name
        intro.requested_at = intro.requested_at or utcnow()
        await create_task(
            self.session,
            by=self.by,
            title=f"Ask {intro.connector_name} to introduce us to {name}"[:500],
            description=(
                f"Suggested text:\nWould you be comfortable introducing me to {name}? {company} "
                "develops industrial drones and is raising a round. I can send a short note you "
                f"could forward. If it is not a good moment, that is no problem.\n\n{sender}"
            ),
            kind="introduction",
            assignee_id=self.by.user_id,
            due_at=utcnow() + timedelta(days=2),
            subject_type="investor_target",
            subject_id=str(target.id),
            acceptance_criteria="Asked, and the answer recorded against the introduction.",
            dedupe_key=f"intro:{intro.id}",
        )
        await self.advance(target, TargetStage.INTRO_REQUESTED, f"Asked {intro.connector_name}")
        record(self.session, self.by, "introduction.requested", "warm_introduction", intro.id)

    async def answer_introduction(self, intro: WarmIntroduction, made: bool, note: str) -> None:
        if intro.introduced_at or intro.declined_at:
            raise InvestorError("The answer to this introduction is already recorded")
        target = await self.session.get(InvestorTarget, intro.target_id)
        if made:
            intro.introduced_at = utcnow()
            await self.advance(
                target, TargetStage.READY_TO_CONTACT, f"Introduced by {intro.connector_name}"
            )
        else:
            intro.declined_at = utcnow()
        self.note(
            firm_id=target.firm_id,
            target_id=target.id,
            summary=f"{intro.connector_name} "
            + ("introduced us" if made else "did not introduce us")
            + f": {note}",
        )
        record(
            self.session,
            self.by,
            "introduction.answered",
            "warm_introduction",
            intro.id,
            {"introduced": {"to": made}},
            note,
        )
        await self.session.flush()

    # -- meetings --------------------------------------------------------------

    async def schedule(
        self, target: InvestorTarget, *, starts_at: datetime, ends_at: datetime, **values: Any
    ) -> InvestorMeeting:
        if ends_at <= starts_at:
            raise InvestorError("The meeting must end after it starts")
        meeting = InvestorMeeting(
            target_id=target.id,
            round_id=target.round_id,
            starts_at=starts_at,
            ends_at=ends_at,
            status=MeetingStatus.CONFIRMED,
            **values,
        )
        self.session.add(meeting)
        await self.session.flush()
        await create_task(
            self.session,
            by=self.by,
            title=f"Prepare for {meeting.title}"[:500],
            description="Read the investor brief on their page, and agree who says what.",
            kind="meeting",
            assignee_id=self.by.user_id,
            due_at=starts_at - timedelta(days=1),
            subject_type="investor_target",
            subject_id=str(target.id),
            dedupe_key=f"investor-meeting:{meeting.id}",
        )
        await self.advance(target, TargetStage.MEETING, meeting.title)
        record(self.session, self.by, "meeting.scheduled", "investor_meeting", meeting.id)
        return meeting

    async def close_meeting(
        self,
        meeting: InvestorMeeting,
        *,
        held: bool,
        outcome: str,
        next_step: str | None = None,
        next_step_on: date | None = None,
    ) -> InvestorMeeting:
        """Record what was said, and the next step as a task."""
        if meeting.outcome_note:
            raise InvestorError("The outcome of this meeting is already recorded")
        if held and meeting.starts_at > utcnow():
            raise InvestorError("This meeting has not happened yet")
        meeting.outcome_note = outcome
        if not held:
            meeting.status = MeetingStatus.CANCELLED
        target = await self.session.get(InvestorTarget, meeting.target_id or 0)
        if held:
            self.note(
                firm_id=target.firm_id if target else None,
                target_id=meeting.target_id,
                kind=ActivityKind.MEETING,
                summary=f"{meeting.title}: {outcome}",
                occurred_at=meeting.starts_at,
            )
        if next_step:
            due = datetime.combine(next_step_on or date.today() + timedelta(days=2),
                                   datetime.min.time())  # fmt: skip
            await create_task(
                self.session,
                by=self.by,
                title=next_step[:500],
                description=f"After {meeting.title}: {outcome}",
                kind="follow_up",
                assignee_id=self.by.user_id,
                due_at=due,
                subject_type="investor_target",
                subject_id=str(meeting.target_id),
                dedupe_key=f"investor-meeting-next:{meeting.id}",
            )
            if target:
                target.next_action_at = due
        await self.session.flush()
        record(
            self.session,
            self.by,
            "meeting.closed",
            "investor_meeting",
            meeting.id,
            {"held": {"to": held}},
            outcome,
        )
        return meeting

    # -- diligence and money ------------------------------------------------------

    async def ask_diligence(self, target: InvestorTarget, **values: Any) -> DiligenceRequest:
        item = DiligenceRequest(target_id=target.id, requested_at=utcnow(), **values)
        self.session.add(item)
        await self.session.flush()
        await create_task(
            self.session,
            by=self.by,
            title=f"Provide for due diligence: {item.item}"[:500],
            description=item.description,
            kind="diligence",
            assignee_id=self.by.user_id,
            due_at=item.due_at,
            subject_type="investor_target",
            subject_id=str(target.id),
            dedupe_key=f"diligence:{item.id}",
        )
        await self.advance(target, TargetStage.DILIGENCE, f"Asked for {item.item}")
        record(self.session, self.by, "diligence.requested", "diligence_request", item.id)
        return item

    async def answer_diligence(self, item: DiligenceRequest, where: str) -> DiligenceRequest:
        if item.status != TaskStatus.OPEN:
            raise InvestorError(f"This request is already {item.status.value}")
        item.artifact_uri, item.provided_at, item.status = where, utcnow(), TaskStatus.DONE
        await self.session.flush()
        record(
            self.session, self.by, "diligence.provided", "diligence_request", item.id, reason=where
        )
        return item

    async def commit_money(self, round_: FundraisingRound, **values: Any) -> Commitment:
        """Record interest. Signing and receipt are separate steps with evidence."""
        if round_.status == RoundStatus.CLOSED:
            raise InvestorError("This round is closed")
        if values.get("currency", round_.currency) != round_.currency:
            raise InvestorError(f"This round is in {round_.currency}")
        target = values.get("target_id")
        if target:
            found = await self.session.get(InvestorTarget, target)
            if found is None or found.round_id != round_.id:
                raise InvestorError("That investor is not in this round")
        item = Commitment(round_id=round_.id, soft_circled_at=utcnow(), **values)
        self.session.add(item)
        await self.session.flush()
        record(
            self.session,
            self.by,
            "commitment.recorded",
            "commitment",
            item.id,
            {"amount": {"to": item.amount}, "status": {"to": item.status}},
        )
        if target and item.status in _STAGE_OF:
            await self.advance(found, _STAGE_OF[item.status], "Expects to invest")
        return item

    async def move_commitment(
        self,
        item: Commitment,
        status: CommitmentStatus,
        *,
        evidence: str,
        amount: Decimal | None = None,
    ) -> Commitment:
        """A signature needs the agreement; receipt needs the bank's reference."""
        if status not in _COMMITMENT_MOVES[item.status]:
            raise InvestorError(
                f"A commitment that is {item.status.value} cannot become {status.value}"
            )
        changes: dict[str, Any] = {"status": {"from": item.status, "to": status}}
        if amount is not None and amount != item.amount:
            if status == CommitmentStatus.WIRED:
                raise InvestorError(
                    "What arrived differs from the agreement. Record the difference with a new "
                    "agreement rather than changing the figure."
                )
            changes["amount"] = {"from": item.amount, "to": amount}
            item.amount = amount
        item.status = status
        target = await self.session.get(InvestorTarget, item.target_id or 0)
        now = utcnow()
        if status == CommitmentStatus.SIGNED:
            item.signed_at, item.agreement = now, evidence
        elif status == CommitmentStatus.WIRED:
            item.wired_at, item.bank_reference = now, evidence[:300]
        else:
            if status == CommitmentStatus.HARD:
                item.committed_at = now
            item.note = "\n".join(filter(None, [item.note, evidence]))
        await self.session.flush()
        if status in _STAGE_OF:
            await self.advance(target, _STAGE_OF[status], evidence)
        record(
            self.session,
            self.by,
            f"commitment.{status.value}",
            "commitment",
            item.id,
            changes,
            evidence,
        )
        return item

    # -- reading it back ---------------------------------------------------------

    async def brief(self, target: InvestorTarget) -> dict[str, Any]:
        """Everything recorded that someone needs before a meeting. No opinions."""
        firm_id = target.firm_id
        if firm_id is None and target.person_id:
            firm_id = (await self.session.get(InvestorPerson, target.person_id)).firm_id
        firm = await self.session.get(InvestorFirm, firm_id or 0)
        facts = await known_facts(self.session, firm_id or 0)

        async def rows(model, order, limit=50):
            return list(
                await self.session.scalars(
                    select(model).where(model.target_id == target.id).order_by(order).limit(limit)
                )
            )

        people = await self.session.scalars(
            select(InvestorPerson)
            .where(
                InvestorPerson.firm_id == firm_id
                if firm_id
                else InvestorPerson.id == target.person_id
            )
            .order_by(InvestorPerson.full_name)
        )
        timeline = await self.session.scalars(
            select(InvestorActivity)
            .where(InvestorActivity.firm_id == firm_id)
            .order_by(InvestorActivity.occurred_at.desc())
            .limit(50)
        )
        diligence = await rows(DiligenceRequest, DiligenceRequest.id)
        gaps = [
            words
            for words, missing in (
                ("Nothing is verified about what they invest in",
                 not any(f.is_verified for f in facts.values())),
                ("Their cheque size is not recorded", not facts.keys() & AMOUNTS),
                ("They have not been scored", target.fit_score is None),
                ("Some due diligence is overdue", any(d.is_overdue for d in diligence)),
            )
            if missing
        ]  # fmt: skip
        return {
            "target": target,
            "firm": firm,
            "facts": facts,
            "people": list(people),
            "introductions": await rows(WarmIntroduction, WarmIntroduction.id),
            "meetings": await rows(InvestorMeeting, InvestorMeeting.starts_at.desc()),
            "diligence": diligence,
            "commitments": await rows(Commitment, Commitment.id),
            "messages": await rows(OutreachMessage, OutreachMessage.id.desc()),
            "history": await self.pipeline.history(target.id),
            "timeline": list(timeline),
            "gaps": gaps,
        }

    async def analytics(self, round_: FundraisingRound) -> dict[str, Any]:
        """How many investors reached each stage, and how outreach is answered."""
        targets = list(await self.pipeline.targets_for_round(round_.id))
        ids = [t.id for t in targets]
        reached: dict[int, int] = {t.id: _rank(t.stage) for t in targets}
        contacted_at: dict[int, datetime] = {}
        met_at: dict[int, datetime] = {}
        for event in await self.session.scalars(
            select(PipelineEvent)
            .where(PipelineEvent.target_id.in_(ids))
            .order_by(PipelineEvent.occurred_at)
        ):
            for stage in (event.from_stage, event.to_stage):
                reached[event.target_id] = max(reached[event.target_id], _rank(stage))
            if event.to_stage == TargetStage.CONTACTED:
                contacted_at.setdefault(event.target_id, event.occurred_at)
            if event.to_stage == TargetStage.MEETING:
                met_at.setdefault(event.target_id, event.occurred_at)
        funnel = [
            {
                "stage": stage.value,
                "reached": sum(r >= i for r in reached.values()),
                "now": sum(t.stage == stage for t in targets),
            }
            for i, stage in enumerate(TARGET_STAGE_ORDER)
        ]
        waits = sorted((met_at[i] - contacted_at[i]).days for i in met_at if i in contacted_at)
        wrote = await self.session.scalar(
            select(func.count(func.distinct(OutreachMessage.target_id)))
            .join(SendLedger, SendLedger.message_id == OutreachMessage.id)
            .where(
                OutreachMessage.target_id.in_(ids),
                SendLedger.dispatch_status == DispatchStatus.SENT,
            )
        )
        answered = await self.session.scalar(
            select(func.count(func.distinct(InvestorActivity.target_id))).where(
                InvestorActivity.target_id.in_(ids),
                InvestorActivity.reply_class.not_in([ReplyClass.BOUNCE, ReplyClass.OUT_OF_OFFICE]),
            )
        )
        passed = [
            e.reason
            for t in targets
            if t.stage == TargetStage.PASSED
            for e in (await self.pipeline.history(t.id))[-1:]
        ]
        return json_safe(
            {
                "funnel": funnel,
                "passed": len(passed),
                "passed_reasons": passed[:50],
                "written_to": wrote,
                "answered": answered,
                "median_days_to_meeting": waits[len(waits) // 2] if waits else None,
            }
        )


def _rank(stage: TargetStage | None) -> int:
    """Passed and nurture are exits, not progress, so they rank with the start."""
    return TARGET_STAGE_ORDER.index(stage) if stage in TARGET_STAGE_ORDER else 0


IMPORT_COLUMNS = {
    "firm", "type", "website", "headquarters", "person", "title", "email", "linkedin",
    "source_url", "evidence", *FACTS,
}  # fmt: skip

__all__ = ["InvalidTransitionError", "InvestorDesk", "InvestorError", "known_facts"]


async def read_and_score(
    session: AsyncSession, by: Principal, settings: Settings, *, sites: int = 15,
    read: Any = read_site,
) -> dict[str, int]:  # fmt: skip
    """Read the websites of firms in active rounds, longest waiting first, then score."""
    desk = InvestorDesk(session, by, settings)
    counts = {"read": 0, "unreadable": 0, "facts": 0, "scored": 0}
    active = FundraisingRound.status == RoundStatus.ACTIVE
    waiting = await session.scalars(
        select(InvestorFirm)
        .where(
            InvestorFirm.website.is_not(None),
            InvestorFirm.researched_at.is_(None)
            | (InvestorFirm.researched_at < utcnow() - timedelta(days=90)),
            InvestorFirm.id.in_(
                select(InvestorTarget.firm_id)
                .join(FundraisingRound, FundraisingRound.id == InvestorTarget.round_id)
                .where(active, InvestorTarget.stage.not_in(TERMINAL_TARGET_STAGES))
            ),
        )
        .order_by(InvestorFirm.researched_at.asc().nulls_first(), InvestorFirm.id)
        .limit(sites)
    )
    for firm in list(waiting):
        try:
            counts["facts"] += len((await desk.research(firm, read=read))["facts_added"])
            counts["read"] += 1
        except SiteError:
            counts["unreadable"] += 1
        # Kept one at a time: a slow site late on must not lose the rest.
        await session.commit()
    for round_ in list(await session.scalars(select(FundraisingRound).where(active))):
        counts["scored"] += await desk.rank(round_)
    return counts
