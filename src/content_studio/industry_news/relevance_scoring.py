"""Aerora Dynamics audience & product relevance scoring (separate from Trend Score).

A story can be trending globally yet irrelevant to people who own, paint or inspect large
structures, or moderately covered yet highly relevant to them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from . import config

_FIELD_TERMS: tuple[str, ...] = (
    "painting",
    "paint",
    "coating",
    "coatings",
    "spray",
    "corrosion",
    "rust",
    "blasting",
    "surface preparation",
    "primer",
    "topcoat",
    "film thickness",
    "scaffold",
    "rope access",
    "work at height",
    "working at height",
    "drone",
    "uav",
    "uas",
    "painting robot",
    "repainting",
    "asset integrity",
)

_INDUSTRY_TERMS: tuple[str, ...] = (
    "refinery",
    "storage tank",
    "steel",
    "cement",
    "silo",
    "chimney",
    "shipyard",
    "hull",
    "bridge",
    "wind turbine",
    "power plant",
    "pipeline",
    "offshore",
    "facade",
    "infrastructure",
    "construction",
    "railway",
    "port",
    "petrochemical",
    "tender",
    "contract",
    "maintenance",
)

_AUDIENCE_TERMS: tuple[str, ...] = (
    "india",
    "indian",
    "dgca",
    "niti aayog",
    "bis",
    "startup india",
    "make in india",
    "pli",
    "drone rules",
    "regulation",
    "regulator",
    "safety",
    "worker",
    "workers",
    "accident",
    "fall from height",
    "contractor",
    "plant",
    "msme",
    "osha",
    "certification",
    "training",
)

#: Aligned with product_facts.json: drones that carry a spray system along a large surface.
_PRODUCT_TERMS: tuple[str, ...] = (
    "drone",
    "uav",
    "uas",
    "autonomous",
    "autonomy",
    "robot",
    "robotic",
    "painting",
    "coating",
    "spray",
    "payload",
    "tethered",
    "computer vision",
    "lidar",
    "path planning",
    "inspection",
    "flight",
    "battery",
    "nozzle",
    "facade",
    "high-rise",
    "bvlos",
    "type certificate",
)

_EDUCATIONAL_TERMS: tuple[str, ...] = (
    "how",
    "why",
    "explained",
    "guide",
    "analysis",
    "report",
    "research",
    "data",
    "study",
    "insight",
    "breakdown",
    "standard",
    "risk",
    "lesson",
    "investigation",
    "test",
    "trial",
    "method",
    "compliance",
    "guidelines",
    "inspection",
)

_LOW_RELEVANCE_TERMS: tuple[str, ...] = (
    "celebrity",
    "merch",
    "fashion",
    "movie",
    "music festival",
    "gossip",
    "giveaway",
    "drone show",
    "light show",
    "black friday",
    "best deals",
    "discount",
    "airstrike",
    "missile",
    "warfare",
    "military strike",
    "nail polish",
    "car paint",
)


@dataclass(slots=True)
class RelevanceResult:
    relevance_score: float
    components: dict[str, Any]


def _term_score(
    text_lower: str, terms: tuple[str, ...], *, scale: float = 18.0, base: float = 12.0
) -> float:
    hits = sum(1 for t in terms if re.search(rf"\b{re.escape(t)}\b", text_lower))
    return round(min(100.0, base + hits * scale), 2)


def compute_relevance(
    story: dict[str, Any],
    *,
    importance: float | None = None,
    weights: dict[str, float] | None = None,
) -> RelevanceResult:
    """Compute separate 0..100 Aerora Dynamics Relevance Score."""
    w = dict(weights or config.relevance_weights())
    text = f"{story.get('primary_title') or ''} {story.get('summary') or ''}".lower()
    cats = set(story.get("categories") or [])
    if story.get("category"):
        cats.add(story["category"])
    assets = set(story.get("asset_symbols") or [])

    c_field = _term_score(text, _FIELD_TERMS, scale=19.0, base=10.0)
    if cats & {"Painting and Coatings", "Corrosion and Maintenance", "Drones and UAVs"}:
        c_field = min(100.0, c_field + 18.0)

    c_industry = _term_score(text, _INDUSTRY_TERMS, scale=15.0, base=12.0)
    if assets & {"Storage tanks", "Bridges", "Ships", "Chimneys", "Silos", "Facades", "Towers"}:
        c_industry = min(100.0, c_industry + 14.0)
    elif assets:
        c_industry = min(100.0, c_industry + 8.0)

    c_audience = _term_score(text, _AUDIENCE_TERMS, scale=18.0, base=10.0)
    if cats & {"Regulation and Policy", "Workplace Safety", "Infrastructure"}:
        c_audience = min(100.0, c_audience + 16.0)

    c_product = _term_score(text, _PRODUCT_TERMS, scale=18.0, base=8.0)
    if cats & {"Drones and UAVs", "Robotics and Automation"}:
        c_product = min(100.0, c_product + 14.0)

    c_edu = _term_score(text, _EDUCATIONAL_TERMS, scale=18.0, base=16.0)
    if cats & {
        "Research",
        "Standards and Quality",
        "Regulation and Policy",
        "Workplace Safety",
        "Corrosion and Maintenance",
    }:
        c_edu = min(100.0, c_edu + 12.0)

    c_imp = float(importance if importance is not None else (story.get("importance_score") or 40.0))
    c_imp = round(max(0.0, min(100.0, c_imp)), 2)

    # Penalize purely promotional/fluff topics.
    noise_hits = sum(1 for t in _LOW_RELEVANCE_TERMS if t in text)
    penalty = min(28.0, noise_hits * 12.0)

    components_map = {
        "field": c_field,
        "industry": c_industry,
        "audience": c_audience,
        "product": c_product,
        "educational": c_edu,
        "importance": c_imp,
    }
    total_w = sum(max(0.0, float(w.get(k, 0.0))) for k in components_map)
    norm_w = (
        {k: max(0.0, float(w.get(k, 0.0))) / total_w for k in components_map}
        if total_w > 0
        else {k: 1.0 / len(components_map) for k in components_map}
    )
    score = sum(components_map[k] * norm_w[k] for k in components_map) - penalty
    score = round(max(0.0, min(100.0, score)), 2)

    return RelevanceResult(
        relevance_score=score,
        components={
            **components_map,
            "noise_penalty": penalty,
            "weights_applied": {k: round(v, 4) for k, v in norm_w.items()},
        },
    )
