"""Accounts, contacts, leads and opportunities."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import apply_changes, record
from src.core.identity import Principal
from src.core.models import AuditEvent
from src.database.models import OutreachMessage
from src.database.types import utcnow
from src.sales.enums import (
    AccountKind,
    ActivityKind,
    Confidence,
    Criterion,
    LawfulBasis,
    LeadStage,
    OpportunityStage,
)
from src.sales.errors import SalesError
from src.sales.models import (
    LeadAssessment,
    QualificationWeight,
    SalesAccount,
    SalesActivity,
    SalesContact,
    SalesLead,
    SalesOpportunity,
    SalesSegment,
)
from src.startups.collector import (
    _company_name_from,
    _host,
    _is_publisher,
    looks_like_company_site,
)

DEFAULT_WEIGHTS: dict[Criterion, int] = {
    Criterion.INDUSTRY: 10,
    Criterion.APPLICATION: 10,
    Criterion.USE_CASE: 10,
    Criterion.INFRASTRUCTURE_SCALE: 5,
    Criterion.PROJECT_VALUE: 10,
    Criterion.GEOGRAPHY: 5,
    Criterion.PROCUREMENT_READINESS: 10,
    Criterion.TECHNICAL_FEASIBILITY: 10,
    Criterion.PROCUREMENT_CYCLE: 5,
    Criterion.BUDGET_EVIDENCE: 10,
    Criterion.DECISION_MAKER_ACCESS: 10,
    Criterion.STRATEGIC_IMPORTANCE: 5,
    Criterion.CONVERSION_PROBABILITY: 0,
}
#: A lead qualifies on a good score over enough of the criteria. Coverage is
#: separate so that one excellent rating cannot stand in for many unknowns.
QUALIFYING_SCORE = Decimal(50)
QUALIFYING_COVERAGE = Decimal(60)

_LEAD_MOVES: dict[LeadStage, set[LeadStage]] = {
    LeadStage.DISCOVERED: {LeadStage.ENRICHED, LeadStage.QUALIFIED},
    LeadStage.ENRICHED: {LeadStage.QUALIFIED},
    LeadStage.QUALIFIED: {LeadStage.CONTACTED},
    LeadStage.CONTACTED: {LeadStage.ENGAGED},
    LeadStage.ENGAGED: set(),
    LeadStage.NURTURE: {LeadStage.ENRICHED, LeadStage.QUALIFIED, LeadStage.ENGAGED},
    LeadStage.LOST: {LeadStage.ENRICHED},
    LeadStage.CONVERTED: set(),
}

_SUFFIX_RE = re.compile(
    r"\b(private|pvt|limited|ltd|llp|inc|incorporated|corp|corporation|co|company|gmbh|plc)\b\.?"
)


def normalize_name(name: str) -> str:
    """Company name without legal suffixes or punctuation, for matching only."""
    cleaned = _SUFFIX_RE.sub(" ", name.lower().replace("&", " and "))
    return re.sub(r"[^a-z0-9]+", " ", cleaned).strip() or name.lower().strip()


def normalize_domain(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    text = value.strip().lower()
    host = urlparse(text if "://" in text else f"https://{text}").hostname or ""
    host = host.removeprefix("www.")
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host):
        raise SalesError(f"{value!r} is not a web domain")
    return host


class Pipeline:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by

    def log(
        self,
        account_id: int,
        kind: ActivityKind,
        summary: str,
        **links: Any,
    ) -> SalesActivity:
        activity = SalesActivity(
            account_id=account_id, kind=kind, summary=summary, actor=self.by.name, **links
        )
        self.session.add(activity)
        return activity

    # -- accounts and contacts ---------------------------------------------

    async def similar_accounts(self, name: str, domain: str | None) -> Sequence[SalesAccount]:
        """Accounts that may be the same organisation. For a person to judge."""
        condition = SalesAccount.normalized_name == normalize_name(name)
        if domain:
            condition = condition | (SalesAccount.domain == domain)
        return (await self.session.scalars(select(SalesAccount).where(condition))).all()

    async def create_account(self, *, allow_similar: bool = False, **values: Any) -> SalesAccount:
        values["domain"] = normalize_domain(values.get("domain"))
        _check_source(values)
        similar = await self.similar_accounts(values["name"], values["domain"])
        for other in similar:
            if values["domain"] and other.domain == values["domain"]:
                raise SalesError(f"{other.name} (account {other.id}) already uses this domain")
        if similar and not allow_similar:
            raise SalesError(
                f"{similar[0].name} (account {similar[0].id}) looks like the same organisation. "
                "Use it, or confirm that this one is separate."
            )
        account = SalesAccount(normalized_name=normalize_name(values["name"]), **values)
        self.session.add(account)
        await self.session.flush()
        record(
            self.session,
            self.by,
            "account.created",
            "sales_account",
            account.id,
            {"name": {"to": account.name}, "source_url": {"to": account.source_url}},
        )
        return account

    async def update_account(self, account: SalesAccount, values: dict) -> SalesAccount:
        if "domain" in values:
            values["domain"] = normalize_domain(values["domain"])
        if "name" in values:
            values["normalized_name"] = normalize_name(values["name"])
        parent = values.get("parent_id")
        seen = {account.id}
        while parent is not None:
            if parent in seen:
                raise SalesError("An account cannot be its own parent")
            seen.add(parent)
            parent = await self.session.scalar(
                select(SalesAccount.parent_id).where(SalesAccount.id == parent)
            )
        return await self._apply(account, values, "account", "sales_account")

    async def save_contact(self, contact: SalesContact | None, values: dict) -> SalesContact:
        creating = contact is None
        contact = contact or SalesContact(account_id=values.pop("account_id"))
        if values.get("email"):
            values["email"] = values["email"].strip().lower()
        merged = {
            name: values.get(name, getattr(contact, name))
            for name in ("email", "source_url", "lawful_basis", "lawful_basis_note")
        }
        basis = merged["lawful_basis"] or LawfulBasis.NONE
        if merged["email"] and not (merged["source_url"] or merged["lawful_basis_note"]):
            raise SalesError("Say where this email address came from")
        if basis == LawfulBasis.PUBLISHED_BUSINESS_CONTACT and not merged["source_url"]:
            raise SalesError("Give the page where the address is published")
        if (
            basis in (LawfulBasis.CONSENT, LawfulBasis.EXISTING_RELATIONSHIP)
            and not (merged["lawful_basis_note"] or "").strip()
        ):
            raise SalesError("Record how and when consent or the relationship arose")
        if "email" in values and values["email"] != contact.email:
            values["email_invalid_at"] = None
        if creating:
            self.session.add(contact)
        for name in ("full_name",):
            if creating:
                setattr(contact, name, values[name])
        return await self._apply(contact, values, "contact", "sales_contact")

    # -- leads -------------------------------------------------------------

    async def weights(self) -> dict[Criterion, int]:
        stored = await self.session.scalars(select(QualificationWeight))
        return {**DEFAULT_WEIGHTS, **{w.criterion: w.weight for w in stored}}

    async def set_weights(self, weights: dict[Criterion, int]) -> dict[Criterion, int]:
        merged = {**await self.weights(), **weights}
        if not any(merged.values()):
            raise SalesError("At least one criterion needs a weight")
        for criterion, weight in weights.items():
            await self.session.merge(
                QualificationWeight(criterion=criterion, weight=weight, updated_by=self.by.name)
            )
        await self.session.flush()
        record(
            self.session, self.by, "weights.set", "sales_qualification", "weights", {"to": weights}
        )
        for lead in await self.session.scalars(
            select(SalesLead).where(SalesLead.score.is_not(None))
        ):
            await self.rescore(lead, merged)
        return merged

    async def create_lead(self, **values: Any) -> SalesLead:
        _check_source(values)
        _check_budget(values.get("confirmed_budget"), values.get("budget_evidence"))
        lead = SalesLead(assessments=[], **values)
        self.session.add(lead)
        await self.session.flush()
        record(
            self.session,
            self.by,
            "lead.created",
            "sales_lead",
            lead.id,
            {"title": {"to": lead.title}, "source_url": {"to": lead.source_url}},
        )
        return lead

    async def update_lead(self, lead: SalesLead, values: dict) -> SalesLead:
        _check_budget(
            values.get("confirmed_budget", lead.confirmed_budget),
            values.get("budget_evidence", lead.budget_evidence),
        )
        return await self._apply(lead, values, "lead", "sales_lead")

    async def assess(
        self, lead: SalesLead, criterion: Criterion, rating: int, basis: str
    ) -> SalesLead:
        if not basis.strip():
            raise SalesError("Say what the rating is based on")
        if criterion == Criterion.BUDGET_EVIDENCE and rating > 0 and lead.confirmed_budget is None:
            raise SalesError(
                "Record the confirmed budget and its evidence first. An estimate is not a budget."
            )
        existing = next((a for a in lead.assessments if a.criterion == criterion), None)
        if existing is None:
            existing = LeadAssessment(criterion=criterion, lead_id=lead.id)
            lead.assessments.append(existing)
        existing.rating, existing.basis = rating, basis
        existing.assessed_by, existing.assessed_at = self.by.name, utcnow()
        await self.rescore(lead, await self.weights())
        record(
            self.session,
            self.by,
            "lead.assessed",
            "sales_lead",
            lead.id,
            {criterion.value: {"to": rating}},
            basis,
        )
        return lead

    async def rescore(self, lead: SalesLead, weights: dict[Criterion, int]) -> None:
        """Weighted mean of what has been rated, and how much of it has been."""
        rated = {a.criterion: a.rating for a in lead.assessments}
        total = sum(weights.values())
        known = sum(weights[c] for c in rated)
        points = sum(weights[c] * r for c, r in rated.items())
        lead.score = (Decimal(points) * 20 / known).quantize(Decimal("0.01")) if known else None
        lead.score_detail = {
            "coverage": str((Decimal(known) * 100 / total).quantize(Decimal("0.1"))),
            "not_assessed": [c.value for c, w in weights.items() if w and c not in rated],
        }
        await self.session.flush()

    async def move_lead(
        self, lead: SalesLead, stage: LeadStage, reason: str | None = None
    ) -> SalesLead:
        if stage == lead.stage:
            return lead
        if stage == LeadStage.CONVERTED:
            raise SalesError("Convert the lead to an opportunity instead")
        closing = stage in (LeadStage.LOST, LeadStage.NURTURE)
        if lead.stage == LeadStage.CONVERTED or not (closing or stage in _LEAD_MOVES[lead.stage]):
            raise SalesError(f"A {lead.stage.value} lead cannot become {stage.value}")
        if closing and not (reason or "").strip():
            raise SalesError("Give the reason")
        if stage == LeadStage.QUALIFIED:
            coverage = Decimal((lead.score_detail or {}).get("coverage", "0"))
            if coverage < QUALIFYING_COVERAGE or (lead.score or 0) < QUALIFYING_SCORE:
                raise SalesError(
                    f"Qualifying needs a score of {QUALIFYING_SCORE} with "
                    f"{QUALIFYING_COVERAGE}% of the criteria assessed; this lead has "
                    f"{lead.score or 0} with {coverage}%"
                )
        return await self._move(lead, stage, reason, "lead", lead_id=lead.id)

    async def wrote_to(self, lead: SalesLead) -> SalesLead:
        """A message did go out, so the lead is contacted whether or not it was scored."""
        return await self._move(lead, LeadStage.CONTACTED, None, "lead", lead_id=lead.id)

    async def convert(self, lead: SalesLead, name: str | None = None) -> SalesOpportunity:
        """Open an opportunity for a lead that has engaged."""
        if lead.stage != LeadStage.ENGAGED:
            raise SalesError(f"Only an engaged lead can be converted; this one is {lead.stage}")
        opportunity = SalesOpportunity(
            account_id=lead.account_id,
            lead_id=lead.id,
            name=name or lead.title,
            owner_id=lead.owner_id,
            expected_value=lead.estimated_value,
            confirmed_budget=lead.confirmed_budget,
            currency=lead.currency,
            requirements=lead.use_case,
        )
        self.session.add(opportunity)
        await self.session.flush()
        await self._move(lead, LeadStage.CONVERTED, None, "lead", lead_id=lead.id)
        record(
            self.session,
            self.by,
            "opportunity.created",
            "sales_opportunity",
            opportunity.id,
            {"lead_id": {"to": lead.id}},
        )
        return opportunity

    # -- opportunities -----------------------------------------------------

    async def move_opportunity(
        self, opportunity: SalesOpportunity, stage: OpportunityStage, reason: str | None = None
    ) -> SalesOpportunity:
        if stage == opportunity.stage:
            return opportunity
        if stage == OpportunityStage.WON:
            raise SalesError("An opportunity is won by recording the customer's purchase order")
        if opportunity.stage == OpportunityStage.WON:
            raise SalesError("This opportunity is won; its order carries it from here")
        if stage in (OpportunityStage.LOST, OpportunityStage.NURTURE):
            if not (reason or "").strip():
                raise SalesError("Give the reason")
            opportunity.closed_on = date.today()
        else:
            opportunity.closed_on = None
        if stage == OpportunityStage.LOST:
            opportunity.probability = 0
        return await self._move(
            opportunity, stage, reason, "opportunity", opportunity_id=opportunity.id
        )

    async def update_opportunity(self, item: SalesOpportunity, values: dict) -> SalesOpportunity:
        return await self._apply(item, values, "opportunity", "sales_opportunity")

    async def forecast(self) -> list[dict[str, Any]]:
        """Open pipeline by stage and currency. Currencies are never added together."""
        closed = (OpportunityStage.WON, OpportunityStage.LOST, OpportunityStage.NURTURE)
        o = SalesOpportunity
        rows = await self.session.execute(
            select(
                o.stage,
                o.currency,
                func.count(),
                func.coalesce(func.sum(o.expected_value), 0),
                func.coalesce(func.sum(o.expected_value * o.probability / 100), 0),
                func.count().filter(o.expected_value.is_(None)),
            )
            .where(o.stage.not_in(closed))
            .group_by(o.stage, o.currency)
        )
        return [
            {
                "stage": stage,
                "currency": currency,
                "count": count,
                "expected_value": str(Decimal(value).quantize(Decimal("0.01"))),
                "weighted_value": str(Decimal(weighted).quantize(Decimal("0.01"))),
                "without_value": without,
            }
            for stage, currency, count, value, weighted, without in rows
        ]

    # -- finding and importing ---------------------------------------------

    async def discover(
        self, segment: SalesSegment, search: Any, *, max_queries: int = 6
    ) -> dict[str, Any]:
        """Search the web for organisations in a segment.

        Finds organisations, never people. Everything lands unverified with the
        page it came from; names are read from page titles and may be wrong.
        """
        every = [f"{t} {g}" for t in segment.search_terms for g in segment.geographies]
        start = segment.next_query % len(every)
        queries = (every[start:] + every[:start])[:max_queries]
        found: list[SalesAccount] = []
        skipped = {"not_a_company_site": 0, "already_known": 0}
        errors: list[str] = []
        hosts: set[str] = set()
        for query in queries:
            try:
                hits = await search.search(query, num_results=10)
            except Exception as exc:  # noqa: BLE001 - one failed query is reported, not fatal
                errors.append(f"{query}: {type(exc).__name__}")
                continue
            for hit in hits:
                name = _company_name_from(hit.url, hit.title)
                if (
                    not name
                    or _is_publisher(hit.url)
                    or not looks_like_company_site(url=hit.url, title=hit.title)
                ):
                    skipped["not_a_company_site"] += 1
                    continue
                host = _host(hit.url)
                if host in hosts or await self.similar_accounts(name, host):
                    skipped["already_known"] += 1
                    continue
                hosts.add(host)
                account = await self.create_account(
                    name=name,
                    domain=host,
                    kind=AccountKind.PROSPECT,
                    segment_id=segment.id,
                    source_url=hit.url,
                    evidence=f"Search result for {query!r}: {hit.snippet or hit.title}",
                    confidence=Confidence.UNVERIFIED,
                )
                await self.create_lead(
                    account_id=account.id,
                    title=f"{segment.application}: {name}",
                    source_url=hit.url,
                    evidence=account.evidence,
                    confidence=Confidence.UNVERIFIED,
                )
                found.append(account)
        segment.next_query = (start + len(queries)) % len(every)
        segment.last_searched_at = utcnow()
        segment.last_result = {"found": len(found), "queries": queries, "errors": errors, **skipped}
        await self.session.flush()
        return {
            "queries": queries,
            "queries_not_run": len(every) - len(queries),
            "created": [{"id": a.id, "name": a.name, "source_url": a.source_url} for a in found],
            "skipped": skipped,
            "errors": errors,
        }

    async def import_accounts(self, text: str, *, source: str, commit: bool) -> dict[str, Any]:
        """Check a CSV of accounts and, if asked, create the valid rows.

        A preview and a commit run the same checks, so what was shown is what
        happens unless the data changed in between.
        """
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
        headers = [h.strip().lower() for h in reader.fieldnames or []]
        if "name" not in headers:
            raise SalesError(f"The file needs a 'name' column; it has: {', '.join(headers)}")
        rows, made = [], {"accounts": [], "contacts": [], "leads": []}
        seen: dict[str, SalesAccount] = {}
        for number, raw in enumerate(reader, start=2):
            row = {
                (k or "").strip().lower(): v.strip()
                for k, v in raw.items()
                if isinstance(v, str) and v.strip()
            }
            values = {k: row[k] for k in IMPORT_COLUMNS if k in row}
            problem = None
            point = await self.session.begin_nested()
            try:
                ids = await self._import_row(values, f"Imported from {source}, row {number}", seen)
                await point.commit()
                for kind, item_id in ids.items():
                    made[kind].append(item_id)
            except SalesError as exc:
                await point.rollback()
                problem = str(exc)
            rows.append({"row": number, "name": values.get("name"), "problem": problem})
        result = {
            "rows": rows,
            "valid": sum(r["problem"] is None for r in rows),
            "ignored_columns": sorted(set(headers) - set(IMPORT_COLUMNS)),
            "created": len(made["accounts"]) if commit else 0,
            "contacts": len(made["contacts"]),
            "leads": len(made["leads"]),
            "import_id": None,
        }
        if not commit:
            # The same work as the real thing, then undone, so the preview is honest.
            await self.session.rollback()
        elif any(made.values()):
            record(
                self.session,
                self.by,
                "accounts.imported",
                "import",
                source[:140],
                {
                    "account_ids": {"to": made["accounts"]},
                    "contact_ids": {"to": made["contacts"]},
                    "lead_ids": {"to": made["leads"]},
                },
            )
            await self.session.flush()
            result["import_id"] = await self.session.scalar(
                select(func.max(AuditEvent.id)).where(AuditEvent.action == "accounts.imported")
            )
        return result

    async def _import_row(
        self, values: dict[str, str], origin: str, seen: dict[str, SalesAccount]
    ) -> dict[str, int]:
        """Create what one row describes. Several rows may name one account."""
        if not values.get("name"):
            raise SalesError("No name")
        too_long = [k for k, v in values.items() if len(v) > IMPORT_COLUMNS[k]]
        if too_long:
            raise SalesError(f"Too long: {', '.join(too_long)}")
        source_url = values.get("source_url")
        if source_url and not re.match(r"https?://", source_url):
            raise SalesError("source_url must be a web link")
        origin_of = {"source_url": source_url, "evidence": values.get("evidence") or origin}
        ids: dict[str, int] = {}
        domain = normalize_domain(values.get("domain"))
        key = domain or normalize_name(values["name"])
        account = seen.get(key)
        if account is None:
            known = await self.similar_accounts(values["name"], domain)
            account = known[0] if known else None
            if known and not values.get("contact_name"):
                raise SalesError(f"Already have {account.name} ({account.id})")
        elif not values.get("contact_name"):
            raise SalesError("Repeated in this file")
        if account is None:
            details = ("domain", "industry", "country", "region", "city", "notes")
            account = await self.create_account(
                name=values["name"],
                **{k: values[k] for k in details if k in values},
                **origin_of,
            )
            ids["accounts"] = account.id
        if values.get("contact_name"):
            email = values.get("contact_email", "").lower() or None
            if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                raise SalesError(f"{email} is not an email address")
            same = func.lower(SalesContact.full_name) == values["contact_name"].lower()
            if email:
                same = same | (func.lower(SalesContact.email) == email)
            if await self.session.scalar(
                select(SalesContact.id).where(SalesContact.account_id == account.id, same)
            ):
                raise SalesError(f"Already have {values['contact_name']} at {account.name}")
            contact = await self.save_contact(
                None,
                {
                    "account_id": account.id,
                    "full_name": values["contact_name"],
                    "title": values.get("contact_title"),
                    "email": email,
                    "phone": values.get("contact_phone"),
                    "linkedin_url": values.get("contact_linkedin"),
                    # Where it came from. The lawful basis is for a person to record.
                    "lawful_basis_note": None if source_url else origin,
                    **origin_of,
                },
            )
            ids["contacts"] = contact.id
        if values.get("lead_title"):
            lead = await self.create_lead(
                account_id=account.id,
                title=values["lead_title"],
                use_case=values.get("use_case"),
                **origin_of,
            )
            ids["leads"] = lead.id
        # Only once the whole row is good; a refused row leaves no account behind.
        seen[key] = account
        return ids

    async def undo_import(self, import_id: int) -> dict[str, int]:
        """Archive what an import created, except accounts used since."""
        event = await self.session.get(AuditEvent, import_id)
        if event is None or event.action != "accounts.imported":
            raise LookupError(f"No import {import_id}")
        ids = event.changes["account_ids"]["to"]
        contacts = event.changes.get("contact_ids", {}).get("to", [])
        leads = event.changes.get("lead_ids", {}).get("to", [])
        # What came in with the file does not count as use; anything since does.
        used = {
            row
            for model, own in (
                (SalesLead, leads),
                (SalesContact, contacts),
                (SalesOpportunity, []),
                (SalesActivity, []),
            )
            for row in await self.session.scalars(
                select(model.account_id).where(model.account_id.in_(ids), model.id.not_in(own))
            )
        }
        written_to = set(
            await self.session.scalars(
                select(OutreachMessage.sales_contact_id).where(
                    OutreachMessage.sales_contact_id.in_(contacts)
                )
            )
        )
        removed = 0
        for contact in await self.session.scalars(
            select(SalesContact).where(SalesContact.id.in_(set(contacts) - written_to))
        ):
            if contact.account_id not in ids:
                await self.session.delete(contact)
                removed += 1
        used |= set(
            await self.session.scalars(
                select(SalesContact.account_id).where(SalesContact.id.in_(written_to))
            )
        )
        archived = 0
        for account in await self.session.scalars(
            select(SalesAccount).where(
                SalesAccount.id.in_(set(ids) - used), SalesAccount.is_archived.is_(False)
            )
        ):
            account.is_archived = True
            archived += 1
        record(
            self.session,
            self.by,
            "accounts.import_undone",
            "import",
            import_id,
            {
                "archived": {"to": archived},
                "kept_in_use": {"to": len(used & set(ids))},
                "contacts_removed": {"to": removed},
            },
        )
        return {
            "archived": archived,
            "kept_in_use": len(used & set(ids)),
            "contacts_removed": removed,
        }

    # -- shared ------------------------------------------------------------

    async def _apply(self, item: Any, values: dict, label: str, entity: str) -> Any:
        changes = apply_changes(item, values)
        await self.session.flush()
        if changes:
            record(self.session, self.by, f"{label}.saved", entity, item.id, changes)
        return item

    async def _move(self, item: Any, stage: Any, reason: str | None, label: str, **link: int):
        before = item.stage
        item.stage = stage
        item.closed_reason = reason
        self.log(
            item.account_id,
            ActivityKind.STAGE_CHANGE,
            f"{label.capitalize()} moved from {before.value} to {stage.value}"
            + (f": {reason}" if reason else ""),
            **link,
        )
        record(
            self.session,
            self.by,
            f"{label}.stage",
            f"sales_{label}",
            item.id,
            {"stage": {"from": before, "to": stage}},
            reason,
        )
        await self.session.flush()
        return item


#: Accepted CSV columns and their maximum length.
IMPORT_COLUMNS = {
    "name": 300,
    "domain": 500,
    "industry": 200,
    "country": 100,
    "region": 100,
    "city": 100,
    "source_url": 1000,
    "evidence": 5000,
    "notes": 5000,
    "contact_name": 200,
    "contact_title": 200,
    "contact_email": 320,
    "contact_phone": 40,
    "contact_linkedin": 500,
    "lead_title": 300,
    "use_case": 5000,
}


def _check_source(values: dict) -> None:
    if not (values.get("source_url") or (values.get("evidence") or "").strip()):
        raise SalesError("Give the source: a link, or a note of how this is known")


def _check_budget(budget: Decimal | None, evidence: str | None) -> None:
    if budget is not None and not (evidence or "").strip():
        raise SalesError("A confirmed budget needs its evidence. Use the estimate otherwise.")
