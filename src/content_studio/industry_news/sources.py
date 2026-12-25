"""Configurable industry news source registry (Tier 1, Tier 2, topic-specific feeds)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..db import one, q
from .utils import slugify, validate_feed_url


@dataclass(frozen=True, slots=True)
class SourceSeed:
    name: str
    slug: str
    feed_url: str
    publisher: str
    category: str
    tier: int
    reliability_weight: float
    feed_type: str = "rss"
    is_primary_source: bool = False
    fetch_interval_seconds: int = 600


#: Default configurable catalog seeded into `industry_news_sources`: public RSS feeds only. A feed
#: that stops answering shows its error on Sources & Health, where it can be switched off, and a
#: better one added.
DEFAULT_SOURCES: tuple[SourceSeed, ...] = (
    # Tier 1: the trade press of drones and coatings, and the Government of India
    SourceSeed("DroneDJ", "dronedj", "https://dronedj.com/feed/", "DroneDJ", "drones", 1, 0.86),
    SourceSeed(
        "DRONELIFE", "dronelife", "https://dronelife.com/feed/", "DRONELIFE", "drones", 1, 0.90
    ),
    SourceSeed(
        "sUAS News", "suas-news", "https://www.suasnews.com/feed/", "sUAS News", "drones", 1, 0.88
    ),
    SourceSeed(
        "Paint & Coatings Industry",
        "pci-magazine",
        "https://www.pcimag.com/rss",
        "PCI Magazine",
        "coatings",
        1,
        0.92,
        fetch_interval_seconds=1800,
    ),
    SourceSeed(
        "Press Information Bureau",
        "pib-india",
        "https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3",
        "Press Information Bureau",
        "regulation",
        1,
        0.97,
        is_primary_source=True,
        fetch_interval_seconds=1800,
    ),
    # Tier 2: robotics, airspace rules, construction, energy
    SourceSeed(
        "The Robot Report",
        "the-robot-report",
        "https://www.therobotreport.com/feed/",
        "The Robot Report",
        "robotics",
        2,
        0.90,
        fetch_interval_seconds=1800,
    ),
    SourceSeed(
        "Robotics & Automation News",
        "robotics-automation-news",
        "https://roboticsandautomationnews.com/feed/",
        "Robotics & Automation News",
        "robotics",
        2,
        0.80,
        fetch_interval_seconds=1800,
    ),
    SourceSeed(
        "Robohub",
        "robohub",
        "https://robohub.org/feed/",
        "Robohub",
        "research",
        2,
        0.90,
        fetch_interval_seconds=3600,
    ),
    SourceSeed(
        "DroneXL",
        "dronexl",
        "https://dronexl.co/feed/",
        "DroneXL",
        "drones",
        2,
        0.80,
        fetch_interval_seconds=1800,
    ),
    SourceSeed(
        "Unmanned Airspace",
        "unmanned-airspace",
        "https://www.unmannedairspace.info/feed/",
        "Unmanned Airspace",
        "regulation",
        2,
        0.88,
        fetch_interval_seconds=1800,
    ),
    SourceSeed(
        "New Civil Engineer",
        "new-civil-engineer",
        "https://www.newcivilengineer.com/feed/",
        "New Civil Engineer",
        "infrastructure",
        2,
        0.90,
        fetch_interval_seconds=1800,
    ),
    SourceSeed(
        "Offshore Energy",
        "offshore-energy",
        "https://www.offshore-energy.biz/feed/",
        "Offshore Energy",
        "energy",
        2,
        0.86,
        fetch_interval_seconds=1800,
    ),
)


def seed_defaults(org_id: int) -> int:
    """Idempotently seed default sources for ``org_id``. Returns count newly inserted."""
    inserted = 0
    for s in DEFAULT_SOURCES:
        row = one(
            """INSERT INTO industry_news_sources
                 (org_id, name, slug, feed_url, feed_type, publisher, category, tier,
                  reliability_weight, enabled, is_primary_source, fetch_interval_seconds)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,true,%s,%s)
               ON CONFLICT (org_id, slug) DO NOTHING
               RETURNING id""",
            (
                org_id,
                s.name,
                s.slug,
                s.feed_url,
                s.feed_type,
                s.publisher,
                s.category,
                s.tier,
                s.reliability_weight,
                s.is_primary_source,
                s.fetch_interval_seconds,
            ),
        )
        if row is not None:
            inserted += 1
    return inserted


def list_sources(org_id: int, *, enabled_only: bool = False) -> list[dict[str, Any]]:
    where = "WHERE org_id = %s"
    params: list[Any] = [org_id]
    if enabled_only:
        where += " AND enabled = true"
    return q(
        f"""SELECT * FROM industry_news_sources {where}
                 ORDER BY tier ASC, reliability_weight DESC, name ASC""",
        tuple(params),
    )


def due_sources(org_id: int, *, force: bool = False) -> list[dict[str, Any]]:
    """Enabled sources whose fetch interval has elapsed and Retry-After has passed."""
    if force:
        return list_sources(org_id, enabled_only=True)
    return q(
        """SELECT * FROM industry_news_sources
            WHERE org_id = %s AND enabled = true
              AND (retry_after_until IS NULL OR retry_after_until <= now())
              AND (last_fetched_at IS NULL
                   OR last_fetched_at <= now() - make_interval(secs => fetch_interval_seconds))
            ORDER BY last_fetched_at ASC NULLS FIRST, tier ASC, id ASC""",
        (org_id,),
    )


def get_source(source_id: int, org_id: int) -> dict[str, Any] | None:
    return one(
        "SELECT * FROM industry_news_sources WHERE id = %s AND org_id = %s", (source_id, org_id)
    )


def create_source(
    org_id: int,
    *,
    name: str,
    feed_url: str,
    publisher: str = "",
    category: str = "general",
    feed_type: str = "rss",
    tier: int = 2,
    reliability_weight: float = 0.70,
    enabled: bool = True,
    is_primary_source: bool = False,
    fetch_interval_seconds: int = 600,
    resolve_dns: bool = True,
) -> dict[str, Any]:
    clean_url = validate_feed_url(feed_url, resolve_dns=resolve_dns)
    clean_name = name.strip()
    pub = (publisher or clean_name).strip()
    base_slug = slugify(clean_name)
    slug = base_slug
    idx = 2
    while one(
        "SELECT 1 FROM industry_news_sources WHERE org_id = %s AND slug = %s", (org_id, slug)
    ):
        slug = f"{base_slug}-{idx}"
        idx += 1
    row = one(
        """INSERT INTO industry_news_sources
             (org_id, name, slug, feed_url, feed_type, publisher, category, tier,
              reliability_weight, enabled, is_primary_source, fetch_interval_seconds)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           RETURNING *""",
        (
            org_id,
            clean_name,
            slug,
            clean_url,
            feed_type,
            pub,
            category.strip() or "general",
            tier,
            reliability_weight,
            bool(enabled),
            bool(is_primary_source),
            int(fetch_interval_seconds),
        ),
    )
    if row is None:  # pragma: no cover
        raise RuntimeError("Failed to create industry news source.")
    return row


def update_source(
    source_id: int,
    org_id: int,
    fields: dict[str, Any],
    *,
    resolve_dns: bool = True,
) -> dict[str, Any] | None:
    allowed = {
        "name",
        "feed_url",
        "publisher",
        "category",
        "feed_type",
        "tier",
        "reliability_weight",
        "enabled",
        "is_primary_source",
        "fetch_interval_seconds",
    }
    updates: list[str] = []
    params: list[Any] = []
    for key, val in fields.items():
        if key not in allowed or val is None:
            continue
        if key == "feed_url":
            val = validate_feed_url(str(val), resolve_dns=resolve_dns)
        elif key in ("name", "publisher", "category"):
            val = str(val).strip()
        updates.append(f"{key} = %s")
        params.append(val)
    if not updates:
        return get_source(source_id, org_id)
    updates.append("updated_at = now()")
    params.extend([source_id, org_id])
    return one(
        f"""UPDATE industry_news_sources
               SET {', '.join(updates)}
             WHERE id = %s AND org_id = %s
         RETURNING *""",
        tuple(params),
    )


def source_health_status(source: dict[str, Any]) -> str:
    """Human-readable health state: healthy | degraded | error | disabled | pending."""
    if not source.get("enabled"):
        return "disabled"
    if not source.get("last_fetched_at"):
        return "pending"
    if source.get("last_error"):
        if source.get("last_success_at"):
            return "degraded"
        return "error"
    return "healthy"
