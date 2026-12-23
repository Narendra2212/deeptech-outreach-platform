"""Whether the company may apply: rules in, reasons out. No model is involved.

This is a separate question from how relevant a programme is, which
:mod:`src.grants.matching` scores. A perfect match the company may not apply for
is still a refusal, and a mediocre one it may apply for is still open.

Two things decide how far an answer can be trusted: whether a person has checked
the rule against the funder's page, and whether the company's own statement is
verified. "Eligible" needs both. A rule read by software never disqualifies on
its own; it asks for a check.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from src.company.profile import STAGES, CompanyProfile
from src.grants.rules import Finding, Rule, RuleKind, country_name


class Outcome(StrEnum):
    ELIGIBLE = "eligible"
    POTENTIALLY_ELIGIBLE = "potentially_eligible"
    INELIGIBLE = "ineligible"
    MANUAL_VERIFICATION = "requires_manual_verification"
    INSUFFICIENT_INFORMATION = "insufficient_information"


class RuleError(ValueError):
    """The rule cannot be used as given."""


@dataclass(frozen=True)
class Checked:
    rule: Rule
    finding: Finding
    reason: str
    #: The company's statement this rests on, and whether it is verified.
    fact: str | None = None
    fact_verified: bool = False
    fact_evidence: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.rule.kind.value,
            "value": self.rule.value,
            "quote": self.rule.quote,
            "source_url": self.rule.source_url,
            "confirmed": self.rule.confirmed,
            "is_mandatory": self.rule.is_mandatory,
            "finding": self.finding.value,
            "reason": self.reason,
            "fact": self.fact,
            "fact_verified": self.fact_verified,
            "fact_evidence": self.fact_evidence,
        }


@dataclass(frozen=True)
class Eligibility:
    outcome: Outcome
    summary: str
    checks: tuple[Checked, ...]
    #: What the application must say about money already received.
    disclosures: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "summary": self.summary,
            "checks": [c.as_dict() for c in self.checks],
            "disclosures": list(self.disclosures),
        }


_LISTS = {RuleKind.COUNTRY, RuleKind.STATE, RuleKind.SECTOR, RuleKind.STAGE,
          RuleKind.NOT_ALREADY_SUPPORTED}  # fmt: skip
_NUMBERS = {RuleKind.MAX_AGE_YEARS, RuleKind.MIN_AGE_YEARS, RuleKind.MAX_REVENUE,
            RuleKind.MIN_REVENUE, RuleKind.INDIAN_OWNERSHIP, RuleKind.MAX_PRIOR_SUPPORT}  # fmt: skip
_FLAGS = {
    RuleKind.DPIIT: ("dpiit_recognised", "DPIIT recognition"),
    RuleKind.MSME: ("udyam_registered", "Udyam (MSME) registration"),
    RuleKind.INCUBATED: ("incubated", "Being incubated"),
}


def clean_rule_value(kind: RuleKind, value: Any) -> Any:
    """The rule's value in the form it is stored."""
    if kind in _LISTS:
        items = value.split(",") if isinstance(value, str) else (value or [])
        items = [str(i).strip().lower() for i in items if str(i).strip()]
        if not items:
            raise RuleError("Give at least one")
        if kind == RuleKind.STAGE:
            items = [i.replace(" ", "_") for i in items]
            if wrong := set(items) - set(STAGES):
                raise RuleError(f"Not a stage: {', '.join(sorted(wrong))}")
        return list(dict.fromkeys(items))
    if kind in _NUMBERS:
        try:
            number = Decimal(str(value).replace(",", ""))
        except InvalidOperation as exc:
            raise RuleError(f"{value!r} is not a number") from exc
        if not number.is_finite() or number < 0:
            raise RuleError("Give zero or more")
        return str(number)
    if kind in (RuleKind.MIN_TRL, RuleKind.MAX_TRL):
        if not re.fullmatch(r"[1-9]", str(value).strip()):
            raise RuleError("TRL runs from 1 to 9")
        return int(value)
    return str(value).strip()[:2000] or None if value is not None else None


def _years_since(start: date, today: date) -> Decimal:
    years = today.year - start.year - ((today.month, today.day) < (start.month, start.day))
    anniversary = _anniversary(start, start.year + years)
    return Decimal(years) + Decimal((today - anniversary).days) / Decimal(366)


def _anniversary(start: date, year: int) -> date:
    try:
        return start.replace(year=year)
    except ValueError:  # 29 February
        return date(year, 3, 1)


def _names_match(a: str, b: str) -> bool:
    a, b = (re.sub(r"[^a-z0-9]+", " ", s.lower()).strip() for s in (a, b))
    return bool(a and b) and (a in b or b in a)


