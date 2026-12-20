"""Structured research records.

Adapted from the JSON schemas in vc-fundraising-skill @ 04c37723 (MIT):
``company_profile.schema.json``, ``fund_candidates.schema.json``.

Upstream keeps these as JSON files in a project folder. Here they are typed
records: the platform database holds authoritative state, so a profile is
assembled from the round and company data rather than maintained as a parallel
file. Monetary bounds use :class:`~decimal.Decimal` for consistency with
:mod:`src.finance`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

__all__ = [
    "CompanyProfile",
    "FundCandidate",
    "InvestorPreferences",
    "company_profile_from_round",
]

#: Stage vocabulary used by the upstream schema. Our ``InvestmentStage`` enum
#: uses underscores, so a translation is needed at the boundary.
_STAGE_TO_UPSTREAM = {
    "pre_seed": "pre-seed",
    "seed": "seed",
    "series_a": "series-a",
}


@dataclass(frozen=True)
class InvestorPreferences:
    """What the founder wants from an investor.

    Mirrors ``company_profile.investor_preferences``.
    """

    lead: bool = False
    thesis_keywords: tuple[str, ...] = ()
    avoid: tuple[str, ...] = ()
    warm_intro_preferred: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "lead": self.lead,
            "thesis_keywords": list(self.thesis_keywords),
            "avoid": list(self.avoid),
            "warm_intro_preferred": self.warm_intro_preferred,
        }


@dataclass(frozen=True)
class CompanyProfile:
    """The fundraising brief that drives investor discovery and scoring.

    Mirrors ``company_profile.schema.json``. ``assumptions_made`` and
    ``open_questions`` are carried through from upstream deliberately: a profile
    built from incomplete data should say so rather than present guesses as
    settled facts.
    """

    company_name: str
    one_line_thesis: str
    sector: tuple[str, ...]
    stage: str
    geo: tuple[str, ...]
    business_model: str
    check_size_min: Decimal | None = None
    check_size_max: Decimal | None = None
    total_round_target: Decimal | None = None
    traction_summary: str | None = None
    comparable_companies: tuple[str, ...] = ()
    investor_preferences: InvestorPreferences = field(default_factory=InvestorPreferences)
    assumptions_made: tuple[str, ...] = ()
    open_questions: tuple[str, ...] = ()
    currency: str = "INR"

    @property
    def is_complete(self) -> bool:
        """Whether every field the upstream schema marks required is present."""
        return all(
            (
                self.company_name,
                self.one_line_thesis,
                self.sector,
                self.stage,
                self.geo,
                self.business_model,
                self.check_size_min is not None,
                self.check_size_max is not None,
            )
        )

    def search_queries(self) -> list[str]:
        """Build discovery queries from the profile.

        Combines each sector with the stage and each geography, which is how the
        upstream ``find-vcs`` skill describes sourcing candidates.
        """
        upstream_stage = _STAGE_TO_UPSTREAM.get(self.stage, self.stage)
        queries: list[str] = []
        for sector in self.sector:
            queries.append(f"{sector} {upstream_stage} venture capital firm")
            for geo in self.geo:
                queries.append(f"{sector} {upstream_stage} investors {geo}")
        for keyword in self.investor_preferences.thesis_keywords:
            queries.append(f"{keyword} venture capital thesis")
        # Preserve order while removing duplicates.
        return list(dict.fromkeys(queries))

    def as_dict(self) -> dict[str, Any]:
        """Serialise in the upstream schema's shape."""
        return {
            "company_name": self.company_name,
            "one_line_thesis": self.one_line_thesis,
            "sector": list(self.sector),
            "stage": _STAGE_TO_UPSTREAM.get(self.stage, self.stage),
            "geo": list(self.geo),
            "business_model": self.business_model,
            "check_size_target": [
                str(self.check_size_min) if self.check_size_min is not None else None,
                str(self.check_size_max) if self.check_size_max is not None else None,
            ],
            "total_round_target": (
                str(self.total_round_target) if self.total_round_target is not None else None
            ),
            "currency": self.currency,
            "traction_summary": self.traction_summary,
            "comparable_companies": list(self.comparable_companies),
            "investor_preferences": self.investor_preferences.as_dict(),
            "assumptions_made": list(self.assumptions_made),
            "open_questions": list(self.open_questions),
        }


def company_profile_from_round(
    fundraising_round,
    *,
    company_name: str,
    sector: Sequence[str],
    geo: Sequence[str],
    business_model: str,
    **kwargs: Any,
) -> CompanyProfile:
    """Build a profile from a stored round.

    The round is the authoritative source for stage and cheque bounds, so they
    are read from it rather than passed in, keeping the brief and the database
    from drifting apart.
    """
    assumptions: list[str] = list(kwargs.pop("assumptions_made", ()))
    questions: list[str] = list(kwargs.pop("open_questions", ()))

    if fundraising_round.minimum_check is None or fundraising_round.maximum_check is None:
        questions.append(
            "Round cheque-size bounds are not set; investor cheque-fit scoring "
            "will return zero for every candidate until they are."
        )

    return CompanyProfile(
        company_name=company_name,
        one_line_thesis=kwargs.pop("one_line_thesis", fundraising_round.thesis or ""),
        sector=tuple(sector),
        stage=str(fundraising_round.stage),
        geo=tuple(geo),
        business_model=business_model,
        check_size_min=fundraising_round.minimum_check,
        check_size_max=fundraising_round.maximum_check,
        total_round_target=fundraising_round.target_amount,
        currency=fundraising_round.currency,
        assumptions_made=tuple(assumptions),
        open_questions=tuple(questions),
        **kwargs,
    )


@dataclass(frozen=True)
class FundCandidate:
    """A discovered fund, before scoring.

    Mirrors ``fund_candidates.schema.json``. ``source_urls`` is required in
    spirit: a candidate with no source cannot be verified, and
    :attr:`is_evidenced` makes that visible to anything consuming the list.
    """

    fund_id: str
    fund_name: str
    website: str | None = None
    sectors: tuple[str, ...] = ()
    stages: tuple[str, ...] = ()
    geographies: tuple[str, ...] = ()
    check_size_min: Decimal | None = None
    check_size_max: Decimal | None = None
    leads_rounds: bool | None = None
    portfolio: tuple[str, ...] = ()
    last_fund_vintage: int | None = None
    source_urls: tuple[str, ...] = ()
    discovered_via: str | None = None

    @property
    def is_evidenced(self) -> bool:
        return bool(self.source_urls)

    def to_scoring_input(self) -> dict[str, Any]:
        """Shape this candidate for :func:`src.investors.scoring.score_investor_fit`."""
        return {
            "sectors": list(self.sectors),
            "investment_stages": list(self.stages),
            "geographies": list(self.geographies),
            "ticket_size_min": self.check_size_min,
            "ticket_size_max": self.check_size_max,
            "claim_count": len(self.source_urls),
            "evidenced_claim_count": len(self.source_urls),
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "fund_id": self.fund_id,
            "fund_name": self.fund_name,
            "website": self.website,
            "sectors": list(self.sectors),
            "stages": list(self.stages),
            "geographies": list(self.geographies),
            "check_size_min": str(self.check_size_min) if self.check_size_min else None,
            "check_size_max": str(self.check_size_max) if self.check_size_max else None,
            "leads_rounds": self.leads_rounds,
            "portfolio": list(self.portfolio),
            "last_fund_vintage": self.last_fund_vintage,
            "source_urls": list(self.source_urls),
            "discovered_via": self.discovered_via,
            "is_evidenced": self.is_evidenced,
        }
