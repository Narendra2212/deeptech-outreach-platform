"""Investor contact enrichment.

Implements the ``enrich-vc-contacts`` workflow from vc-fundraising-skill
@ 04c37723 (MIT), using the upstream ``investor_contact.schema.json``
vocabulary.

The provenance distinction is the whole point
--------------------------------------------
Upstream separates ``source_type`` (``public`` / ``probabilistic`` /
``not_found``) from ``contact_tier`` (``confirmed`` / ``inferred`` /
``not_found``). That separation is preserved exactly, because a guessed address
and a published one are not the same thing:

* a **confirmed** address was found published on a retrievable page;
* an **inferred** address was constructed from a firm's observed pattern and
  may not exist;
* **not_found** means no address, which is a legitimate outcome.

:meth:`EnrichedContact.may_contact` gates outreach on a confirmed address unless
inferred contact is explicitly permitted, so a pattern-guessed address cannot
quietly become a send. Verification is delegated to the existing
:mod:`src.email_verification` service rather than reimplemented.

Nothing here scrapes a site that forbids it. Enrichment consumes pages the
platform's crawler already retrieved under its own robots and terms controls.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "ContactEnrichmentService",
    "ContactTier",
    "EnrichedContact",
    "SourceType",
    "infer_email_patterns",
]

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

#: Generic mailboxes. Useful to know a firm has one, but they are not a named
#: decision maker, so they never count as a confirmed personal contact.
_ROLE_LOCAL_PARTS = frozenset(
    {
        "info",
        "contact",
        "hello",
        "team",
        "admin",
        "support",
        "office",
        "press",
        "careers",
        "jobs",
        "pitch",
        "deals",
        "submissions",
        "ir",
        "general",
        "enquiry",
        "enquiries",
        "inquiry",
        "sales",
        "marketing",
        "purchase",
        "purchases",
        "purchasing",
        "procurement",
        "tenders",
        "tender",
        "vendor",
        "vendors",
        "projects",
        "maintenance",
    }
)


class SourceType(StrEnum):
    """Where an address came from. Mirrors upstream ``source_type``."""

    PUBLIC = "public"
    PROBABILISTIC = "probabilistic"
    NOT_FOUND = "not_found"


class ContactTier(StrEnum):
    """How much the address can be trusted. Mirrors upstream ``contact_tier``."""

    CONFIRMED = "confirmed"
    INFERRED = "inferred"
    NOT_FOUND = "not_found"


@dataclass(frozen=True)
class EnrichedContact:
    """An investor contact with explicit provenance.

    Mirrors ``investor_contact.schema.json``.
    """

    fund_id: str
    name: str
    title: str
    firm: str
    source_type: SourceType
    contact_tier: ContactTier
    location: str | None = None
    linkedin: str | None = None
    firm_profile_url: str | None = None
    work_email: str | None = None
    email_confidence: Decimal | None = None
    reason_to_contact: str = ""
    source_urls: tuple[str, ...] = ()
    is_role_account: bool = False

    @property
    def is_confirmed(self) -> bool:
        return self.contact_tier == ContactTier.CONFIRMED

    def may_contact(self, *, allow_inferred: bool = False) -> bool:
        """Whether outreach to this address is permitted.

        Inferred addresses are refused unless explicitly allowed. Sending to a
        pattern-guessed address risks reaching the wrong person or bouncing
        against a firm that never published it, and a bounce is a real cost to
        sender reputation.
        """
        if self.work_email is None:
            return False
        if self.is_role_account:
            return False
        if self.is_confirmed:
            return True
        return allow_inferred and self.contact_tier == ContactTier.INFERRED

    def as_dict(self) -> dict[str, object]:
        return {
            "fund_id": self.fund_id,
            "name": self.name,
            "title": self.title,
            "firm": self.firm,
            "location": self.location,
            "linkedin": self.linkedin,
            "firm_profile_url": self.firm_profile_url,
            "work_email": self.work_email,
            "email_confidence": (
                str(self.email_confidence) if self.email_confidence is not None else None
            ),
            "source_type": self.source_type,
            "contact_tier": self.contact_tier,
            "reason_to_contact": self.reason_to_contact,
            "source_urls": list(self.source_urls),
            "is_role_account": self.is_role_account,
        }


def _local_part(address: str) -> str:
    return address.partition("@")[0].lower()


def is_role_account(address: str) -> bool:
    """Whether an address is a generic mailbox rather than a person."""
    return _local_part(address) in _ROLE_LOCAL_PARTS


def extract_public_emails(text: str, *, domain: str | None = None) -> list[str]:
    """Pull addresses out of already-retrieved page text.

    Args:
        text: Page content the crawler fetched.
        domain: When given, only addresses at this domain are returned, which
            avoids picking up a portfolio company's address from a fund page.
    """
    found = {m.group(0).lower() for m in _EMAIL_RE.finditer(text or "")}
    if domain:
        suffix = f"@{domain.lower().removeprefix('www.')}"
        found = {a for a in found if a.endswith(suffix)}
    return sorted(found)


def infer_email_patterns(full_name: str, domain: str) -> list[str]:
    """Construct candidate addresses from a name and domain.

    These are guesses. Every address returned here is ``PROBABILISTIC`` and must
    never be recorded as confirmed. Ordered by how common each pattern is, so a
    caller testing them tries the likeliest first.
    """
    parts = [p for p in re.split(r"\s+", full_name.strip().lower()) if p]
    if not parts or not domain:
        return []

    first = re.sub(r"[^a-z]", "", parts[0])
    last = re.sub(r"[^a-z]", "", parts[-1]) if len(parts) > 1 else ""
    domain = domain.lower().removeprefix("www.")

    if not first:
        return []

    patterns = [f"{first}@{domain}"]
    if last:
        patterns = [
            f"{first}@{domain}",
            f"{first}.{last}@{domain}",
            f"{first[0]}{last}@{domain}",
            f"{first}{last}@{domain}",
            f"{first}_{last}@{domain}",
            f"{last}@{domain}",
        ]
    return list(dict.fromkeys(patterns))


class ContactEnrichmentService:
    """Builds enriched contacts, keeping confirmed and inferred apart."""

    def __init__(self, *, allow_inference: bool = True):
        """
        Args:
            allow_inference: Whether to construct pattern-based candidates at
                all. Off means only published addresses are ever returned.
        """
        self.allow_inference = allow_inference

    def from_public_page(
        self,
        *,
        fund_id: str,
        name: str,
        title: str,
        firm: str,
        page_text: str,
        page_url: str,
        domain: str | None = None,
        reason_to_contact: str = "",
        **extra,
    ) -> EnrichedContact:
        """Build a contact from an address published on a retrieved page.

        Returns a ``NOT_FOUND`` contact rather than falling back to inference;
        inference is a separate, explicit call so the two can never be confused.
        """
        candidates = extract_public_emails(page_text, domain=domain)
        personal = [a for a in candidates if not is_role_account(a)]

        if personal:
            address = self._best_match(personal, name) or personal[0]
            return EnrichedContact(
                fund_id=fund_id,
                name=name,
                title=title,
                firm=firm,
                work_email=address,
                email_confidence=Decimal("0.95"),
                source_type=SourceType.PUBLIC,
                contact_tier=ContactTier.CONFIRMED,
                firm_profile_url=page_url,
                reason_to_contact=reason_to_contact,
                source_urls=(page_url,),
                **extra,
            )

        if candidates:
            # Only a generic mailbox was published. Record it, but flag it so it
            # is never mistaken for a named decision maker.
            return EnrichedContact(
                fund_id=fund_id,
                name=name,
                title=title,
                firm=firm,
                work_email=candidates[0],
                email_confidence=Decimal("0.60"),
                source_type=SourceType.PUBLIC,
                contact_tier=ContactTier.CONFIRMED,
                firm_profile_url=page_url,
                reason_to_contact=reason_to_contact,
                source_urls=(page_url,),
                is_role_account=True,
                **extra,
            )

        return self.not_found(
            fund_id=fund_id,
            name=name,
            title=title,
            firm=firm,
            reason_to_contact=reason_to_contact,
            firm_profile_url=page_url,
            **extra,
        )

    def infer(
        self,
        *,
        fund_id: str,
        name: str,
        title: str,
        firm: str,
        domain: str,
        reason_to_contact: str = "",
        **extra,
    ) -> EnrichedContact:
        """Build a contact from a constructed address.

        Always ``PROBABILISTIC`` / ``INFERRED``. Returns ``NOT_FOUND`` when
        inference is disabled, so a caller cannot opt out of the distinction by
        calling this instead.
        """
        if not self.allow_inference:
            return self.not_found(
                fund_id=fund_id,
                name=name,
                title=title,
                firm=firm,
                reason_to_contact=reason_to_contact,
                **extra,
            )

        patterns = infer_email_patterns(name, domain)
        if not patterns:
            return self.not_found(
                fund_id=fund_id,
                name=name,
                title=title,
                firm=firm,
                reason_to_contact=reason_to_contact,
                **extra,
            )

        logger.info("Inferred contact address", firm=firm, name=name, candidates=len(patterns))
        return EnrichedContact(
            fund_id=fund_id,
            name=name,
            title=title,
            firm=firm,
            work_email=patterns[0],
            # Deliberately below any confirmed value: this address may not exist.
            email_confidence=Decimal("0.40"),
            source_type=SourceType.PROBABILISTIC,
            contact_tier=ContactTier.INFERRED,
            reason_to_contact=reason_to_contact,
            **extra,
        )

    @staticmethod
    def not_found(*, fund_id: str, name: str, title: str, firm: str, **extra) -> EnrichedContact:
        """A contact with no address. A legitimate, reportable outcome."""
        return EnrichedContact(
            fund_id=fund_id,
            name=name,
            title=title,
            firm=firm,
            work_email=None,
            email_confidence=None,
            source_type=SourceType.NOT_FOUND,
            contact_tier=ContactTier.NOT_FOUND,
            **extra,
        )

    @staticmethod
    def _best_match(addresses: Sequence[str], full_name: str) -> str | None:
        """Pick the published address that best matches the person's name."""
        parts = [re.sub(r"[^a-z]", "", p) for p in full_name.lower().split()]
        parts = [p for p in parts if p]
        if not parts:
            return None

        for address in addresses:
            local = _local_part(address)
            if all(p in local for p in parts):
                return address
        for address in addresses:
            local = _local_part(address)
            if parts[-1] and parts[-1] in local:
                return address
        return None

    @staticmethod
    def contactable(
        contacts: Iterable[EnrichedContact], *, allow_inferred: bool = False
    ) -> list[EnrichedContact]:
        """Filter to contacts outreach may actually use."""
        return [c for c in contacts if c.may_contact(allow_inferred=allow_inferred)]
