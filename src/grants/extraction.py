"""Deterministic extraction of grant details from page text.

The previous collector regex-matched a single date format and a single currency
pattern, which silently dropped most of what public funding portals publish.
This module handles the formats those portals actually use, and — more
importantly — reports what it could *not* determine instead of guessing.

Why nothing here is probabilistic
---------------------------------
A missed deadline costs a funding round. A wrongly parsed one is worse than a
missing one, because a missing deadline prompts someone to check while a wrong
one does not. Every function returns ``None`` rather than a best guess, and
:class:`ExtractedGrant.needs_review` says so explicitly.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from src.grants.rules import Rule, rules_in
from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "ExtractedGrant",
    "extract_deadline",
    "extract_funding_range",
    "extract_trl_range",
    "is_rolling_deadline",
    "parse_grant_page",
]

#: Month names, including the abbreviations portals use inconsistently.
_MONTHS = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}

#: Phrases that mean "no fixed deadline". Treating one of these as a date is how
#: a permanently open scheme gets marked expired and dropped from the pipeline.
_ROLLING_MARKERS = (
    "rolling basis",
    "rolling deadline",
    "no deadline",
    "open until further notice",
    "continuous submission",
    "continuously open",
    "always open",
    "ongoing call",
    "accepted year-round",
    "year round",
    "any time",
    "anytime",
)

_DEADLINE_LABELS = (
    "deadline",
    "last date",
    "closing date",
    "closes on",
    "close date",
    "applications close",
    "submission deadline",
    "apply by",
    "due date",
    "cut-off date",
    "cutoff",
)

#: Currency symbols and codes seen on the portals in GOVERNMENT_PORTALS.
_CURRENCY_SYMBOLS = {
    "₹": "INR",
    "rs.": "INR",
    "rs": "INR",
    "inr": "INR",
    "$": "USD",
    "usd": "USD",
    "us$": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "gbp": "GBP",
    "¥": "JPY",
    "jpy": "JPY",
}

#: Indian numbering, which several portals use and a naive parser mangles.
_INDIAN_MULTIPLIERS = {
    "lakh": Decimal(100_000),
    "lakhs": Decimal(100_000),
    "crore": Decimal(10_000_000),
    "crores": Decimal(10_000_000),
}

_SCALE_MULTIPLIERS = {
    "k": Decimal(1_000),
    "m": Decimal(1_000_000),
    "mn": Decimal(1_000_000),
    "bn": Decimal(1_000_000_000),
    "b": Decimal(1_000_000_000),
    "million": Decimal(1_000_000),
    "billion": Decimal(1_000_000_000),
    "thousand": Decimal(1_000),
}


@dataclass(frozen=True)
class ExtractedGrant:
    """What could be determined from a grant page, and what could not.

    ``unresolved`` is the important field. A grant with an unresolved deadline
    is still worth recording — a human can open the page — but it must not be
    treated as having no deadline.
    """

    name: str
    source_url: str
    country: str | None = None
    description: str | None = None
    funding_min: Decimal | None = None
    funding_max: Decimal | None = None
    currency: str | None = None
    deadline: date | None = None
    is_rolling: bool = False
    trl_min: int | None = None
    trl_max: int | None = None
    eligibility: str | None = None
    sectors: tuple[str, ...] = ()
    unresolved: tuple[str, ...] = ()
    #: Conditions recognised in the text, for a person to confirm.
    conditions: tuple[Rule, ...] = ()

    @property
    def needs_review(self) -> bool:
        """Whether a person should open the page before acting on this."""
        return bool(self.unresolved)

    @property
    def has_usable_deadline(self) -> bool:
        return self.deadline is not None or self.is_rolling

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source_url": self.source_url,
            "country": self.country,
            "description": self.description,
            "funding_min": str(self.funding_min) if self.funding_min else None,
            "funding_max": str(self.funding_max) if self.funding_max else None,
            "currency": self.currency,
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "is_rolling": self.is_rolling,
            "trl_min": self.trl_min,
            "trl_max": self.trl_max,
            "eligibility": self.eligibility,
            "sectors": list(self.sectors),
            "unresolved": list(self.unresolved),
            "needs_review": self.needs_review,
        }


def is_rolling_deadline(text: str) -> bool:
    """Whether the page says applications are accepted continuously."""
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _ROLLING_MARKERS)


def _coerce_year(value: int) -> int:
    """Expand a two-digit year. Portals write both 25 and 2025."""
    if value >= 100:
        return value
    # A funding deadline is not in the 1900s.
    return 2000 + value


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(_coerce_year(year), month, day)
    except ValueError:
        return None


def _parse_date_fragment(fragment: str) -> date | None:
    """Parse one date string in any of the formats portals use.

    Ambiguous numeric forms are resolved toward day-first, which is what Indian,
    EU and UK portals use. A US-style month-first date is only chosen when the
    first number cannot be a day.
    """
    text = fragment.strip().lower().replace(",", " ")
    text = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()

    # 15 March 2027 / 15 Mar 2027
    match = re.match(r"^(\d{1,2})\s+([a-z]+)\s+(\d{2,4})$", text)
    if match and match.group(2) in _MONTHS:
        return _safe_date(int(match.group(3)), _MONTHS[match.group(2)], int(match.group(1)))

    # March 15 2027
    match = re.match(r"^([a-z]+)\s+(\d{1,2})\s+(\d{2,4})$", text)
    if match and match.group(1) in _MONTHS:
        return _safe_date(int(match.group(3)), _MONTHS[match.group(1)], int(match.group(2)))

    # 2027-03-15
    match = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$", text)
    if match:
        return _safe_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))

    # 15/03/2027 or 03/15/2027
    match = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$", text)
    if match:
        first, second, year = (int(match.group(i)) for i in (1, 2, 3))
        if first > 12 and second <= 12:
            return _safe_date(year, second, first)
        if second > 12 and first <= 12:
            return _safe_date(year, first, second)
        # Both plausible: day-first, matching the portals we crawl.
        return _safe_date(year, second, first)

    return None


def extract_deadline(text: str) -> tuple[date | None, bool]:
    """Find the application deadline.

    Returns ``(deadline, is_rolling)``. When several dates are labelled as
    deadlines, the **latest** is returned: portals commonly list a first-stage
    and a final deadline, and the final one is what actually closes the call.
    """
    if not text:
        return None, False

    if is_rolling_deadline(text):
        return None, True

    lowered = text.lower()
    found: list[date] = []

    label_pattern = "|".join(re.escape(label) for label in _DEADLINE_LABELS)

    # The window deliberately allows '.', because dotted dates (15.03.2027) are
    # common and excluding periods truncated them at the first separator. It is
    # bounded to 60 characters so an unrelated later date cannot be picked up.
    for match in re.finditer(rf"(?:{label_pattern})[:\s\-–]*([^\n;]{{0,60}})", lowered):
        window = match.group(1)
        for candidate in re.finditer(
            # Ordinal suffixes and a trailing comma after the day are both
            # common ("1st April 2027", "March 15, 2027").
            r"\d{1,2}(?:st|nd|rd|th)?\s+[a-z]+,?\s+\d{2,4}"
            r"|[a-z]+\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{2,4}"
            r"|\d{4}[-/]\d{1,2}[-/]\d{1,2}"
            r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}",
            window,
        ):
            parsed = _parse_date_fragment(candidate.group(0))
            if parsed:
                found.append(parsed)

    if not found:
        return None, False
    return max(found), False


def _parse_amount(number: str, scale: str | None) -> Decimal | None:
    try:
        value = Decimal(number.replace(",", ""))
    except InvalidOperation:
        return None

    if scale:
        scale = scale.strip().lower()
        multiplier = _INDIAN_MULTIPLIERS.get(scale) or _SCALE_MULTIPLIERS.get(scale)
        if multiplier:
            value *= multiplier
    return value


def extract_funding_range(text: str) -> tuple[Decimal | None, Decimal | None, str | None]:
    """Find the funding amount or range.

    Handles Indian lakh/crore notation alongside K/M/B, because several portals
    in the configured set publish in rupees and a naive parser reads
    "₹50 lakh" as fifty.
    """
    if not text:
        return None, None, None

    lowered = text.lower()

    scale_alternation = "|".join(
        sorted((*_INDIAN_MULTIPLIERS, *_SCALE_MULTIPLIERS), key=len, reverse=True)
    )
    indian_alternation = "|".join(_INDIAN_MULTIPLIERS)

    # A currency anchor is required. Without one, "TRL 4 to 7" and "within the
    # last seven years" both parse as money ranges, which is how a grant ends up
    # recorded with a maximum award of 7.
    currency_token = r"(?:[₹$€£¥]|rs\.?|inr|usd|us\$|eur|gbp|jpy)"
    amount = rf"([\d,]+(?:\.\d+)?)\s*({scale_alternation})?"

    currency: str | None = None
    for token, code in _CURRENCY_SYMBOLS.items():
        if token in lowered:
            currency = code
            break
    # Lakh and crore are unambiguously rupees in this domain, so they anchor an
    # amount even where no symbol appears.
    has_indian_scale = re.search(rf"\b(?:{indian_alternation})\b", lowered) is not None
    if currency is None and has_indian_scale:
        currency = "INR"

    if currency is None:
        return None, None, None

    # A range must carry a currency symbol or a scale word on at least one
    # side. With both optional, "TRL 4 to 7" parses as a money range and the
    # grant is recorded with a maximum award of 7.
    separator = r"\s*(?:to|-|–|and)\s*"
    range_patterns = (
        # Symbol on the first figure: "$100,000 to $500,000"
        rf"{currency_token}\s*{amount}{separator}{currency_token}?\s*{amount}",
        # Symbol on the second only: "from 100,000 to $500,000"
        rf"{amount}{separator}{currency_token}\s*{amount}",
        # Scale word on the second: "10 to 50 lakh"
        rf"{amount}{separator}([\d,]+(?:\.\d+)?)\s*({indian_alternation})",
    )

    for pattern in range_patterns:
        range_match = re.search(pattern, lowered)
        if not range_match:
            continue

        low = _parse_amount(range_match.group(1), range_match.group(2))
        high = _parse_amount(range_match.group(3), range_match.group(4))
        if low is None or high is None:
            continue

        # Scale often appears only on the second figure: "10 to 50 lakh" means
        # 10 lakh to 50 lakh, not 10 to 5,000,000.
        if range_match.group(2) is None and range_match.group(4):
            rescaled = _parse_amount(range_match.group(1), range_match.group(4))
            low = rescaled if rescaled is not None else low

        if low > high:
            low, high = high, low
        return low, high, currency

    ceiling = re.search(
        rf"(?:up to|upto|maximum of|max|not exceeding)\s*{currency_token}?\s*{amount}",
        lowered,
    )
    if ceiling:
        value = _parse_amount(ceiling.group(1), ceiling.group(2))
        return None, value, currency

    anchored = re.search(rf"{currency_token}\s*{amount}", lowered)
    if anchored:
        value = _parse_amount(anchored.group(1), anchored.group(2))
        return value, value, currency

    scaled_only = re.search(rf"{amount[:-1]}({indian_alternation}))", lowered)
    if scaled_only:
        value = _parse_amount(scaled_only.group(1), scaled_only.group(2))
        return value, value, currency

    return None, None, currency


def extract_trl_range(text: str) -> tuple[int | None, int | None]:
    """Find a Technology Readiness Level requirement.

    TRL gating is the most common reason a deeptech application is rejected
    outright, so it is worth extracting rather than discovering after applying.
    """
    if not text:
        return None, None

    lowered = text.lower()

    span = re.search(r"trl\s*:?\s*(\d)\s*(?:to|-|–)\s*(?:trl\s*:?\s*)?(\d)", lowered)
    if span:
        low, high = int(span.group(1)), int(span.group(2))
        if 1 <= low <= 9 and 1 <= high <= 9:
            return (low, high) if low <= high else (high, low)

    minimum = re.search(r"(?:minimum|at least|above)\s*trl\s*:?\s*(\d)", lowered)
    if minimum and 1 <= int(minimum.group(1)) <= 9:
        return int(minimum.group(1)), None

    single = re.search(r"trl\s*:?\s*(\d)\b", lowered)
    if single and 1 <= int(single.group(1)) <= 9:
        value = int(single.group(1))
        return value, value

    return None, None


def _extract_eligibility(text: str) -> str | None:
    match = re.search(
        r"(?:eligibility|who can apply|eligible applicants)[:\s]*(.{20,600}?)" r"(?:\n\n|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return None
    return re.sub(r"\s+", " ", match.group(1)).strip()


def parse_grant_page(
    *,
    name: str,
    source_url: str,
    text: str,
    country: str | None = None,
    known_sectors: Iterable[str] = (),
) -> ExtractedGrant:
    """Extract everything determinable from a grant page.

    Args:
        name: Page or programme title.
        source_url: Where this came from, retained as provenance.
        text: Visible page text, already fetched by the crawler.
        country: Country the portal belongs to.
        known_sectors: Sector vocabulary to match against the page.

    Returns:
        The extraction, with ``unresolved`` naming every field that could not be
        determined so a person knows what to check.
    """
    deadline, rolling = extract_deadline(text)
    funding_min, funding_max, currency = extract_funding_range(text)
    trl_min, trl_max = extract_trl_range(text)
    eligibility = _extract_eligibility(text)

    lowered = (text or "").lower()
    sectors = tuple(sector for sector in known_sectors if str(sector).lower() in lowered)

    unresolved: list[str] = []
    if deadline is None and not rolling:
        unresolved.append("deadline")
    if funding_min is None and funding_max is None:
        unresolved.append("funding_amount")
    if eligibility is None:
        unresolved.append("eligibility")

    extraction = ExtractedGrant(
        name=name.strip()[:500],
        source_url=source_url,
        country=country,
        description=re.sub(r"\s+", " ", (text or "")[:2000]).strip() or None,
        funding_min=funding_min,
        funding_max=funding_max,
        currency=currency,
        deadline=deadline,
        is_rolling=rolling,
        trl_min=trl_min,
        trl_max=trl_max,
        eligibility=eligibility,
        sectors=sectors,
        unresolved=tuple(unresolved),
        conditions=tuple(rules_in(text or "", trl_min=trl_min, trl_max=trl_max)),
    )

    if extraction.needs_review:
        logger.debug(
            "Grant extraction incomplete",
            url=source_url,
            unresolved=list(extraction.unresolved),
        )
    return extraction
