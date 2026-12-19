"""Grant eligibility matching and deadline urgency.

Discovery finds grants; this decides which are worth a founder's attention.

Two deliberate choices
----------------------
**Hard gates are separate from soft scoring.** A TRL requirement the company
cannot meet is not a low score, it is a rejection — applying anyway wastes the
two to four weeks a serious application takes. :class:`EligibilityResult`
reports blockers distinctly from fit.

**Unknowns never read as pass.** If a page did not state its TRL band, that is
recorded as unknown rather than treated as satisfied. A grant whose
requirements could not be read is surfaced for a human, not silently ranked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any, Sequence

from src.grants.extraction import ExtractedGrant

__all__ = [
    "CompanyEligibility",
    "EligibilityResult",
    "Urgency",
    "assess_grant",
    "deadline_urgency",
    "rank_grants",
]


class Urgency(StrEnum):
    """How soon a grant closes, relative to the work an application needs."""

    EXPIRED = "expired"
    CRITICAL = "critical"
    URGENT = "urgent"
    SOON = "soon"
    COMFORTABLE = "comfortable"
    ROLLING = "rolling"
    UNKNOWN = "unknown"

    @property
    def is_actionable(self) -> bool:
        """Whether there is still time to produce a credible application."""
        return self not in (Urgency.EXPIRED,)


#: A serious grant application takes two to four weeks of founder time. These
#: thresholds are set against that, not against the calendar.
_CRITICAL_DAYS = 7
_URGENT_DAYS = 21
_SOON_DAYS = 60


def deadline_urgency(
    grant: ExtractedGrant, *, as_of: date | None = None
) -> Urgency:
    """Classify how pressing a grant's deadline is."""
    if grant.is_rolling:
        return Urgency.ROLLING
    if grant.deadline is None:
        # Unknown is not "comfortable". Someone must open the page.
        return Urgency.UNKNOWN

    days = (grant.deadline - (as_of or date.today())).days
    if days < 0:
        return Urgency.EXPIRED
    if days <= _CRITICAL_DAYS:
        return Urgency.CRITICAL
    if days <= _URGENT_DAYS:
        return Urgency.URGENT
    if days <= _SOON_DAYS:
        return Urgency.SOON
    return Urgency.COMFORTABLE


@dataclass(frozen=True)
class CompanyEligibility:
    """The company's position, against which grants are assessed."""

    country: str
    sectors: tuple[str, ...] = ()
    trl_level: int | None = None
    #: Countries the company can legitimately apply from, where it holds an
    #: entity or an eligible collaboration.
    eligible_countries: tuple[str, ...] = ()
    minimum_useful_amount: Decimal | None = None
    currency: str = "INR"

    def countries(self) -> set[str]:
        return {c.lower() for c in (self.country, *self.eligible_countries) if c}


@dataclass(frozen=True)
class EligibilityResult:
    """Whether a grant is worth pursuing, and why."""

    grant: ExtractedGrant
    urgency: Urgency
    blockers: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    matched_sectors: tuple[str, ...] = ()
    score: int = 0

    @property
    def is_eligible(self) -> bool:
        """Whether nothing disqualifies the company outright."""
        return not self.blockers

    @property
    def is_worth_pursuing(self) -> bool:
        """Eligible, still open, and with time to apply."""
        return self.is_eligible and self.urgency.is_actionable

    def render(self) -> str:
        lines = [f"{self.grant.name} — {self.urgency}, score {self.score}/100"]
        for blocker in self.blockers:
            lines.append(f"  BLOCKER: {blocker}")
        for warning in self.warnings:
            lines.append(f"  check: {warning}")
        return "\n".join(lines)

    def as_dict(self) -> dict[str, Any]:
        return {
            "grant": self.grant.as_dict(),
            "urgency": self.urgency,
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
            "matched_sectors": list(self.matched_sectors),
            "score": self.score,
            "is_eligible": self.is_eligible,
            "is_worth_pursuing": self.is_worth_pursuing,
        }