def _check(rule: Rule, profile: CompanyProfile, today: date) -> Checked:
    kind, wanted = rule.kind, rule.value

    def answer(
        key: str | None, finding: Finding, reason: str, *, verified: bool | None = None
    ) -> Checked:
        known = profile.get(key) if key else None
        return Checked(
            rule,
            finding,
            reason,
            fact=key,
            fact_verified=known.verified if verified is None and known else bool(verified),
            fact_evidence=(known.evidence or known.source_url) if known else None,
        )

    def judge(key: str, is_met: bool, reason: str) -> Checked:
        return answer(key, Finding.MET if is_met else Finding.NOT_MET, reason)

    def missing(key: str, what: str) -> Checked:
        return answer(key, Finding.UNKNOWN, f"{what} is not in the company profile")

    if kind in (RuleKind.PARTNER, RuleKind.OTHER):
        if rule.ruling:
            return Checked(
                rule,
                rule.ruling,
                rule.ruling_evidence or "Decided by a person",
                fact_verified=True,
                fact_evidence=rule.ruling_evidence,
            )
        what = "a partner" if kind == RuleKind.PARTNER else "this condition"
        return Checked(rule, Finding.CHECK, f"A person has to check {what} with the funder")

    if kind in _FLAGS:
        key, words = _FLAGS[kind]
        known = profile.get(key)
        if known is None:
            return missing(key, words)
        return judge(key, known.value is True, f"{words}: {'yes' if known.value else 'no'}")

    if kind == RuleKind.COUNTRY:
        known = profile.get("country")
        if known is None:
            return missing("country", "The country of incorporation")
        allowed = {country_name(c) for c in wanted}
        return judge(
            "country",
            country_name(known.value) in allowed,
            f"Incorporated in {known.value}; open to {', '.join(wanted)}",
        )

    if kind == RuleKind.STATE:
        known = profile.get("state")
        if known is None:
            return missing("state", "The state")
        return judge(
            "state",
            known.value.strip().lower() in wanted,
            f"Based in {known.value}; open to {', '.join(wanted)}",
        )

    if kind in (RuleKind.MAX_AGE_YEARS, RuleKind.MIN_AGE_YEARS):
        known = profile.get("incorporated_on")
        if known is None:
            return missing("incorporated_on", "The date of incorporation")
        age, limit = _years_since(date.fromisoformat(known.value), today), Decimal(wanted)
        at_most = kind == RuleKind.MAX_AGE_YEARS
        return judge(
            "incorporated_on",
            age <= limit if at_most else age >= limit,
            f"Incorporated on {known.value}, {age:.1f} years ago; "
            f"{'at most' if at_most else 'at least'} {limit.normalize():f} years",
        )

    if kind == RuleKind.SECTOR:
        known = profile.get("sectors")
        technologies = profile.get("technologies")
        if known is None and technologies is None:
            return missing("sectors", "What the company works on")
        ours = {*(known.value if known else ()), *(technologies.value if technologies else ())}
        shared = sorted(o for o in ours if any(_same_field(o, w) for w in wanted))
        if shared:
            return answer("sectors", Finding.MET, f"Works in {', '.join(shared)}")
        # Funders name fields loosely, so no overlap is a question, not a refusal.
        return answer(
            "sectors",
            Finding.CHECK,
            f"The funder names {', '.join(wanted)}; ask whether the company's work counts",
        )

    if kind == RuleKind.STAGE:
        known = profile.get("stage")
        if known is None:
            return missing("stage", "The company's stage")
        return judge(
            "stage", known.value in wanted, f"At {known.value}; open to {', '.join(wanted)}"
        )

    if kind in (RuleKind.MIN_TRL, RuleKind.MAX_TRL):
        known = profile.get("trl")
        if known is None:
            return missing("trl", "The technology readiness level")
        at_most = kind == RuleKind.MAX_TRL
        return judge(
            "trl",
            known.value <= wanted if at_most else known.value >= wanted,
            f"At TRL {known.value}; {'at most' if at_most else 'at least'} TRL {wanted}",
        )

    if kind in (RuleKind.MAX_REVENUE, RuleKind.MIN_REVENUE):
        known = profile.get("annual_revenue")
        if known is None:
            return missing("annual_revenue", "Last year's revenue")
        ours_, limit = Decimal(known.value), Decimal(wanted)
        at_most = kind == RuleKind.MAX_REVENUE
        return judge(
            "annual_revenue",
            ours_ <= limit if at_most else ours_ >= limit,
            f"Revenue INR {ours_:,.0f}; {'at most' if at_most else 'at least'} INR {limit:,.0f}",
        )

    if kind == RuleKind.INDIAN_OWNERSHIP:
        known = profile.get("indian_ownership_percent")
        if known is None:
            return missing("indian_ownership_percent", "Indian shareholding")
        return judge(
            "indian_ownership_percent",
            Decimal(known.value) >= Decimal(wanted),
            f"{known.value}% held by Indians; at least {wanted}%",
        )

    support = profile.get("prior_support")
    if support is None:
        return missing("prior_support", "Earlier grants and assistance")
    if kind == RuleKind.MAX_PRIOR_SUPPORT:
        foreign = {s["currency"] for s in support.value} - {"INR"}
        if foreign:
            return answer(
                "prior_support",
                Finding.CHECK,
                f"Some support was in {', '.join(sorted(foreign))}; compare it by hand",
            )
        total = sum((Decimal(s["amount"]) for s in support.value), Decimal(0))
        return judge(
            "prior_support",
            total <= Decimal(wanted),
            f"INR {total:,.0f} received before; at most INR {Decimal(wanted):,.0f}",
        )
    # NOT_ALREADY_SUPPORTED
    hits = [
        s for s in support.value
        if any(_names_match(w, s.get(k) or "") for w in wanted for k in ("source", "programme"))
    ]  # fmt: skip
    if hits:
        named = ", ".join(s.get("programme") or s["source"] for s in hits)
        return answer("prior_support", Finding.NOT_MET, f"Already supported by {named}")
    if support.value:
        return answer(
            "prior_support",
            Finding.CHECK,
            f"Not for those supported by {', '.join(wanted)}. The company has had other support, "
            "so ask the funder whether it counts",
        )
    return answer("prior_support", Finding.MET, "No earlier support is recorded")


