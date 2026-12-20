"""Explainable investor fit scoring.

Adapted from outreachr's ``targets.fit_score`` (Apache-2.0, @ 203b66ad) and the
``score-vc-fit`` skill in vc-fundraising-skill (MIT, @ 04c37723).

Two properties matter more than the exact weights:

* **Deterministic.** The same inputs always produce the same score. No language
  model participates, so a ranking can be reproduced and argued with.
* **Explainable.** Every score carries the contributions that produced it. A
  bare number tells a founder nothing about why one investor outranks another,
  and the brief requires fit explanations.

Weights are declared as data in :data:`FIT_CRITERIA` so they can be tuned
without touching the arithmetic.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

__all__ = [
    "FIT_CRITERIA",
    "FitCriterion",
    "FitScore",
    "ScoreContribution",
    "score_investor_fit",
]

ZERO = Decimal(0)
HUNDRED = Decimal(100)


@dataclass(frozen=True)
class FitCriterion:
    """One scoring dimension and what it is worth."""

    key: str
    label: str
    weight: Decimal
    explanation: str


#: Scoring dimensions, weighted to sum to 100.
FIT_CRITERIA: tuple[FitCriterion, ...] = (
    FitCriterion(
        key="sector",
        label="Sector match",
        weight=Decimal(30),
        explanation="Investor states a thesis in the company's sector",
    ),
    FitCriterion(
        key="stage",
        label="Stage match",
        weight=Decimal(25),
        explanation="Investor writes cheques at the round's stage",
    ),
    FitCriterion(
        key="check_size",
        label="Cheque size fit",
        weight=Decimal(20),
        explanation="Typical cheque falls within the round's min and max",
    ),
    FitCriterion(
        key="geography",
        label="Geography",
        weight=Decimal(10),
        explanation="Investor invests in the company's region",
    ),
    FitCriterion(
        key="warm_intro",
        label="Warm introduction",
        weight=Decimal(10),
        explanation="A credible mutual connection can introduce",
    ),
    FitCriterion(
        key="evidence",
        label="Evidence quality",
        weight=Decimal(5),
        explanation="Profile facts are backed by retrievable sources",
    ),
)

_WEIGHT_TOTAL = sum((c.weight for c in FIT_CRITERIA), ZERO)


@dataclass(frozen=True)
class ScoreContribution:
    """What one criterion contributed, and why."""

    key: str
    label: str
    weight: Decimal
    ratio: Decimal
    points: Decimal
    detail: str

    def render(self) -> str:
        return f"{self.label}: {self.points}/{self.weight} — {self.detail}"


@dataclass(frozen=True)
class FitScore:
    """A fit score with the reasoning that produced it."""

    score: Decimal
    contributions: tuple[ScoreContribution, ...] = field(default_factory=tuple)

    @property
    def rationale(self) -> str:
        """Human-readable explanation, suitable for storing on the target."""
        lines = [f"Fit score {self.score}/100"]
        lines.extend(f"  - {c.render()}" for c in self.contributions)
        return "\n".join(lines)

    def as_dict(self) -> dict[str, Any]:
        return {
            "score": str(self.score),
            "contributions": [
                {
                    "key": c.key,
                    "label": c.label,
                    "weight": str(c.weight),
                    "ratio": str(c.ratio),
                    "points": str(c.points),
                    "detail": c.detail,
                }
                for c in self.contributions
            ],
        }


def _norm(values: Sequence[str] | None) -> set[str]:
    return {str(v).strip().lower() for v in (values or []) if str(v).strip()}


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _sector_ratio(investor: Mapping[str, Any], company: Mapping[str, Any]) -> tuple[Decimal, str]:
    investor_sectors = _norm(investor.get("sectors"))
    company_sectors = _norm(company.get("sectors"))
    if not investor_sectors or not company_sectors:
        return ZERO, "No sector data on one side"

    overlap = investor_sectors & company_sectors
    if not overlap:
        return ZERO, "No overlapping sectors"

    # Scored against the company's sectors: covering all of them is a full match.
    ratio = Decimal(len(overlap)) / Decimal(len(company_sectors))
    return min(ratio, Decimal(1)), f"Matches {', '.join(sorted(overlap))}"


def _stage_ratio(investor: Mapping[str, Any], company: Mapping[str, Any]) -> tuple[Decimal, str]:
    stages = _norm(investor.get("investment_stages"))
    target = str(company.get("stage", "")).strip().lower()
    if not stages:
        return ZERO, "Investor stages unknown"
    if not target:
        return ZERO, "Round stage not set"
    if target in stages:
        return Decimal(1), f"Invests at {target}"
    return ZERO, f"Does not list {target}"


def _check_ratio(investor: Mapping[str, Any], company: Mapping[str, Any]) -> tuple[Decimal, str]:
    """Score cheque-size overlap against the round's bounds.

    Full marks when the investor's range sits inside the round's bounds, partial
    when the ranges merely overlap, zero when they are disjoint.
    """
    inv_min = investor.get("ticket_size_min")
    inv_max = investor.get("ticket_size_max")
    round_min = company.get("minimum_check")
    round_max = company.get("maximum_check")

    if inv_min is None and inv_max is None:
        return ZERO, "Investor cheque size unknown"
    if round_min is None and round_max is None:
        return ZERO, "Round cheque bounds not set"

    lo = Decimal(str(inv_min)) if inv_min is not None else Decimal(0)
    hi = Decimal(str(inv_max)) if inv_max is not None else lo
    rlo = Decimal(str(round_min)) if round_min is not None else Decimal(0)
    rhi = Decimal(str(round_max)) if round_max is not None else hi

    if hi < rlo:
        return ZERO, f"Writes up to {hi}, below the {rlo} minimum"
    if lo > rhi:
        return ZERO, f"Writes from {lo}, above the {rhi} maximum"

    if lo >= rlo and hi <= rhi:
        return Decimal(1), f"Cheque range {lo}-{hi} sits inside the round's bounds"

    overlap_lo = max(lo, rlo)
    overlap_hi = min(hi, rhi)
    span = hi - lo
    if span <= ZERO:
        return Decimal(1), f"Cheque size {lo} is within the round's bounds"

    ratio = (overlap_hi - overlap_lo) / span
    return (
        max(ZERO, min(ratio, Decimal(1))),
        f"Cheque range {lo}-{hi} partially overlaps {rlo}-{rhi}",
    )


def _geography_ratio(
    investor: Mapping[str, Any], company: Mapping[str, Any]
) -> tuple[Decimal, str]:
    investor_geos = _norm(investor.get("geographies")) or _norm(
        [investor.get("country")] if investor.get("country") else []
    )
    company_country = str(company.get("country", "")).strip().lower()

    if not investor_geos:
        return ZERO, "Investor geography unknown"
    if not company_country:
        return ZERO, "Company country not set"
    if "global" in investor_geos or company_country in investor_geos:
        return Decimal(1), f"Invests in {company_country or 'this region'}"
    return ZERO, f"Does not list {company_country}"


def _warm_intro_ratio(
    investor: Mapping[str, Any], _company: Mapping[str, Any]
) -> tuple[Decimal, str]:
    """Score the best available introduction path.

    ``strength`` is 0-100 confidence that the connector can actually make the
    introduction; a weak path scores proportionally rather than counting as a
    warm intro.
    """
    intros = investor.get("warm_introductions") or []
    if not intros:
        return ZERO, "No known introduction path"

    best = 0
    name = ""
    for intro in intros:
        strength = intro.get("strength") or 0
        if strength > best:
            best, name = strength, intro.get("connector_name", "")

    if best <= 0:
        return ZERO, "Introduction paths exist but strength is unrated"
    ratio = Decimal(best) / HUNDRED
    return min(ratio, Decimal(1)), f"Via {name or 'a mutual connection'} (strength {best})"


def _evidence_ratio(
    investor: Mapping[str, Any], _company: Mapping[str, Any]
) -> tuple[Decimal, str]:
    """Reward profiles whose facts are backed by retrievable sources."""
    total = investor.get("claim_count") or 0
    evidenced = investor.get("evidenced_claim_count") or 0
    if not total:
        return ZERO, "No recorded claims"
    ratio = Decimal(evidenced) / Decimal(total)
    return (
        min(ratio, Decimal(1)),
        f"{evidenced} of {total} profile facts have a source",
    )


_SCORERS = {
    "sector": _sector_ratio,
    "stage": _stage_ratio,
    "check_size": _check_ratio,
    "geography": _geography_ratio,
    "warm_intro": _warm_intro_ratio,
    "evidence": _evidence_ratio,
}


def score_investor_fit(investor: Mapping[str, Any], company: Mapping[str, Any]) -> FitScore:
    """Score how well an investor fits a round, with reasoning.

    Args:
        investor: Investor attributes — ``sectors``, ``investment_stages``,
            ``ticket_size_min`` / ``ticket_size_max``, ``geographies`` or
            ``country``, ``warm_introductions``, ``claim_count`` and
            ``evidenced_claim_count``.
        company: Round and company attributes — ``sectors``, ``stage``,
            ``minimum_check``, ``maximum_check``, ``country``.

    Returns:
        A score out of 100 with per-criterion contributions. Missing data scores
        zero for that criterion rather than being skipped, so an unresearched
        investor never outranks a researched one by default.
    """
    contributions: list[ScoreContribution] = []
    total = ZERO

    for criterion in FIT_CRITERIA:
        ratio, detail = _SCORERS[criterion.key](investor, company)
        points = _quantize(criterion.weight * ratio)
        total += points
        contributions.append(
            ScoreContribution(
                key=criterion.key,
                label=criterion.label,
                weight=criterion.weight,
                ratio=_quantize(ratio),
                points=points,
                detail=detail,
            )
        )

    return FitScore(score=_quantize(total), contributions=tuple(contributions))
