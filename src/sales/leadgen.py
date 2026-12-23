"""Finding customers: starter segments, reading their websites, making contacts.

Only what an organisation publishes itself is used. An address found on a page
stays a finding until a person decides to use it, and a contact made from one
cannot be written to until a person confirms the lawful basis.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.audit import record
from src.core.identity import Principal
from src.database.types import utcnow
from src.investors.enrichment.contacts import is_role_account
from src.sales.enums import Confidence, LawfulBasis, LeadStage
from src.sales.errors import SalesError
from src.sales.models import (
    AccountFinding,
    FindingKind,
    SalesAccount,
    SalesContact,
    SalesLead,
    SalesSegment,
)
from src.sales.pipeline import Pipeline
from src.utils.site import SiteError, published_emails, published_phones, read_site, same_site

#: Ready-made segments. Editable like any other once added.
STARTERS: dict[str, tuple[str, list[str]]] = {
    "Industrial painting contractors": (
        "Drone painting and coating",
        ["industrial painting contractor", "protective coating contractor"],
    ),
    "Refineries and petrochemicals": (
        "Tank and stack coating and inspection",
        ["oil refinery company", "petrochemical plant company"],
    ),
    "Steel plants": ("Structure coating and inspection", ["steel plant company"]),
    "Cement plants": ("Silo and chimney coating", ["cement manufacturing company"]),
    "EPC contractors": (
        "Work at height on projects",
        ["EPC contractor industrial", "industrial construction contractor"],
    ),
    "Shipyards": ("Hull coating and inspection", ["shipyard", "ship repair yard"]),
    "Power plants": ("Stack and structure inspection", ["thermal power generation company"]),
    "Infrastructure companies": (
        "Bridge and structure coating",
        ["bridge construction company", "infrastructure maintenance company"],
    ),
    "Facility management": (
        "Facade cleaning and painting",
        ["facility management company", "high rise facade maintenance company"],
    ),
    "Government buyers": (
        "Public asset maintenance",
        ["public sector undertaking maintenance department", "port authority"],
    ),
    "System integrators": ("Integration partnership", ["industrial robotics system integrator"]),
    "Drone distributors": ("Distribution partnership", ["industrial drone distributor"]),
}
_TENDER_RE = re.compile(r"\b(tenders?|e-?procurement|bids?|rfq|rfp)\b", re.I)
_VENDOR_RE = re.compile(
    r"\b(vendor|supplier)s?\b.{0,40}\b(regist|enrol|empanel|portal|onboard)", re.I
)

DomainCheck = Callable[[str], Awaitable[bool | None]]


async def receives_mail(domain: str) -> bool | None:
    """Whether a domain can receive mail. ``None`` when DNS did not say."""
    import dns.asyncresolver
    import dns.exception
    import dns.resolver

    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = 5
    try:
        answer = await resolver.resolve(domain, "MX")
        # A single "." means the domain refuses all mail (RFC 7505).
        return any(str(r.exchange) != "." for r in answer)
    except dns.resolver.NXDOMAIN:
        return False
    except dns.resolver.NoAnswer:
        try:
            await resolver.resolve(domain, "A")
            return True
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            return False
        except (dns.exception.DNSException, OSError):
            return None
    except (dns.exception.DNSException, OSError):
        return None


class LeadFinder:
    def __init__(self, session: AsyncSession, by: Principal):
        self.session = session
        self.by = by
        self.pipeline = Pipeline(session, by)

    async def add_starters(self, geographies: list[str]) -> list[SalesSegment]:
        """Add the ready-made segments that are not there yet."""
        known = set(await self.session.scalars(select(SalesSegment.name)))
        made = [
            SalesSegment(name=name, application=use, search_terms=terms, geographies=geographies)
            for name, (use, terms) in STARTERS.items()
            if name not in known
        ]
        self.session.add_all(made)
        await self.session.flush()
        for segment in made:
            record(self.session, self.by, "segment.created", "sales_segment", segment.id)
        return made

    async def research(self, account: SalesAccount, *, read: Any = read_site) -> dict[str, Any]:
        """Read the organisation's own website and keep what it publishes."""
        if not account.domain:
            raise SalesError("Record the organisation's website first")
        try:
            pages = await read(account.domain)
        except SiteError as exc:
            account.researched_at, account.research_note = utcnow(), str(exc)[:2000]
            await self.session.flush()
            return {"pages": [], "new": 0, "problem": str(exc)}
        found: list[tuple[FindingKind, str, str, str]] = [
            (FindingKind.EMAIL, address, context, page.url)
            for address, (page, context) in published_emails(pages, account.domain).items()
        ]
        found += [
            (FindingKind.PHONE, number, context, page.url)
            for number, (page, context) in published_phones(pages).items()
        ]
        for page in pages:
            for url, words in page.links:
                label = f"{words} {url}"
                if not url.startswith(("http://", "https://")) or len(url) > 1000:
                    continue
                if _VENDOR_RE.search(label):
                    found.append((FindingKind.VENDOR_PAGE, url, words, page.url))
                elif _TENDER_RE.search(words):
                    found.append((FindingKind.TENDER_PAGE, url, words, page.url))
        held = {
            (f.kind, f.value): f
            for f in await self.session.scalars(
                select(AccountFinding).where(AccountFinding.account_id == account.id)
            )
        }
        new = 0
        for kind, value, context, url in found[:200]:
            if (kind, value) in held:
                held[kind, value].last_seen_at = utcnow()
                continue
            held[kind, value] = AccountFinding(
                account_id=account.id, kind=kind, value=value, context=context, page_url=url[:1000]
            )
            self.session.add(held[kind, value])
            new += 1
        account.researched_at = utcnow()
        account.research_note = f"Read {len(pages)} pages; home page title: {pages[0].title}"
        for lead in await self.session.scalars(
            select(SalesLead).where(
                SalesLead.account_id == account.id, SalesLead.stage == LeadStage.DISCOVERED
            )
        ):
            if held:
                await self.pipeline.move_lead(lead, LeadStage.ENRICHED)
        await self.session.flush()
        record(
            self.session,
            self.by,
            "account.researched",
            "sales_account",
            account.id,
            {"pages": {"to": [p.url for p in pages]}, "new": {"to": new}},
        )
        return {"pages": [p.url for p in pages], "new": new, "problem": None}

    async def use_email(
        self,
        finding: AccountFinding,
        *,
        full_name: str | None = None,
        title: str | None = None,
        check: DomainCheck = receives_mail,
    ) -> SalesContact:
        """Make a contact from a published address.

        A shared mailbox needs no name. For a personal one a person supplies the
        name; it is never worked out from the address.
        """
        if finding.kind != FindingKind.EMAIL:
            raise SalesError("Only an email address can become a contact")
        if finding.contact_id:
            raise SalesError("This address is already a contact")
        account = await self.session.get(SalesAccount, finding.account_id)
        if not full_name:
            if not is_role_account(finding.value):
                raise SalesError("Give the name of the person this address belongs to")
            full_name = f"{account.name} team"
        if await self.session.scalar(
            select(SalesContact.id).where(func.lower(SalesContact.email) == finding.value)
        ):
            raise SalesError("There is already a contact with this address")
        domain = finding.value.partition("@")[2]
        if await check(domain) is False:
            raise SalesError(f"{domain} does not receive mail")
        contact = await self.pipeline.save_contact(
            None,
            {
                "account_id": account.id,
                "full_name": full_name[:200],
                "title": title,
                "email": finding.value,
                "source_url": finding.page_url,
                "evidence": f"Published on their website: {finding.context}",
                "last_verified_on": finding.last_seen_at.date(),
                "confidence": Confidence.MEDIUM,
                "lawful_basis": LawfulBasis.NONE,
            },
        )
        finding.contact_id = contact.id
        await self.session.flush()
        return contact

    async def confirm_basis(self, contact_ids: list[int], note: str) -> dict[str, Any]:
        """A person confirms these addresses are published for business enquiries.

        Applies only to an address whose page is on the organisation's own site.
        """
        confirmed, refused = 0, []
        for contact in await self.session.scalars(
            select(SalesContact).where(SalesContact.id.in_(contact_ids))
        ):
            account = await self.session.get(SalesAccount, contact.account_id)
            host = re.sub(r"^https?://([^/:]+).*$", r"\1", contact.source_url or "")
            if not contact.email or not account.domain or not same_site(host, account.domain):
                refused.append(
                    {"id": contact.id, "problem": "Not published on the organisation's own site"}
                )
                continue
            await self.pipeline.save_contact(
                contact,
                {
                    "lawful_basis": LawfulBasis.PUBLISHED_BUSINESS_CONTACT,
                    "lawful_basis_note": note,
                },
            )
            confirmed += 1
        return {"confirmed": confirmed, "refused": refused}


