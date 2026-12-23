"""The company profile: what may be recorded, and reading it back.

Everything that describes the company to a funder, an investor or a customer
comes from here, together with how well it is supported. A statement that is an
assumption or a plan is never handed out as a fact.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.company.models import CompanyFact, FactStatus
from src.config.settings import Settings
from src.core.audit import json_safe, record
from src.core.identity import Principal
from src.database.types import utcnow


class ProfileError(ValueError):
    """The statement cannot be recorded as given."""


STAGES = ("idea", "prototype", "pilot", "early_revenue", "growth")

#: key: (label, kind, group)
CATALOGUE: dict[str, tuple[str, str, str]] = {
    "legal_name": ("Legal name", "text", "Company"),
    "entity_type": ("Type of company", "text", "Company"),
    "country": ("Country of incorporation", "text", "Company"),
    "state": ("State", "text", "Company"),
    "city": ("City", "text", "Company"),
    "incorporated_on": ("Date of incorporation", "date", "Company"),
    "dpiit_recognised": ("DPIIT recognised startup", "yes_no", "Registrations"),
    "udyam_registered": ("Udyam (MSME) registered", "yes_no", "Registrations"),
    "incubated": ("Currently incubated", "yes_no", "Registrations"),
    "incubator": ("Incubator", "text", "Registrations"),
    "website": ("Website", "text", "Company"),
    "indian_ownership_percent": ("Held by Indian citizens or residents, %", "percent", "Company"),
    "stage": ("Stage", "stage", "Product"),
    "trl": ("Technology readiness level", "trl", "Product"),
    "product": ("Primary product", "text", "Product"),
    "sectors": ("Sectors", "list", "Product"),
    "technologies": ("Technologies", "list", "Product"),
    "annual_revenue": ("Revenue, last financial year (INR)", "money", "Finance"),
    "employees": ("Employees", "count", "Company"),
    "prior_support": ("Earlier grants and assistance", "support", "Finance"),
}
_SUPPORT_FIELDS = {"source", "programme", "kind", "purpose", "amount", "currency", "received_on",
                   "disbursed"}  # fmt: skip


def _amount(value: Any) -> str:
    try:
        amount = Decimal(str(value).replace(",", ""))
    except InvalidOperation as exc:
        raise ProfileError(f"{value!r} is not an amount") from exc
    if not amount.is_finite() or amount < 0:
        raise ProfileError("The amount must be zero or more")
    return str(amount)


def _support(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict) or not str(item.get("source") or "").strip():
        raise ProfileError("Say who gave each earlier grant or assistance")
    if unknown := set(item) - _SUPPORT_FIELDS:
        raise ProfileError(f"Not recorded about earlier support: {', '.join(sorted(unknown))}")
    if item.get("amount") in (None, ""):
        raise ProfileError("Give the amount of each earlier grant or assistance")
    kept = {k: str(v).strip() for k, v in item.items() if v not in (None, "") and k != "disbursed"}
    kept["amount"] = _amount(item["amount"])
    kept["currency"] = kept.get("currency", "INR").upper()
    if kept.get("received_on"):
        kept["received_on"] = _date(kept["received_on"])
    if item.get("disbursed") is not None:
        kept["disbursed"] = _yes_no(item["disbursed"])
    return kept


def _date(value: Any) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError as exc:
        raise ProfileError(f"{value!r} is not a date (use YYYY-MM-DD)") from exc


def _yes_no(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    answer = str(value).strip().lower()
    if answer not in ("yes", "no", "true", "false"):
        raise ProfileError("Answer yes or no")
    return answer in ("yes", "true")


def clean(key: str, value: Any) -> Any:
    """The value in the form it is stored, or a refusal that says what is wrong."""
    if key not in CATALOGUE:
        raise ProfileError(f"{key} is not part of the company profile")
    kind = CATALOGUE[key][1]
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ProfileError(f"Give a value for {CATALOGUE[key][0].lower()}")
    if kind == "list":
        items = value.split(",") if isinstance(value, str) else list(value)
        items = list(dict.fromkeys(str(i).strip().lower() for i in items if str(i).strip()))
        if not items:
            raise ProfileError("Give at least one")
        return items
    if kind == "support":
        if not isinstance(value, list):
            raise ProfileError("Give a list of earlier grants and assistance")
        return [_support(item) for item in value]
    if kind == "date":
        return _date(value)
    if kind == "yes_no":
        return _yes_no(value)
    if kind in ("money", "percent"):
        amount = _amount(value)
        if kind == "percent" and Decimal(amount) > 100:
            raise ProfileError("A percentage is at most 100")
        return amount
    if kind in ("trl", "count"):
        try:
            number = int(str(value))
        except ValueError as exc:
            raise ProfileError("Give a whole number") from exc
        if number < 0 or (kind == "trl" and not 1 <= number <= 9):
            raise ProfileError("TRL runs from 1 to 9" if kind == "trl" else "Give zero or more")
        return number
    if kind == "stage":
        stage = str(value).strip().lower().replace(" ", "_")
        if stage not in STAGES:
            raise ProfileError(f"The stage is one of: {', '.join(STAGES)}")
        return stage
    return str(value).strip()[:2000]


@dataclass(frozen=True)
class Known:
    """One statement, as the rest of the platform sees it."""

    value: Any
    status: FactStatus
    evidence: str | None = None
    source_url: str | None = None
    as_of: date | None = None

    @property
    def verified(self) -> bool:
        return self.status == FactStatus.VERIFIED

    @property
    def is_so(self) -> bool:
        """Claimed to be true now, whether or not anyone has checked."""
        return self.status in (FactStatus.VERIFIED, FactStatus.UNVERIFIED)


@dataclass(frozen=True)
class CompanyProfile:
    facts: dict[str, Known] = field(default_factory=dict)

    def get(self, key: str) -> Known | None:
        """A statement about the present. Plans and assumptions are not that."""
        known = self.facts.get(key)
        return known if known and known.is_so else None

    def value(self, key: str, default: Any = None) -> Any:
        known = self.get(key)
        return known.value if known else default

    @property
    def prior_support(self) -> list[dict[str, Any]]:
        return self.value("prior_support", [])


async def load_profile(session: AsyncSession, settings: Settings) -> CompanyProfile:
    """The current profile. Settings fill what has not been recorded, unverified."""
    facts = {
        key: Known(value, FactStatus.UNVERIFIED, "From this system's settings")
        for key, value in (
            ("legal_name", settings.company_name),
            ("country", settings.company_country),
            ("sectors", [s.lower() for s in settings.company_sectors]),
            ("trl", settings.company_trl),
        )
        if value
    }
    for row in await current(session):
        if row.value is None:
            facts.pop(row.key, None)
        else:
            facts[row.key] = Known(row.value, row.status, row.evidence, row.source_url, row.as_of)
    return CompanyProfile(facts)


async def current(session: AsyncSession) -> Sequence[CompanyFact]:
    rows = await session.scalars(select(CompanyFact).where(CompanyFact.superseded_at.is_(None)))
    return rows.all()


async def record_fact(
    session: AsyncSession,
    by: Principal,
    key: str,
    value: Any,
    status: FactStatus,
    *,
    evidence: str | None = None,
    source_url: str | None = None,
    as_of: date | None = None,
) -> CompanyFact:
    """Add a version of a statement. The earlier one stays in the history."""
    value = clean(key, value)
    evidence = (evidence or "").strip() or None
    if status == FactStatus.VERIFIED:
        if not by.can("fundraising.approve"):
            raise ProfileError("Only a person who may approve can mark a statement verified")
        if not (evidence or source_url):
            raise ProfileError("Say which document or official page shows this")
    return await _append(
        session,
        by,
        CompanyFact(
            key=key,
            value=value,
            status=status,
            evidence=evidence,
            source_url=source_url,
            as_of=as_of or (date.today() if status == FactStatus.VERIFIED else None),
            verified_by=by.name if status == FactStatus.VERIFIED else None,
        ),
    )


async def withdraw_fact(session: AsyncSession, by: Principal, key: str, reason: str) -> CompanyFact:
    if key not in CATALOGUE:
        raise LookupError(f"{key} is not part of the company profile")
    return await _append(
        session,
        by,
        CompanyFact(key=key, value=None, status=FactStatus.UNVERIFIED, evidence=reason),
    )


async def _append(session: AsyncSession, by: Principal, fact: CompanyFact) -> CompanyFact:
    held = await session.scalar(
        select(CompanyFact)
        .where(CompanyFact.key == fact.key, CompanyFact.superseded_at.is_(None))
        .with_for_update()
    )
    if held:
        held.superseded_at = utcnow()
        await session.flush()
    fact.version = held.version + 1 if held else 1
    fact.recorded_by = by.name
    session.add(fact)
    await session.flush()
    record(
        session,
        by,
        "company.fact_recorded" if fact.value is not None else "company.fact_withdrawn",
        "company_fact",
        fact.key,
        {
            "value": {"from": held.value if held else None, "to": fact.value},
            "status": {"from": held.status if held else None, "to": fact.status},
        },
    )
    return fact


async def history(session: AsyncSession, key: str) -> list[dict[str, Any]]:
    rows = await session.scalars(
        select(CompanyFact).where(CompanyFact.key == key).order_by(CompanyFact.version.desc())
    )
    return [
        json_safe({c.key: getattr(row, c.key) for c in CompanyFact.__table__.columns})
        for row in rows
    ]
