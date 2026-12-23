"""Conditions on who may apply, and recognising them in a funder's page."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class RuleKind(StrEnum):
    COUNTRY = "country"
    STATE = "state"
    MAX_AGE_YEARS = "max_age_years"
    MIN_AGE_YEARS = "min_age_years"
    DPIIT = "dpiit"
    MSME = "msme"
    INCUBATED = "incubated"
    SECTOR = "sector"
    STAGE = "stage"
    MIN_TRL = "min_trl"
    MAX_TRL = "max_trl"
    MAX_REVENUE = "max_revenue"
    MIN_REVENUE = "min_revenue"
    INDIAN_OWNERSHIP = "indian_ownership"
    MAX_PRIOR_SUPPORT = "max_prior_support"
    #: No support already received from these programmes or funders.
    NOT_ALREADY_SUPPORTED = "not_already_supported"
    #: Needs a partner, such as a university or a foreign company.
    PARTNER = "partner"
    #: Anything else, in the funder's words. A person decides.
    OTHER = "other"


class Finding(StrEnum):
    MET = "met"
    NOT_MET = "not_met"
    UNKNOWN = "unknown"
    CHECK = "check"


@dataclass(frozen=True)
class Rule:
    kind: RuleKind
    value: Any = None
    #: The funder's own words.
    quote: str | None = None
    source_url: str | None = None
    #: A person compared it with the funder's page.
    confirmed: bool = False
    #: False when several kinds of applicant qualify and this is only one route.
    is_mandatory: bool = True
    #: A person's answer to a rule only a person can judge: met or not met.
    ruling: Finding | None = None
    ruling_evidence: str | None = None


_COUNTRY_NAMES = {
    "in": "india",
    "indian": "india",
    "us": "united states",
    "usa": "united states",
    "united states of america": "united states",
    "uk": "united kingdom",
    "great britain": "united kingdom",
    "uae": "united arab emirates",
}


def country_name(name: str) -> str:
    """One name per country, however it was written."""
    name = str(name).strip().lower()
    return _COUNTRY_NAMES.get(name, name)


# -- reading conditions off a page -------------------------------------------------


def _sentence(text: str, start: int, end: int) -> str:
    left = max(text.rfind(c, 0, start) for c in ".;\n•") + 1
    ends = [i for i in (text.find(c, end) for c in ".;\n•") if i != -1]
    return " ".join(text[left : min(ends) + 1 if ends else len(text)].split())[:500]


_YEARS = r"(\d{1,2}|two|three|five|seven|ten)\s*(?:\(\w+\)\s*)?years?"
_WORDS = {"two": 2, "three": 3, "five": 5, "seven": 7, "ten": 10}
_PAGE_RULES: tuple[tuple[RuleKind, str], ...] = (
    (RuleKind.DPIIT, r"dpiit|recogni[sz]ed as a start-?up|start-?up india recogni"),
    (RuleKind.MSME, r"udyam|registered (?:as an? )?msme|msme registration"),
    (RuleKind.INCUBATED, r"(?:must|should|be) (?:be )?(?:currently )?incubated|"
                         r"incubatees? of|recommended by an? (?:recognised |recognized )?incubator"),
    (RuleKind.PARTNER, r"consorti(?:um|a)\b|in partnership with|must (?:partner|collaborate)|"
                       r"joint application|academic partner|bilateral"),
)  # fmt: skip


def rules_in(text: str, *, trl_min: int | None = None, trl_max: int | None = None) -> list[Rule]:
    """Conditions that can be recognised in a page. Proposals for a person to confirm."""
    found: dict[RuleKind, Rule] = {}

    def add(kind: RuleKind, value: Any, match: re.Match) -> None:
        found.setdefault(kind, Rule(kind, value, _sentence(text, *match.span())))

    for kind, pattern in _PAGE_RULES:
        if match := re.search(pattern, text, re.I):
            add(kind, None, match)
    for pattern in (
        rf"(?:not (?:be )?(?:more|older) than|less than|within(?: the last)?|up ?to|not exceeding|"
        rf"maximum(?: of)?|under)\s+{_YEARS}[^.;\n]{{0,60}}"
        rf"(?:incorporat|registr|old|existence|formation)",
        rf"(?:incorporat|register|established|formed)\w*[^.;\n]{{0,60}}"
        rf"(?:not (?:be )?(?:more|older) than|less than|within(?: the last)?|not exceeding|under)"
        rf"\s+{_YEARS}",
    ):
        if match := re.search(pattern, text, re.I):
            years = match.group(1).lower()
            add(RuleKind.MAX_AGE_YEARS, str(_WORDS.get(years, years)), match)
    if match := re.search(
        r"(?:incorporated|registered|based|established) in (india|the united kingdom|the uk|"
        r"the united states|the usa|singapore|israel)\b|\b(indian) (?:company|companies|"
        r"start-?ups?|entit)",
        text,
        re.I,
    ):
        name = (match.group(1) or match.group(2)).lower().removeprefix("the ")
        add(RuleKind.COUNTRY, [country_name(name)], match)
    for kind, level in ((RuleKind.MIN_TRL, trl_min), (RuleKind.MAX_TRL, trl_max)):
        if level and (match := re.search(r"trl|technology readiness", text, re.I)):
            add(kind, level, match)
    return list(found.values())