async def nightly(
    session: AsyncSession, by: Principal, search: Any, *, segments: int = 2, sites: int = 15,
    read: Any = read_site,
) -> dict[str, int]:  # fmt: skip
    """Search the segments that have waited longest, then read new websites."""
    finder = LeadFinder(session, by)
    counts = {"found": 0, "searched": 0, "read": 0}
    for segment in await session.scalars(
        select(SalesSegment)
        .where(SalesSegment.is_active)
        .order_by(SalesSegment.last_searched_at.asc().nulls_first(), SalesSegment.id)
        .limit(segments)
    ):
        result = await finder.pipeline.discover(segment, search)
        counts["found"] += len(result["created"])
        counts["searched"] += len(result["queries"])
        await session.commit()
    waiting = list(
        await session.scalars(
            select(SalesAccount)
            .where(
                SalesAccount.is_archived.is_(False),
                SalesAccount.domain.is_not(None),
                SalesAccount.researched_at.is_(None)
                | (SalesAccount.researched_at < utcnow() - timedelta(days=90)),
            )
            .order_by(SalesAccount.researched_at.asc().nulls_first(), SalesAccount.id)
            .limit(sites)
        )
    )
    for account in waiting:
        await finder.research(account, read=read)
        # Kept one at a time: a slow site late on must not lose the rest.
        await session.commit()
        counts["read"] += 1
    return counts
