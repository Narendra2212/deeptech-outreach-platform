"""Pure stateless domain utilities (replaces private cross-domain imports)."""

from __future__ import annotations

import re
from urllib.parse import urlparse

_PUBLISHER_HOSTS = frozenset(
    {
        "linkedin.com",
        "twitter.com",
        "x.com",
        "facebook.com",
        "instagram.com",
        "youtube.com",
        "medium.com",
        "substack.com",
        "wikipedia.org",
        "crunchbase.com",
        "pitchbook.com",
        "bloomberg.com",
        "reuters.com",
        "techcrunch.com",
        "yourstory.com",
        "inc42.com",
    }
)


def normalize_email(raw: str) -> str:
    return raw.strip().lower()


def normalize_domain(raw: str) -> str:
    value = raw.strip().lower()
    if "://" not in value:
        value = f"https://{value}"
    host = (urlparse(value).hostname or "").lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def is_publisher_domain(raw_url_or_domain: str) -> bool:
    host = normalize_domain(raw_url_or_domain)
    return any(host == pub or host.endswith(f".{pub}") for pub in _PUBLISHER_HOSTS)


def extract_company_name(raw_url_or_domain: str) -> str:
    host = normalize_domain(raw_url_or_domain)
    if not host:
        return ""
    stem = host.split(".")[0]
    cleaned = re.sub(r"[-_]+", " ", stem).strip()
    return cleaned.title()
