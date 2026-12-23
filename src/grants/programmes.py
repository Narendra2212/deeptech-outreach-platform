"""Programmes found: their details, conditions, eligibility, and where to look.

The list is never complete. It holds what the listed sources published when they
were last read and what people added.
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any

from bs4 import BeautifulSoup
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.company.profile import CompanyProfile, load_profile
from src.config.constants import GOVERNMENT_PORTALS, OpportunityType
from src.config.settings import Settings
from src.core.audit import apply_changes, record
from src.core.identity import Principal
from src.database.models import Opportunity
from src.database.types import utcnow
from src.grants.applications import GrantError, save_discovered
from src.grants.discovery import CrawlBudget, DiscoveryResult, GrantDiscoveryService, RobotsCache
from src.grants.eligibility import Eligibility, RuleError, assess_eligibility, clean_rule_value
from src.grants.extraction import ExtractedGrant, parse_grant_page
from src.grants.models import GrantDetail, GrantRule, GrantSource, ProgrammeStatus, SourceKind
from src.grants.rules import Finding, Rule, RuleKind, country_name
from src.utils.site import SiteError, fetch_file

MAX_PDF = 15_000_000
MAX_PDF_PAGES = 150
_READABLE = (
    "text/html", "text/plain", "application/xhtml+xml", "application/pdf",
    "application/rss+xml", "application/atom+xml", "application/xml", "text/xml",
)  # fmt: skip


# -- eligibility ------------------------------------------------------------------


def as_rule(row: GrantRule) -> Rule:
    return Rule(
        kind=row.kind,
        value=row.value,
        quote=row.quote,
        source_url=row.source_url,
        confirmed=row.confirmed_on is not None,
        is_mandatory=row.is_mandatory,
        ruling=row.ruling,
        ruling_evidence=row.ruling_evidence,
    )


async def eligibility_of(
    session: AsyncSession, rows: Sequence[Opportunity], settings: Settings
) -> dict[int, Eligibility]:
    """Eligibility for each programme, against the profile as it stands now."""
    profile = await load_profile(session, settings)
    rules: dict[int, list[GrantRule]] = {}
    ids = [r.id for r in rows]
    for rule in await session.scalars(
        select(GrantRule).where(GrantRule.opportunity_id.in_(ids)).order_by(GrantRule.id)
    ):
        rules.setdefault(rule.opportunity_id, []).append(rule)
    return {row.id: _assess(row, rules.get(row.id, []), profile) for row in rows}


def _assess(row: Opportunity, rules: list[GrantRule], profile: CompanyProfile) -> Eligibility:
    return assess_eligibility(
        [as_rule(r) for r in rules],
        profile,
        closes_on=row.application_closes,
        is_rolling=bool(row.is_rolling),
    )


# -- one programme ------------------------------------------------------------------


class Programmes:
    def __init__(self, session: AsyncSession, by: Principal, settings: Settings):
        self.session = session
        self.by = by
        self.settings = settings

    async def get(self, opportunity_id: int) -> Opportunity:
        row = await self.session.get(Opportunity, opportunity_id)
        if row is None or row.opportunity_type != OpportunityType.GRANT:
            raise LookupError(f"No grant {opportunity_id}")
        return row

    async def detail(self, row: Opportunity) -> GrantDetail:
        held = await self.session.get(GrantDetail, row.id)
        if held is None:
            held = GrantDetail(opportunity_id=row.id)
            self.session.add(held)
            await self.session.flush()
        return held

    async def update(self, row: Opportunity, values: dict[str, Any]) -> GrantDetail:
        """Change what is recorded. ``name`` and the dates are on the shared record."""
        shared = {
            to: values.pop(name)
            for name, to in (
                ("name", "name"),
                ("opens_on", "application_opens"),
                ("closes_on", "application_closes"),
                ("is_rolling", "is_rolling"),
                ("currency", "funding_currency"),
            )
            if name in values
        }
        detail = await self.detail(row)
        changes = apply_changes(row, shared) | apply_changes(detail, values)
        low, high = detail.amount_min, detail.amount_max
        if low is not None and high is not None and low > high:
            raise GrantError("The smallest amount is more than the largest")
        await self.session.flush()
        if changes:
            record(self.session, self.by, "grant.updated", "opportunity", row.id, changes)
        return detail

    async def verify(self, row: Opportunity, evidence: str) -> GrantDetail:
        """A person has compared the record with the funder's page today."""
        detail = await self.detail(row)
        if not detail.funder:
            raise GrantError("Record who the funder is first")
        if detail.status == ProgrammeStatus.UNKNOWN:
            raise GrantError("Record whether it is open first")
        detail.last_verified_on, detail.verified_by = date.today(), self.by.name
        detail.evidence = evidence.strip()
        # From here a crawl no longer overwrites it.
        row.is_verified = True
        await self.session.flush()
        record(self.session, self.by, "grant.verified", "opportunity", row.id, reason=evidence)
        return detail

    async def rules(self, row: Opportunity) -> Sequence[GrantRule]:
        found = await self.session.scalars(
            select(GrantRule).where(GrantRule.opportunity_id == row.id).order_by(GrantRule.id)
        )
        return found.all()

    async def rule(self, row: Opportunity, rule_id: int) -> GrantRule:
        found = await self.session.get(GrantRule, rule_id)
        if found is None or found.opportunity_id != row.id:
            raise LookupError(f"No condition {rule_id} on this programme")
        return found

    async def add_rule(self, row: Opportunity, kind: RuleKind, value: Any, **more: Any):
        """A condition a person read on the funder's page, so it counts as confirmed."""
        if not (more.get("quote") or "").strip():
            raise GrantError("Quote the funder's words")
        try:
            value = clean_rule_value(kind, value)
        except RuleError as exc:
            raise GrantError(str(exc)) from exc
        rule = GrantRule(
            opportunity_id=row.id,
            kind=kind,
            value=value,
            confirmed_by=self.by.name,
            confirmed_on=date.today(),
            **more,
        )
        rule.source_url = rule.source_url or row.application_url
        self.session.add(rule)
        await self.session.flush()
        self._log(row, "rule_added", {kind.value: {"to": value}})
        return rule

    async def confirm_rule(self, row: Opportunity, rule: GrantRule, value: Any = None) -> GrantRule:
        """The condition was compared with the page, and corrected if needed."""
        if value is not None:
            try:
                rule.value = clean_rule_value(rule.kind, value)
            except RuleError as exc:
                raise GrantError(str(exc)) from exc
        rule.confirmed_by, rule.confirmed_on = self.by.name, date.today()
        await self.session.flush()
        self._log(row, "rule_confirmed", {rule.kind.value: {"to": rule.value}})
        return rule

    async def rule_on(
        self, row: Opportunity, rule: GrantRule, is_met: bool, evidence: str
    ) -> GrantRule:
        """Answer a condition that only a person can judge."""
        if rule.kind not in (RuleKind.PARTNER, RuleKind.OTHER):
            raise GrantError("This condition is decided from the company profile; correct it there")
        rule.ruling = Finding.MET if is_met else Finding.NOT_MET
        rule.ruling_evidence, rule.ruled_by = evidence.strip(), self.by.name
        await self.session.flush()
        self._log(row, "rule_decided", {rule.kind.value: {"to": rule.ruling}}, evidence)
        return rule

    async def drop_rule(self, row: Opportunity, rule: GrantRule, reason: str) -> None:
        self._log(
            row,
            "rule_removed",
            {rule.kind.value: {"from": rule.value, "quote": rule.quote}},
            reason,
        )
        await self.session.delete(rule)
        await self.session.flush()

    def _log(self, row: Opportunity, action: str, changes: Any, why: str | None = None) -> None:
        record(self.session, self.by, f"grant.{action}", "opportunity", row.id, changes, why)