def _same_field(ours: str, theirs: str) -> bool:
    """ "drones" and "drone" are one field; "ai" is not in "maintenance"."""
    a, b = (re.sub(r"s\b", "", s.replace("-", " ").strip().lower()) for s in (ours, theirs))
    return bool(re.search(rf"\b{re.escape(a)}\b", b) or re.search(rf"\b{re.escape(b)}\b", a))


def assess_eligibility(
    rules: Sequence[Rule],
    profile: CompanyProfile,
    *,
    closes_on: date | None = None,
    is_rolling: bool = False,
    today: date | None = None,
) -> Eligibility:
    """Apply every rule and say what follows, worst answer first."""
    today = today or date.today()
    checks = tuple(_check(rule, profile, today) for rule in rules)
    disclosures = tuple(_disclosure(s) for s in profile.prior_support)

    def result(outcome: Outcome, summary: str) -> Eligibility:
        return Eligibility(outcome, summary, checks, disclosures)

    if closes_on and closes_on < today and not is_rolling:
        return result(Outcome.INELIGIBLE, f"It closed on {closes_on}")
    if not rules:
        return result(
            Outcome.INSUFFICIENT_INFORMATION, "None of the funder's conditions are recorded yet"
        )
    needed = [c for c in checks if c.rule.is_mandatory]
    refused = [c for c in needed if c.finding == Finding.NOT_MET]
    if firm := [c for c in refused if c.rule.confirmed]:
        return result(Outcome.INELIGIBLE, "; ".join(c.reason for c in firm))
    if refused:
        return result(
            Outcome.MANUAL_VERIFICATION,
            "Looks ruled out, but the condition was read by software. Check it on the funder's "
            "page: " + "; ".join(c.reason for c in refused),
        )
    if unknown := [c for c in needed if c.finding == Finding.UNKNOWN]:
        return result(Outcome.INSUFFICIENT_INFORMATION, "; ".join(c.reason for c in unknown))
    doubtful = [c for c in needed if c.finding == Finding.CHECK]
    if doubtful:
        return result(Outcome.MANUAL_VERIFICATION, "; ".join(c.reason for c in doubtful))
    unread = [c for c in needed if not c.rule.confirmed]
    if unread or not needed:
        return result(
            Outcome.MANUAL_VERIFICATION,
            f"{len(unread)} of {len(checks)} conditions have not been compared with the "
            "funder's page" if unread else "No mandatory condition is recorded",
        )  # fmt: skip
    if not any(c.rule.kind == RuleKind.COUNTRY for c in needed):
        return result(Outcome.MANUAL_VERIFICATION, "Record which countries' companies may apply")
    if unproven := [c for c in needed if not c.fact_verified]:
        names = ", ".join(sorted({(c.fact or "a condition").replace("_", " ") for c in unproven}))
        return result(
            Outcome.POTENTIALLY_ELIGIBLE,
            f"Every condition is met on what we say about ourselves; still to be verified: {names}",
        )
    return result(Outcome.ELIGIBLE, "Every recorded condition is met on verified statements")


def _disclosure(support: dict[str, Any]) -> str:
    parts = [f"{support['currency']} {Decimal(support['amount']):,.0f} from {support['source']}"]
    if support.get("purpose"):
        parts.append(f"for {support['purpose']}")
    if support.get("received_on"):
        parts.append(f"on {support['received_on']}")
    return (
        " ".join(parts) + ": disclose it if the programme asks about earlier public support, and "
        "check its rules on overlap"
    )
