"""LinkedIn access policy.

LinkedIn's User Agreement prohibits automated access to its pages, and its
``robots.txt`` disallows nearly every path to non-whitelisted agents. Scraping
profiles is also the conduct at issue in *hiQ v. LinkedIn*, which took years to
resolve and did not end in a general licence to scrape.

The platform's position, enforced here rather than left to discipline:

* **Never fetch linkedin.com.** Not profiles, not company pages, not search.
* **Use search-engine metadata only.** A Google or Bing result's title, URL and
  snippet are the search provider's index, served under that provider's terms.
  Reading them is not accessing LinkedIn.
* **Never harvest contact details from LinkedIn content.** Email addresses come
  from a company's own site or from the person directly, with provenance
  recorded in :mod:`src.investors.enrichment`.
* **Treat a LinkedIn URL as an identifier, not a source.** It is useful for
  deduplication and for a human to open. The platform does not read it.

:func:`assert_not_linkedin_fetch` is the guard. It is called before any HTTP
request this module could make, so a future change that adds a fetch fails
loudly instead of quietly breaching the terms.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "LINKEDIN_HOSTS",
    "LinkedInPolicyError",
    "LinkedInReference",
    "assert_not_linkedin_fetch",
    "is_linkedin_url",
    "parse_linkedin_reference",
]

LINKEDIN_HOSTS: frozenset[str] = frozenset(
    {
        "linkedin.com",
        "www.linkedin.com",
        "in.linkedin.com",
        "uk.linkedin.com",
        "lnkd.in",
    }
)

_PROFILE_RE = re.compile(r"/in/([A-Za-z0-9\-_%]+)")
_COMPANY_RE = re.compile(r"/company/([A-Za-z0-9\-_%]+)")


class LinkedInPolicyError(RuntimeError):
    """Raised when something attempts to fetch LinkedIn directly."""


def is_linkedin_url(url: str) -> bool:
    """Whether a URL points at LinkedIn."""
    host = (urlparse(url or "").hostname or "").lower()
    if not host:
        return False
    return host in LINKEDIN_HOSTS or host.endswith(".linkedin.com")


def assert_not_linkedin_fetch(url: str) -> None:
    """Refuse a direct request to LinkedIn.

    Raises:
        LinkedInPolicyError: If the URL is a LinkedIn host. The message names
            the alternative, because the person hitting this needs to know what
            to do instead, not just that they were stopped.
    """
    if is_linkedin_url(url):
        raise LinkedInPolicyError(
            f"Refusing to fetch {url}. LinkedIn's User Agreement prohibits "
            f"automated access to its pages. Use search-engine metadata via "
            f"src.integrations.linkedin.discovery, and source contact details "
            f"from the firm's own site through src.investors.enrichment."
        )


@dataclass(frozen=True)
class LinkedInReference:
    """A LinkedIn identity derived from search metadata, not from LinkedIn.

    ``url`` is retained so a person can open it. Nothing in the platform reads
    it.
    """

    url: str
    kind: str  # "profile" | "company" | "unknown"
    slug: str | None = None
    display_name: str | None = None
    headline: str | None = None
    #: Which search engine surfaced this, kept as provenance.
    discovered_via: str | None = None

    @property
    def is_profile(self) -> bool:
        return self.kind == "profile"

    @property
    def is_company(self) -> bool:
        return self.kind == "company"

    def as_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "kind": self.kind,
            "slug": self.slug,
            "display_name": self.display_name,
            "headline": self.headline,
            "discovered_via": self.discovered_via,
            # Stated explicitly so a consumer cannot mistake this for scraped
            # profile content.
            "source": "search_engine_metadata",
        }


def parse_linkedin_reference(
    *, url: str, title: str | None = None, discovered_via: str | None = None
) -> LinkedInReference | None:
    """Build a reference from a search result.

    Args:
        url: The LinkedIn URL the search engine returned.
        title: The search result title, which conventionally reads
            "Name - Headline | LinkedIn".
        discovered_via: Search engine name, retained as provenance.

    Returns:
        The reference, or ``None`` if the URL is not a LinkedIn profile or
        company page.
    """
    if not is_linkedin_url(url):
        return None

    profile = _PROFILE_RE.search(url)
    company = _COMPANY_RE.search(url)

    if profile:
        kind, slug = "profile", profile.group(1)
    elif company:
        kind, slug = "company", company.group(1)
    else:
        return None

    display_name: str | None = None
    headline: str | None = None

    if title:
        # "Asha Rao - Partner at Deeptech Capital | LinkedIn"
        cleaned = re.sub(r"\s*\|\s*LinkedIn\s*$", "", title.strip())
        if " - " in cleaned:
            display_name, _, headline = cleaned.partition(" - ")
        else:
            display_name = cleaned
        display_name = (display_name or "").strip() or None
        headline = (headline or "").strip() or None

    return LinkedInReference(
        url=url,
        kind=kind,
        slug=slug,
        display_name=display_name,
        headline=headline,
        discovered_via=discovered_via,
    )