async def save_with_rules(
    session: AsyncSession, grants: Iterable[ExtractedGrant], settings: Settings
) -> dict[str, int]:
    """Keep what was read, with the conditions recognised in it as proposals."""
    grants = [g for g in grants if g.source_url]
    counts = await save_discovered(session, grants, settings)
    for grant in grants:
        row = await session.scalar(
            select(Opportunity).where(
                Opportunity.opportunity_type == OpportunityType.GRANT,
                Opportunity.application_url == grant.source_url[:500],
            )
        )
        if row is None or row.is_verified:
            continue
        detail = await session.get(GrantDetail, row.id)
        if detail is None:
            detail = GrantDetail(opportunity_id=row.id)
            session.add(detail)
        detail.amount_min, detail.amount_max = grant.funding_min, grant.funding_max
        # What nobody has touched is read afresh; a person's work is kept.
        await session.execute(
            delete(GrantRule).where(
                GrantRule.opportunity_id == row.id,
                GrantRule.confirmed_on.is_(None),
                GrantRule.ruling.is_(None),
            )
        )
        held = set(
            await session.scalars(select(GrantRule.kind).where(GrantRule.opportunity_id == row.id))
        )
        session.add_all(
            GrantRule(
                opportunity_id=row.id,
                kind=c.kind,
                value=c.value,
                quote=c.quote,
                source_url=grant.source_url[:1000],
            )
            for c in grant.conditions
            if c.kind not in held
        )
    await session.flush()
    return counts


