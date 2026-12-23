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

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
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


def _criterion(key: str, label: str, weight: int, explanation: str) -> FitCriterion:
    return FitCriterion(key, label, Decimal(weight), explanation)


#: What an investor has to say it looks for, in each area this company works in.
THEMES: dict[str, tuple[str, ...]] = {
    "deep_tech": ("deep tech", "deeptech", "deep technology", "frontier", "hardware", "hard tech"),
    "drones_robotics": ("drone", "drones", "uav", "uas", "robotics", "robots", "autonomous"),
    "aerospace": ("aerospace", "aviation", "space", "defence", "defense", "spacetech"),
    "industrial": (
        "industrial", "industrial automation", "automation", "manufacturing", "industry 4.0",
        "infrastructure", "construction",
    ),
    "ai_vision": (
        "ai", "artificial intelligence", "machine learning", "computer vision", "vision",
    ),
}  # fmt: skip

#: Scoring dimensions, weighted to sum to 100.
FIT_CRITERIA: tuple[FitCriterion, ...] = (
    _criterion("deep_tech", "Deep technology", 8, "They say they invest in deep technology"),
    _criterion("drones_robotics", "Drones and robotics", 12, "They say they invest in it"),
    _criterion("aerospace", "Aerospace", 5, "They say they invest in it"),
    _criterion("industrial", "Industrial automation", 8, "They say they invest in it"),
    _criterion("ai_vision", "AI and computer vision", 7, "They say they invest in it"),
    _criterion("stage", "Stage", 12, "They invest at the round's stage"),
    _criterion("geography", "Geography", 8, "They invest in the company's country"),
    _criterion("check_size", "Investment size", 10, "Their usual amount fits the round"),
    _criterion("portfolio", "Related investments", 6, "They already back related companies"),
    _criterion("strategic", "Strategic value", 5, "What they bring besides money"),
    _criterion("activity", "Investing now", 7, "A dated recent investment shows they are active"),
    _criterion("contact", "Way in", 6, "A person we may write to, or an introduction"),
    _criterion("evidence", "Confidence", 6, "How much of this a person has checked"),
)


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


def _themes_in(texts: Sequence[str]) -> dict[str, set[str]]:
    """Which themes the words name. Whole words only: "ai" is not in "retail"."""
    text = " | ".join(str(t).lower() for t in texts)
    return {
        theme: {w for w in words if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", text)}
        for theme, words in THEMES.items()
    }


def _theme(theme: str) -> Callable[..., tuple[Decimal, str]]:
    def ratio(investor: Mapping[str, Any], _company: Mapping[str, Any]) -> tuple[Decimal, str]:
        sectors = investor.get("sectors") or []
        stated = _themes_in([*sectors, investor.get("thesis") or ""])[theme]
        if stated:
            return Decimal(1), f"They name {', '.join(sorted(stated))}"
        return ZERO, "Not something they name" if sectors else "What they invest in is unknown"

    return ratio


def _portfolio_ratio(
    investor: Mapping[str, Any], _company: Mapping[str, Any]
) -> tuple[Decimal, str]:
    related = {str(n).strip() for n in investor.get("related_portfolio") or [] if str(n).strip()}
    for name in investor.get("portfolio") or []:
        if any(_themes_in([name]).values()):
            related.add(str(name).strip())
    if related:
        ratio = Decimal(1) if len(related) > 1 else Decimal("0.6")
        return ratio, f"Backs {', '.join(sorted(related))}"
    if investor.get("portfolio"):
        return ZERO, "No related company among those recorded"
    return ZERO, "Their investments are not recorded"


def _strategic_ratio(
    investor: Mapping[str, Any], _company: Mapping[str, Any]
) -> tuple[Decimal, str]:
    if investor.get("strategic_value"):
        return Decimal(1), str(investor["strategic_value"])
    if investor.get("investor_type") in ("corporate_vc", "government_fund"):
        return Decimal("0.4"), "The kind of investor that can bring more than money; not detailed"
    return ZERO, "Nothing recorded"


def _activity_ratio(investor: Mapping[str, Any], company: Mapping[str, Any]) -> tuple[Decimal, str]:
    recorded = investor.get("last_investment_on")
    if not recorded:
        return ZERO, "No dated investment recorded"
    last = date.fromisoformat(str(recorded))
    months = ((company.get("today") or date.today()) - last).days // 30
    if months <= 12:
        return Decimal(1), f"Last recorded investment on {last}"
    if months <= 24:
        return Decimal("0.5"), f"Last recorded investment on {last}, over a year ago"
    return ZERO, f"Last recorded investment on {last}, over two years ago"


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


def _contact_ratio(investor: Mapping[str, Any], _company: Mapping[str, Any]) -> tuple[Decimal, str]:
    """A usable address, plus the best introduction in proportion to its strength."""
    ratio, said = ZERO, []
    if investor.get("reachable_people"):
        ratio += Decimal("0.6")
        said.append("someone we may write to")
    intros = [i for i in investor.get("warm_introductions") or [] if i.get("strength")]
    if intros:
        best = max(intros, key=lambda i: i["strength"])
        ratio += Decimal("0.4") * min(Decimal(best["strength"]) / HUNDRED, Decimal(1))
        name = best.get("connector_name") or "a mutual connection"
        said.append(f"an introduction via {name} (strength {best['strength']})")
    return ratio, f"We have {' and '.join(said)}" if said else "No way in is recorded"


def _evidence_ratio(
    investor: Mapping[str, Any], _company: Mapping[str, Any]
) -> tuple[Decimal, str]:
    """Reward facts a person has compared with their source."""
    total = investor.get("claim_count") or 0
    evidenced = investor.get("evidenced_claim_count") or 0
    if not total:
        return ZERO, "No recorded claims"
    ratio = Decimal(evidenced) / Decimal(total)
    return (
        min(ratio, Decimal(1)),
        f"{evidenced} of {total} recorded facts checked by a person",
    )


_SCORERS = {
    **{theme: _theme(theme) for theme in THEMES},
    "stage": _stage_ratio,
    "geography": _geography_ratio,
    "check_size": _check_ratio,
    "portfolio": _portfolio_ratio,
    "strategic": _strategic_ratio,
    "activity": _activity_ratio,
    "contact": _contact_ratio,
    "evidence": _evidence_ratio,
}


def score_investor_fit(investor: Mapping[str, Any], company: Mapping[str, Any]) -> FitScore:
    """Score how well an investor fits a round, with reasoning.

    Args:
        investor: What is recorded: ``sectors``, ``thesis``, ``investment_stages``,
            ``ticket_size_min`` / ``ticket_size_max``, ``geographies`` or ``country``,
            ``portfolio``, ``related_portfolio``, ``strategic_value``, ``investor_type``,
            ``last_investment_on``, ``reachable_people``, ``warm_introductions``,
            ``claim_count`` and ``evidenced_claim_count``.
        company: The round: ``stage``, ``minimum_check``, ``maximum_check``, ``country``.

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