def assess_grant(
    grant: ExtractedGrant,
    company: CompanyEligibility,
    *,
    as_of: date | None = None,
) -> EligibilityResult:
    """Assess one grant against the company.

    Blockers are conditions that disqualify outright: the wrong country, or a
    TRL band the company falls outside. Warnings are things a person must check
    because the page did not say — never treated as satisfied.

    The score ranks eligible grants only; it is not a probability of winning.
    """
    blockers: list[str] = []
    warnings: list[str] = []
    score = 0

    # -- country: a hard gate, and the most common wasted application --------
    if grant.country:
        if grant.country.lower() not in company.countries():
            blockers.append(
                f"Open to {grant.country} applicants; the company is "
                f"{company.country}"
            )
        else:
            score += 20

    # -- TRL: the most common deeptech rejection -----------------------------
    if company.trl_level is None:
        warnings.append("Company TRL is not set, so TRL fit cannot be checked")
    elif grant.trl_min is None and grant.trl_max is None:
        warnings.append("Grant does not state a TRL band; confirm on the page")
    else:
        low = grant.trl_min if grant.trl_min is not None else 1
        high = grant.trl_max if grant.trl_max is not None else 9
        if company.trl_level < low:
            blockers.append(
                f"Requires TRL {low}+; the company is at TRL {company.trl_level}"
            )
        elif company.trl_level > high:
            blockers.append(
                f"Targets up to TRL {high}; the company is at TRL "
                f"{company.trl_level} and is past the intended stage"
            )
        else:
            score += 25

    # -- sector ---------------------------------------------------------------
    matched = tuple(
        s for s in grant.sectors
        if s.lower() in {c.lower() for c in company.sectors}
    )
    if matched:
        score += min(len(matched) * 10, 25)
    elif grant.sectors:
        warnings.append(
            f"Grant names sectors ({', '.join(grant.sectors[:3])}) with no "
            f"overlap; check whether it is sector-agnostic"
        )
    else:
        warnings.append("No sector stated on the page")

    # -- amount ---------------------------------------------------------------
    if company.minimum_useful_amount is not None:
        ceiling = grant.funding_max or grant.funding_min
        if ceiling is None:
            warnings.append("Funding amount not stated; confirm it is material")
        elif grant.currency and grant.currency != company.currency:
            # Converting here would need a rate the platform does not hold, and
            # a stale rate is worse than an explicit unknown.
            warnings.append(
                f"Amount is in {grant.currency}, company threshold is in "
                f"{company.currency}; compare manually"
            )
            score += 10
        elif ceiling < company.minimum_useful_amount:
            blockers.append(
                f"Maximum award {ceiling} is below the {company.minimum_useful_amount} "
                f"threshold; the application effort would exceed the benefit"
            )
        else:
            score += 20

    # -- timing ---------------------------------------------------------------
    urgency = deadline_urgency(grant, as_of=as_of)
    if urgency == Urgency.EXPIRED:
        blockers.append(f"Closed on {grant.deadline}")
    elif urgency == Urgency.ROLLING:
        score += 10
    elif urgency == Urgency.CRITICAL:
        warnings.append(
            f"Closes {grant.deadline}, inside a week. A credible application "
            f"normally takes longer than this"
        )
    elif urgency == Urgency.UNKNOWN:
        warnings.append("No deadline found; open the page before planning work")

    if grant.needs_review:
        warnings.append(
            f"Extraction incomplete: {', '.join(grant.unresolved)}"
        )

    return EligibilityResult(
        grant=grant,
        urgency=urgency,
        blockers=tuple(blockers),
        warnings=tuple(warnings),
        matched_sectors=matched,
        score=min(score, 100),
    )


def rank_grants(
    grants: Sequence[ExtractedGrant],
    company: CompanyEligibility,
    *,
    as_of: date | None = None,
    include_ineligible: bool = False,
) -> list[EligibilityResult]:
    """Assess and order grants by what deserves attention first.

    Ordering puts closing-soon eligible grants ahead of comfortable ones with a
    higher score: a perfect match that closed yesterday is worth nothing, and an
    adequate match closing in ten days is worth acting on today.
    """
    assessed = [assess_grant(g, company, as_of=as_of) for g in grants]

    if not include_ineligible:
        assessed = [a for a in assessed if a.is_worth_pursuing]

    urgency_rank = {
        Urgency.CRITICAL: 0,
        Urgency.URGENT: 1,
        Urgency.SOON: 2,
        Urgency.COMFORTABLE: 3,
        Urgency.ROLLING: 4,
        Urgency.UNKNOWN: 5,
        Urgency.EXPIRED: 6,
    }

    return sorted(
        assessed,
        key=lambda a: (urgency_rank[a.urgency], -a.score, a.grant.name),
    )