# -- reading sources ----------------------------------------------------------------


def pdf_text(content: bytes) -> str:
    """The text of a PDF. A scanned one has none, and says so."""
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise GrantError(f"The PDF has more than {MAX_PDF_PAGES} pages")
        text = "\n\n".join(page.extract_text() or "" for page in reader.pages)
    except (PyPdfError, ValueError, KeyError, RecursionError) as exc:
        if isinstance(exc, GrantError):
            raise
        raise GrantError("The PDF could not be read") from exc
    if len(text.strip()) < 20:
        raise GrantError("The PDF has no text in it; it may be a scan. Type in what it says.")
    return text


def page_text(markup: str) -> str:
    """What a reader sees, one block to a line."""
    soup = BeautifulSoup(markup, "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header"]):
        tag.decompose()
    return soup.get_text("\n", strip=True)


class PublicFetcher:
    """Reads pages, PDFs and feeds, from public addresses only."""

    async def fetch(self, url: str) -> tuple[str, str] | None:
        _, kind, body, charset = await fetch_file(url, _READABLE, max_bytes=MAX_PDF)
        if kind == "application/pdf":
            text = await asyncio.to_thread(pdf_text, body)
            return "", text
        try:
            markup = body.decode(charset, "replace")
        except LookupError as exc:
            raise SiteError(f"{url} uses an unknown text encoding") from exc
        if kind in ("text/html", "application/xhtml+xml"):
            return markup, page_text(markup)
        return markup, markup


def feed_items(markup: str) -> list[tuple[str, str, str]]:
    """(title, link, summary) of each entry in an RSS or Atom feed."""
    from defusedxml import ElementTree
    from defusedxml.common import DefusedXmlException

    try:
        root = ElementTree.fromstring(markup)
    except (ElementTree.ParseError, DefusedXmlException, ValueError) as exc:
        raise SiteError("This is not a readable RSS or Atom feed") from exc
    items = []
    for node in root.iter():
        if node.tag.rpartition("}")[2] not in ("item", "entry"):
            continue
        held = {"title": "", "link": "", "summary": ""}
        for child in node:
            name = child.tag.rpartition("}")[2]
            text = (child.text or "").strip()
            if name == "link":
                if child.get("rel", "alternate") == "alternate":
                    held["link"] = held["link"] or child.get("href") or text
            elif name == "title":
                held["title"] = text
            elif name in ("description", "summary", "content"):
                held["summary"] = held["summary"] or page_text(text)
        if held["title"] and held["link"].startswith(("http://", "https://")):
            items.append((held["title"], held["link"], held["summary"]))
    return items


