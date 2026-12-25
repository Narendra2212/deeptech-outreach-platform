"""Deterministic industry news categorization, asset extraction, keywords, and sentiment.

Covers drones, coatings and the industries that own large painted structures. An "asset" here is
a kind of structure or a technology a story is about (storage tanks, bridges, epoxy, BVLOS).
Phrase matching only, with zero mandatory AI dependency.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..db import q

#: What a story is filed under when no rule matches it.
FALLBACK_CATEGORY = "Industry News"

CATEGORIES: tuple[str, ...] = (
    "Drones and UAVs",
    "Painting and Coatings",
    "Corrosion and Maintenance",
    "Regulation and Policy",
    "Workplace Safety",
    "Infrastructure",
    "Bridges and Rail",
    "Construction",
    "Oil, Gas and Tanks",
    "Power and Energy",
    "Steel and Cement",
    "Shipbuilding and Ports",
    "Robotics and Automation",
    "AI and Autonomy",
    "Batteries and Components",
    "Standards and Quality",
    "Environment and Emissions",
    "Funding and Startups",
    "Research",
    FALLBACK_CATEGORY,
)

#: Keyword rules per category (phrase match, case-insensitive, word boundaries).
_CATEGORY_RULES: dict[str, tuple[str, ...]] = {
    "Drones and UAVs": (
        "drone",
        "drones",
        "uav",
        "uavs",
        "uas",
        "suas",
        "unmanned aircraft",
        "unmanned aerial",
        "quadcopter",
        "multirotor",
        "vtol",
        "tethered drone",
        "remote pilot",
        "drone pilot",
        "payload",
        "drone swarm",
    ),
    "Painting and Coatings": (
        "paint",
        "paints",
        "painting",
        "painted",
        "coating",
        "coatings",
        "topcoat",
        "primer",
        "epoxy",
        "polyurethane",
        "polyaspartic",
        "spray",
        "spraying",
        "airless",
        "applicator",
        "pigment",
        "film thickness",
        "powder coating",
    ),
    "Corrosion and Maintenance": (
        "corrosion",
        "corroded",
        "rust",
        "maintenance",
        "refurbishment",
        "blasting",
        "surface preparation",
        "asset integrity",
        "inspection",
        "inspections",
        "repair",
        "shutdown",
        "cathodic protection",
        "repainting",
    ),
    "Regulation and Policy": (
        "regulation",
        "regulations",
        "regulatory",
        "regulator",
        "dgca",
        "faa",
        "easa",
        "ministry",
        "bill",
        "policy",
        "rules",
        "licence",
        "license",
        "type certificate",
        "airspace",
        "ban",
        "bvlos",
        "certification",
        "notification",
        "scheme",
        "compliance",
    ),
    "Workplace Safety": (
        "safety",
        "work at height",
        "working at height",
        "fall from height",
        "falls from height",
        "fall protection",
        "scaffold",
        "scaffolding",
        "injury",
        "injuries",
        "fatal",
        "fatality",
        "worker died",
        "workers killed",
        "osha",
        "ppe",
        "accident",
    ),
    "Infrastructure": (
        "infrastructure",
        "highway",
        "highways",
        "airport",
        "metro",
        "dam",
        "tunnel",
        "water tank",
        "transmission tower",
        "smart city",
        "tender",
        "tenders",
        "nhai",
    ),
    "Bridges and Rail": (
        "bridge",
        "bridges",
        "viaduct",
        "flyover",
        "railway",
        "railways",
        "rail",
        "girder",
    ),
    "Construction": (
        "construction",
        "contractor",
        "contractors",
        "facade",
        "high-rise",
        "skyscraper",
        "building site",
        "builder",
        "real estate",
    ),
    "Oil, Gas and Tanks": (
        "oil",
        "gas",
        "refinery",
        "refineries",
        "petrochemical",
        "pipeline",
        "pipelines",
        "storage tank",
        "storage tanks",
        "tank farm",
        "lng",
        "offshore platform",
        "terminal",
    ),
    "Power and Energy": (
        "power plant",
        "wind turbine",
        "wind turbines",
        "wind farm",
        "solar",
        "thermal power",
        "boiler",
        "chimney",
        "cooling tower",
        "hydropower",
        "nuclear",
        "renewable",
        "energy",
    ),
    "Steel and Cement": (
        "steel",
        "steelmaker",
        "cement",
        "silo",
        "silos",
        "blast furnace",
        "steelwork",
        "structural steel",
        "galvanized",
        "galvanised",
    ),
    "Shipbuilding and Ports": (
        "ship",
        "ships",
        "shipyard",
        "shipyards",
        "vessel",
        "hull",
        "dry dock",
        "drydock",
        "port",
        "ports",
        "antifouling",
        "marine",
    ),
    "Robotics and Automation": (
        "robot",
        "robots",
        "robotic",
        "robotics",
        "automation",
        "automated",
        "cobot",
        "crawler",
        "painting robot",
        "gripper",
    ),
    "AI and Autonomy": (
        "artificial intelligence",
        "ai",
        "machine learning",
        "computer vision",
        "autonomy",
        "autonomous",
        "slam",
        "path planning",
        "edge ai",
        "neural network",
    ),
    "Batteries and Components": (
        "battery",
        "batteries",
        "lithium",
        "motor",
        "motors",
        "lidar",
        "sensor",
        "sensors",
        "flight controller",
        "propeller",
        "hydrogen fuel cell",
        "component",
        "components",
    ),
    "Standards and Quality": (
        "iso",
        "astm",
        "ampp",
        "nace",
        "sspc",
        "bis",
        "standard",
        "standards",
        "quality control",
        "adhesion",
        "thickness gauge",
        "warranty",
    ),
    "Environment and Emissions": (
        "voc",
        "vocs",
        "emissions",
        "solvent",
        "overspray",
        "waste",
        "environmental",
        "sustainability",
        "low-carbon",
        "pollution",
    ),
    "Funding and Startups": (
        "startup",
        "startups",
        "funding",
        "raises",
        "raised",
        "series a",
        "series b",
        "seed round",
        "venture",
        "investor",
        "investors",
        "incubator",
        "accelerator",
        "grant",
    ),
    "Research": (
        "research",
        "researchers",
        "study",
        "university",
        "iit",
        "laboratory",
        "scientists",
        "paper",
        "prototype",
        "experiment",
    ),
    FALLBACK_CATEGORY: (
        "industry",
        "market",
        "outlook",
        "demand",
        "forecast",
        "acquisition",
        "merger",
        "trade show",
        "expo",
    ),
}

#: Asset extraction table: the name shown -> the phrases that mean it.
_ASSETS: dict[str, tuple[str, ...]] = {
    "Storage tanks": (
        "storage tank",
        "storage tanks",
        "tank farm",
        "oil tank",
        "water tank",
        "water tanks",
    ),
    "Bridges": ("bridge", "bridges", "viaduct", "flyover"),
    "Ships": ("ship hull", "ship", "ships", "vessel", "vessels", "hull", "hulls"),
    "Chimneys": ("chimney", "chimneys", "smokestack", "flare stack"),
    "Silos": ("silo", "silos"),
    "Wind turbines": ("wind turbine", "wind turbines", "turbine blade", "turbine blades"),
    "Towers": (
        "transmission tower",
        "transmission towers",
        "telecom tower",
        "telecom towers",
        "cooling tower",
        "cooling towers",
        "lattice tower",
    ),
    "Facades": ("facade", "facades", "façade", "façades", "curtain wall"),
    "Pipelines": ("pipeline", "pipelines"),
    "Dams": ("dam", "dams"),
    "Refineries": ("refinery", "refineries", "petrochemical plant"),
    "Steel structures": ("structural steel", "steel structure", "steel structures", "steelwork"),
    "Epoxy": ("epoxy", "epoxies"),
    "Polyurethane": ("polyurethane", "polyurethanes"),
    "Zinc primer": ("zinc-rich", "zinc rich", "zinc primer"),
    "Tethered drones": ("tethered drone", "tethered drones", "tethered uav"),
    "Swarms": ("drone swarm", "drone swarms", "swarm of drones"),
    "BVLOS": ("bvlos", "beyond visual line of sight"),
    "LiDAR": ("lidar",),
    "Batteries": (
        "drone battery",
        "drone batteries",
        "lithium battery",
        "lithium batteries",
        "solid-state battery",
    ),
}

_KNOWN_ENTITIES: tuple[str, ...] = (
    "DGCA",
    "Ministry of Civil Aviation",
    "NITI Aayog",
    "BIS",
    "DPIIT",
    "MeitY",
    "DRDO",
    "ISRO",
    "NHAI",
    "Indian Railways",
    "Indian Oil",
    "ONGC",
    "NTPC",
    "BPCL",
    "HPCL",
    "GAIL",
    "SAIL",
    "Tata Steel",
    "JSW",
    "Adani",
    "Larsen & Toubro",
    "Reliance",
    "FAA",
    "EASA",
    "OSHA",
    "AMPP",
    "NACE",
    "ISO",
    "DJI",
    "Skydio",
    "ideaForge",
    "Garuda Aerospace",
    "Asian Paints",
    "Berger Paints",
    "AkzoNobel",
    "PPG",
    "Sherwin-Williams",
    "Jotun",
    "Hempel",
    "Nippon Paint",
    "BASF",
    "Kansai",
    "Startup India",
)
#: Names that are ordinary words in another case.
_CASED_ENTITIES = frozenset({"BIS", "SAIL", "GAIL", "ISO", "PPG", "FAA"})

_EVENT_TYPES: dict[str, tuple[str, ...]] = {
    "incident": (
        "accident",
        "collapse",
        "collapsed",
        "collapses",
        "explosion",
        "fatal",
        "killed",
        "dies after",
        "died after",
        "crash",
        "crashed",
        "crashes",
        "caught fire",
        "fell from",
    ),
    "regulatory_action": (
        "dgca",
        "notifies",
        "notified",
        "draft rules",
        "new rules",
        "ban",
        "banned",
        "penalty",
        "fined",
        "approves",
        "approved",
        "rejects",
        "type certificate",
        "waiver",
        "mandatory",
        "guidelines",
        "bill",
    ),
    "contract_award": (
        "contract",
        "awarded",
        "awards",
        "tender",
        "bags order",
        "wins order",
        "order worth",
    ),
    "funding": (
        "raises",
        "raised",
        "funding round",
        "series a",
        "series b",
        "seed round",
        "investment in",
    ),
    "standard_update": (
        "new standard",
        "revised standard",
        "standard published",
        "updated standard",
        "iso standard",
        "astm standard",
    ),
    "research_result": ("researchers", "study finds", "study shows", "university", "scientists"),
    "partnership": (
        "partners",
        "partnership",
        "acquires",
        "acquisition",
        "merger",
        "joint venture",
        "collaborates",
        "signs mou",
    ),
    "product_launch": (
        "launch",
        "launches",
        "launched",
        "unveils",
        "unveiled",
        "introduces",
        "releases",
        "debuts",
        "new product",
    ),
}
_EVENT_RES = {
    evt: re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")\b")
    for evt, words in _EVENT_TYPES.items()
}

_POS_WORDS = frozenset(
    {
        "approval",
        "approved",
        "adoption",
        "launch",
        "launches",
        "milestone",
        "growth",
        "record",
        "partnership",
        "upgrade",
        "recovery",
        "boost",
        "improves",
        "improved",
        "safer",
        "wins",
        "awarded",
        "expands",
        "breakthrough",
        "success",
        "successful",
        "gain",
        "gains",
    }
)
_NEG_WORDS = frozenset(
    {
        "accident",
        "collapse",
        "collapsed",
        "crash",
        "crashed",
        "explosion",
        "fatal",
        "killed",
        "died",
        "injured",
        "injuries",
        "ban",
        "banned",
        "fine",
        "fined",
        "penalty",
        "lawsuit",
        "delay",
        "delayed",
        "shortage",
        "corroded",
        "leak",
        "failure",
        "failed",
        "bankruptcy",
        "investigation",
        "warning",
        "recall",
        "drop",
        "drops",
    }
)


@dataclass(slots=True)
class Classification:
    category: str
    categories: list[str]
    subcategory: str
    primary_asset: str | None
    asset_symbols: list[str]
    keywords: list[str]
    entities: list[str]
    event_type: str
    sentiment: str
    sentiment_confidence: float
    provenance: str = "deterministic"


_ASSET_RES = {
    name: re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")\b", re.I)
    for name, words in _ASSETS.items()
}


def extract_assets(text: str) -> list[str]:
    """The structures and technologies a text names, most mentioned first."""
    found = {name: len(rx.findall(text or "")) for name, rx in _ASSET_RES.items()}
    return [name for name, n in sorted(found.items(), key=lambda kv: (-kv[1], kv[0])) if n]


def _match_categories(text_lower: str) -> list[str]:
    scored: list[tuple[int, str]] = []
    for cat in CATEGORIES:
        hits = 0
        for phrase in _CATEGORY_RULES[cat]:
            if re.search(rf"\b{re.escape(phrase)}\b", text_lower):
                hits += 1
        if hits > 0:
            scored.append((hits, cat))
    scored.sort(key=lambda kv: (kv[1] == FALLBACK_CATEGORY, -kv[0], CATEGORIES.index(kv[1])))
    return [cat for _, cat in scored]


def _extract_entities(text: str) -> list[str]:
    found = []
    for ent in _KNOWN_ENTITIES:
        pattern = rf"\b{re.escape(ent)}\b"
        if re.search(pattern, text, 0 if ent in _CASED_ENTITIES else re.IGNORECASE):
            found.append(ent)
    return found[:12]


def _detect_event_type(text_lower: str) -> str:
    return next((evt for evt, rx in _EVENT_RES.items() if rx.search(text_lower)), "news")


def _analyze_sentiment(text_lower: str) -> tuple[str, float]:
    tokens = re.findall(r"[a-z]+", text_lower)
    pos = sum(1 for t in tokens if t in _POS_WORDS)
    neg = sum(1 for t in tokens if t in _NEG_WORDS)
    total = pos + neg
    if total == 0:
        return "neutral", 0.50
    if pos > 0 and neg > 0:
        ratio = abs(pos - neg) / total
        if ratio < 0.35:
            return "mixed", round(min(0.85, 0.50 + 0.1 * total), 3)
    if pos > neg:
        conf = min(0.95, 0.55 + 0.12 * (pos - neg))
        return "positive", round(conf, 3)
    conf = min(0.95, 0.55 + 0.12 * (neg - pos))
    return "negative", round(conf, 3)


def _extract_keywords(text_lower: str, cats: list[str], assets: list[str]) -> list[str]:
    kws: list[str] = []
    for cat in cats:
        for phrase in _CATEGORY_RULES.get(cat, ()):
            if phrase in text_lower and phrase not in kws:
                kws.append(phrase)
            if len(kws) >= 10:
                return kws
    for sym in assets:
        s = sym.lower()
        if s not in kws:
            kws.append(s)
    return kws[:12]


def classify(
    title: str, description: str = "", *, extra_tags: list[str] | None = None
) -> Classification:
    """Deterministically categorize an industry news item or story."""
    combined = f"{title} {description}".strip()
    if extra_tags:
        combined_with_tags = f"{combined} {' '.join(extra_tags)}"
    else:
        combined_with_tags = combined
    lower = combined_with_tags.lower()

    assets = extract_assets(combined)
    cats = _match_categories(lower)
    cats = cats or [FALLBACK_CATEGORY]

    primary = cats[0]
    subcategory = cats[1] if len(cats) > 1 else ""
    entities = _extract_entities(combined)
    event_type = _detect_event_type(lower)
    sentiment, confidence = _analyze_sentiment(lower)
    keywords = _extract_keywords(lower, cats, assets)

    return Classification(
        category=primary,
        categories=cats[:5],
        subcategory=subcategory,
        primary_asset=assets[0] if assets else None,
        asset_symbols=assets[:10],
        keywords=keywords,
        entities=entities,
        event_type=event_type,
        sentiment=sentiment,
        sentiment_confidence=confidence,
        provenance="deterministic",
    )


def categorize_stories(org_id: int, *, limit: int = 200) -> dict[str, Any]:
    """Categorize stories that have not yet been classified or have updated articles."""
    rows = q(
        """SELECT id, primary_title, summary, updated_at
             FROM industry_news_stories
            WHERE org_id = %s
              AND (categories = '{}' OR primary_asset IS NULL OR updated_at >= now() - interval '2 hours')
            ORDER BY latest_seen_at DESC
            LIMIT %s""",
        (org_id, max(1, int(limit))),
    )
    updated = 0
    for row in rows:
        # Also pull linked article tags/titles to enrich classification.
        items = q(
            """SELECT title, description, metadata
                 FROM industry_news_story_items si
                 JOIN industry_news_items i ON i.id = si.item_id
                WHERE si.story_id = %s AND si.org_id = %s
                LIMIT 10""",
            (row["id"], org_id),
        )
        tags: list[str] = []
        extra_text = []
        for it in items:
            extra_text.append(it.get("title") or "")
            meta = it.get("metadata") or {}
            if isinstance(meta, dict):
                tags.extend(str(t) for t in (meta.get("feed_categories") or [])[:5])
        cls = classify(
            row["primary_title"],
            f"{row.get('summary') or ''} {' '.join(extra_text[:3])}",
            extra_tags=tags,
        )
        q(
            """UPDATE industry_news_stories
                  SET category = %s,
                      categories = %s,
                      subcategory = %s,
                      primary_asset = %s,
                      asset_symbols = %s,
                      keywords = %s,
                      entities = %s,
                      event_type = %s,
                      sentiment = %s,
                      sentiment_confidence = %s,
                      classification_provenance = %s,
                      updated_at = now()
                WHERE id = %s AND org_id = %s""",
            (
                cls.category,
                cls.categories,
                cls.subcategory,
                cls.primary_asset,
                cls.asset_symbols,
                cls.keywords,
                cls.entities,
                cls.event_type,
                cls.sentiment,
                cls.sentiment_confidence,
                cls.provenance,
                row["id"],
                org_id,
            ),
        )
        # Keep item-level categories/assets aligned for search and audit.
        q(
            """UPDATE industry_news_items i
                  SET category = %s, categories = %s, asset_symbols = %s, updated_at = now()
                 FROM industry_news_story_items si
                WHERE si.item_id = i.id AND si.story_id = %s AND i.org_id = %s
                  AND (i.category IS NULL OR i.asset_symbols = '{}')""",
            (cls.category, cls.categories, cls.asset_symbols, row["id"], org_id),
        )
        updated += 1
    return {"org_id": org_id, "categorized": updated}
