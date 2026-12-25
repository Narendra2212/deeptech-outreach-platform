"""What the platform's company profile and product pages say, for the content AI.

The profile is kept on the platform (Company > Profile), so the studio reads it instead of keeping
a second copy. Only facts that belong in public text are read, and only a verified one may back
a claim. Ownership, revenue and funding are never read.
"""

from __future__ import annotations

import logging
import time

log = logging.getLogger(__name__)

PUBLIC_KEYS = (
    "legal_name",
    "country",
    "state",
    "city",
    "stage",
    "product",
    "sectors",
    "technologies",
    "website",
    "dpiit_recognised",
    "udyam_registered",
    "incubator",
)
TTL_SECONDS = 60
_CACHE: tuple[float, list[str], list[str]] | None = None


def _say(value) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return " ".join(str(value).split())


def _read() -> tuple[list[str], list[str]]:
    """(verified statements, recorded but unchecked ones). A failure costs the facts, never the
    draft: with nothing read, no claim is proven."""
    global _CACHE
    if _CACHE and time.monotonic() - _CACHE[0] < TTL_SECONDS:
        return _CACHE[1], _CACHE[2]
    from .db import one, q

    checked: list[str] = []
    stated: list[str] = []
    try:
        if (one("SELECT to_regclass('public.company_facts') AS t") or {}).get("t"):
            for row in q(
                """SELECT key, value, status FROM public.company_facts
                             WHERE superseded_at IS NULL AND value IS NOT NULL
                               AND key = ANY(%s) AND status IN ('verified', 'unverified')
                             ORDER BY key""",
                (list(PUBLIC_KEYS),),
            ):
                line = f"{row['key'].replace('_', ' ').capitalize()}: {_say(row['value'])}"
                (checked if row["status"] == "verified" else stated).append(line)
        if (one("SELECT to_regclass('public.sales_product_claims') AS t") or {}).get("t"):
            checked += [
                f"{r['name']}: {_say(r['statement'])}"
                for r in q("""SELECT p.name, c.statement FROM public.sales_product_claims c
                     JOIN public.sales_products p ON p.id = c.product_id
                    WHERE p.is_active AND c.verified_at IS NOT NULL ORDER BY c.id LIMIT 40""")
            ]
    except Exception:  # noqa: BLE001
        log.warning("The company profile could not be read for the content AI", exc_info=True)
        return [], []
    _CACHE = (time.monotonic(), checked, stated)
    return checked, stated


def invalidate() -> None:
    global _CACHE
    _CACHE = None


def proof() -> str:
    """Lower-case text of everything verified, to look a claim up in."""
    return " ".join(_read()[0]).lower()


def summary() -> str:
    """The section the content AI receives, or "" when the profile is empty."""
    checked, stated = _read()
    parts = []
    if checked:
        parts.append("Verified, may be stated:\n" + "\n".join(f"- {s}" for s in checked))
    if stated:
        parts.append(
            "Recorded but not verified. Use as background; do not state as proven:\n"
            + "\n".join(f"- {s}" for s in stated)
        )
    return "\n".join(parts)