async def sources(session: AsyncSession) -> Sequence[GrantSource]:
    """Where to look. The first time, the public portals this system knows of."""
    if not await session.scalar(select(func.count(GrantSource.id))):
        session.add_all(
            GrantSource(
                name=host, url=f"https://{host}", kind=SourceKind.SITE, country=country_name(place)
            )
            for place, hosts in GOVERNMENT_PORTALS.items()
            for host in hosts
        )
        await session.flush()
    rows = await session.scalars(
        select(GrantSource).order_by(GrantSource.country, GrantSource.name)
    )
    return rows.all()


class Reader:
    """Reads sources within one budget, following robots.txt."""

    def __init__(self, settings: Settings, fetcher: Any = None, budget: CrawlBudget | None = None):
        self.fetcher = fetcher or PublicFetcher()
        self.budget = budget or CrawlBudget(min_interval_seconds=settings.crawl_delay)
        self.sectors = settings.company_sectors

        async def robots_text(url: str) -> str:
            page = await self.fetcher.fetch(url)
            return page[1] if page else ""

        self.service = GrantDiscoveryService(
            self.fetcher,
            robots=RobotsCache(user_agent=settings.user_agent, fetch_text=robots_text),
            budget=self.budget,
            respect_robots=settings.robotstxt_obey,
        )

    async def read(self, source: GrantSource) -> DiscoveryResult:
        if source.kind == SourceKind.SITE:
            return await self.service.discover(
                portals={source.country: [source.url]}, sectors=self.sectors
            )
        return await self._read_feed(source)

    async def _read_feed(self, source: GrantSource) -> DiscoveryResult:
        result = DiscoveryResult()
        if not await self.service._allowed(source.url):
            result.robots_blocked += 1
            return result
        page = await self.service._fetch(source.url, result)
        if page is None:
            return result
        try:
            items = feed_items(page[0])
        except SiteError as exc:
            result.errors.append(str(exc))
            return result
        for title, link, summary in items[: self.budget.max_pages_per_portal]:
            if self.budget.exhausted():
                break
            text = summary
            if await self.service._allowed(link):
                await self.service._respect_delay(link)
                if opened := await self.service._fetch(link, result):
                    text = f"{summary}\n{opened[1]}"
            else:
                # What the feed itself says was published for reading.
                result.robots_blocked += 1
            result.grants.append(
                parse_grant_page(
                    name=title,
                    source_url=link,
                    text=text,
                    country=source.country,
                    known_sectors=self.sectors,
                )
            )
        return result


async def search_sources(
    session: AsyncSession,
    settings: Settings,
    *,
    reader: Reader | None = None,
    only: int | None = None,
) -> dict[str, int]:
    """Read every enabled source, committing after each so one failure loses little."""
    reader = reader or Reader(settings)
    wanted = [
        s.id for s in await sources(session) if (s.is_enabled if only is None else s.id == only)
    ]
    await session.commit()
    totals = {"sources": 0, "found": 0, "new": 0, "updated": 0, "kept": 0, "failed": 0}
    for source_id in wanted:
        source = await session.get(GrantSource, source_id)
        if reader.budget.exhausted():
            break
        # Not held across the network: this can take minutes.
        await session.commit()
        read = await reader.read(source)
        saved = await save_with_rules(session, read.grants, settings)
        source.last_read_at = utcnow()
        source.last_result = _describe(read)
        await session.commit()
        totals["sources"] += 1
        totals["found"] += len(read.grants)
        totals["failed"] += read.pages_fetched == 0
        for key, count in saved.items():
            totals[key] += count
    return totals


def _describe(read: DiscoveryResult) -> str:
    if read.pages_fetched == 0 and read.robots_blocked:
        return "The site's robots.txt asks not to be read"
    if read.pages_fetched == 0:
        return f"Could not be read: {read.errors[0]}"[:1000] if read.errors else "Nothing was read"
    said = f"Read {read.pages_fetched} pages and found {len(read.grants)} programmes"
    return f"{said}; {len(read.errors)} pages could not be read" if read.errors else said
