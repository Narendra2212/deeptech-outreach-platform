"""Decoupled Web Discovery & SSRF-Safe Site Scraper for VCs, Fundraisers & B2B Prospects.

Architecture rules:
- Lives strictly inside apps/agent_service/ (ZERO SQLAlchemy / ZERO backend ORM imports).
- Enforces SSRF protection (blocks localhost, private, link-local, metadata IPs).
- Extracts ONLY published emails and verbatim thesis/focus snippets from fetched pages.
- Filters out news publishers, aggregators, and non-contact mailboxes (noreply, careers, hr).
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from typing import Protocol
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from packages.contracts.outreach import (
    CompanyFactDTO,
    JellySignalDTO,
    ScrapeDiscoverRequest,
    ScrapeDiscoverResponse,
    ScrapedProspectDTO,
)

_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")
_BAD_LOCAL_PARTS = re.compile(
    r"^(careers?|jobs?|hr|recruit\w*|press|media|privacy|legal|noreply|no-reply|donotreply|support|help|abuse|postmaster|webmaster|admin|compliance|complaints?)$",
    re.I,
)
_PREFERRED_LOCAL_PARTS = (
    "pitch", "deals", "invest", "investments", "founders", "ventures", "partners",
    "hello", "contact", "info", "enquiries", "enquiry", "sales", "procurement", "bd",
)
_PUBLISHER_DOMAINS = frozenset(
    {
        "linkedin.com", "twitter.com", "x.com", "facebook.com", "instagram.com",
        "youtube.com", "medium.com", "wikipedia.org", "crunchbase.com", "pitchbook.com",
        "techcrunch.com", "yourstory.com", "inc42.com", "bloomberg.com", "reuters.com",
        "duckduckgo.com", "google.com", "bing.com",
    }
)


class WebFetcherPort(Protocol):
    async def search_urls(self, query: str, *, max_results: int) -> list[str]: ...
    async def fetch_html(self, url: str) -> tuple[str, str]:
        """Returns (final_url, html_text)."""
        ...


def is_safe_public_url(raw_url: str) -> bool:
    """SSRF guardrail: only allow http/https URLs pointing to public, non-private hosts."""
    try:
        parsed = urlparse(raw_url)
    except Exception:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower().strip(".")
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local") or host.endswith(".internal"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
        return True
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            addr = info[4][0]
            ip = ipaddress.ip_address(addr)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
    except OSError:
        # Allow DNS failure to surface as fetch error rather than crashing validation
        return True
    return True


def _host_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower().strip(".")
    return host[4:] if host.startswith("www.") else host


def _is_publisher(url: str) -> bool:
    host = _host_of(url)
    return any(host == pub or host.endswith(f".{pub}") for pub in _PUBLISHER_DOMAINS)


def _extract_org_name(soup: BeautifulSoup, url: str) -> str:
    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    if title:
        clean = re.split(r"\s*[|\-–—:]\s*", title)[0].strip()
        if 2 <= len(clean) <= 80:
            return clean
    host = _host_of(url)
    return host.split(".")[0].replace("-", " ").replace("_", " ").title() or "Unknown Org"


def _extract_facts(soup: BeautifulSoup, page_url: str, max_facts: int = 4) -> list[CompanyFactDTO]:
    facts: list[CompanyFactDTO] = []
    seen: set[str] = set()

    meta_desc = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    if meta_desc and meta_desc.get("content"):
        txt = re.sub(r"\s+", " ", str(meta_desc["content"])).strip()
        if 20 <= len(txt) <= 400:
            seen.add(txt.lower())
            facts.append(CompanyFactDTO(quote=txt, url=page_url))

    for tag in soup.find_all(["p", "h1", "h2", "li"]):
        if len(facts) >= max_facts:
            break
        txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
        if 35 <= len(txt) <= 360 and txt.lower() not in seen:
            # Skip cookie/nav boilerplate
            if re.search(r"\b(cookie|privacy policy|all rights reserved|sign in|log in)\b", txt, re.I):
                continue
            seen.add(txt.lower())
            facts.append(CompanyFactDTO(quote=txt, url=page_url))
    return facts


def _extract_emails(soup: BeautifulSoup, raw_html: str) -> list[str]:
    found: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        if href.lower().startswith("mailto:"):
            addr = href[7:].split("?")[0].strip().lower()
            if _EMAIL_RE.fullmatch(addr):
                found.add(addr)
    for m in _EMAIL_RE.findall(raw_html):
        found.add(m.lower())

    filtered: list[str] = []
    for email in found:
        local, _, dom = email.partition("@")
        if _BAD_LOCAL_PARTS.match(local):
            continue
        if dom.endswith((".png", ".jpg", ".jpeg", ".svg", ".webp", ".css", ".js")):
            continue
        filtered.append(email)

    def _rank(e: str) -> tuple[int, str]:
        local = e.partition("@")[0]
        for idx, pref in enumerate(_PREFERRED_LOCAL_PARTS):
            if local == pref or local.startswith(pref):
                return (idx, e)
        return (len(_PREFERRED_LOCAL_PARTS), e)

    return sorted(filtered, key=_rank)


def _find_contact_subpage(soup: BeautifulSoup, base_url: str) -> str | None:
    base_host = _host_of(base_url)
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        text = a.get_text(" ", strip=True).lower()
        if any(k in href.lower() or k in text for k in ("contact", "pitch", "team", "about", "submit")):
            candidate = urljoin(base_url, href)
            if _host_of(candidate) == base_host and is_safe_public_url(candidate):
                return candidate
    return None


def _decode_ddg_href(href: str) -> str:
    """Unwrap DuckDuckGo redirect URLs (`//duckduckgo.com/l/?uddg=https%3A...`)."""
    if "uddg=" in href:
        parsed = urlparse(href if href.startswith(("http://", "https://")) else f"https:{href}")
        uddg = parse_qs(parsed.query).get("uddg")
        if uddg:
            return unquote(uddg[0])
    return href


class HttpxWebFetcher:
    """HTTP fetcher + web search adapter (Tavily -> SerpAPI -> DuckDuckGo fallback)."""

    def __init__(self, timeout_s: float = 12.0) -> None:
        self._timeout = timeout_s
        self._headers = {
            "User-Agent": "Mozilla/5.0 (compatible; AeroraResearchBot/1.0; +https://aeroradynamics.com)"
        }

    def _filter_urls(self, raw_urls: list[str], *, cap: int) -> list[str]:
        urls: list[str] = []
        for href in raw_urls:
            u = (href or "").strip()
            if u.startswith(("http://", "https://")) and not _is_publisher(u) and is_safe_public_url(u):
                if u not in urls:
                    urls.append(u)
            if len(urls) >= cap:
                break
        return urls

    async def _search_tavily(self, query: str, *, api_key: str, cap: int) -> list[str]:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": api_key,
                    "query": query,
                    "max_results": min(20, cap),
                    "include_answer": False,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        return self._filter_urls([item.get("url", "") for item in data.get("results", [])], cap=cap)

    async def _search_serpapi(self, query: str, *, api_key: str, cap: int) -> list[str]:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.get(
                "https://serpapi.com/search",
                params={"api_key": api_key, "engine": "google", "q": query, "num": min(30, cap)},
            )
            resp.raise_for_status()
            data = resp.json()
        return self._filter_urls(
            [item.get("link", "") for item in data.get("organic_results", [])], cap=cap
        )

    async def _search_ddg(self, query: str, *, cap: int) -> list[str]:
        search_url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
        async with httpx.AsyncClient(
            timeout=self._timeout, follow_redirects=True, headers=self._headers
        ) as client:
            resp = await client.get(search_url)
            resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        raw = [_decode_ddg_href(str(a["href"])) for a in soup.select("a.result__a[href]")]
        return self._filter_urls(raw, cap=cap)

    async def search_urls(self, query: str, *, max_results: int) -> list[str]:
        cap = max_results * 2
        tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
        if tavily_key:
            try:
                urls = await self._search_tavily(query, api_key=tavily_key, cap=cap)
                if urls:
                    return urls
            except Exception:
                pass

        serpapi_key = os.getenv("SERPAPI_KEY", "").strip()
        if serpapi_key:
            try:
                urls = await self._search_serpapi(query, api_key=serpapi_key, cap=cap)
                if urls:
                    return urls
            except Exception:
                pass

        # Zero-key fallback: DuckDuckGo HTML
        try:
            return await self._search_ddg(query, cap=cap)
        except Exception:
            return []

    async def fetch_html(self, url: str) -> tuple[str, str]:
        if not is_safe_public_url(url):
            raise ValueError(f"Blocked unsafe/private URL: {url}")
        async with httpx.AsyncClient(timeout=self._timeout, follow_redirects=True, headers=self._headers) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return str(resp.url), resp.text[:300_000]


class ProspectDiscoveryService:
    """Searches web & scrapes public VC/company sites into structured Prospect records."""

    def __init__(self, fetcher: WebFetcherPort | None = None) -> None:
        self._fetcher = fetcher or HttpxWebFetcher()

    async def discover(self, req: ScrapeDiscoverRequest) -> ScrapeDiscoverResponse:
        candidate_urls: list[str] = []
        skipped: list[dict[str, str]] = []

        for raw in req.seed_urls:
            u = raw.strip()
            if not u:
                continue
            if not u.startswith(("http://", "https://")):
                u = f"https://{u}"
            if not is_safe_public_url(u):
                skipped.append({"url": u, "reason": "Blocked by SSRF guardrail (private/local host)"})
                continue
            if u not in candidate_urls:
                candidate_urls.append(u)

        if len(candidate_urls) < req.max_results:
            audience_hint = "venture capital fund investor pitch" if req.audience == "investors" else "official website contact"
            search_query = f"{req.query} {req.geography} {audience_hint}".strip()
            discovered = await self._fetcher.search_urls(search_query, max_results=req.max_results)
            for u in discovered:
                if u not in candidate_urls:
                    candidate_urls.append(u)

        prospects: list[ScrapedProspectDTO] = []
        seen_hosts: set[str] = set()
        scanned = 0

        for url in candidate_urls:
            if len(prospects) >= req.max_results:
                break
            host = _host_of(url)
            if not host or host in seen_hosts or _is_publisher(url):
                continue
            seen_hosts.add(host)
            scanned += 1

            try:
                final_url, html = await self._fetcher.fetch_html(url)
                soup = BeautifulSoup(html, "html.parser")
                org = _extract_org_name(soup, final_url)
                facts = _extract_facts(soup, final_url)
                emails = _extract_emails(soup, html)

                # If home page had no email, check /contact or /pitch subpage once
                if not emails:
                    sub_url = _find_contact_subpage(soup, final_url)
                    if sub_url:
                        try:
                            sub_final, sub_html = await self._fetcher.fetch_html(sub_url)
                            sub_soup = BeautifulSoup(sub_html, "html.parser")
                            emails = _extract_emails(sub_soup, sub_html)
                            if len(facts) < 3:
                                facts.extend(_extract_facts(sub_soup, sub_final, max_facts=2))
                        except Exception:
                            pass

                if not emails:
                    skipped.append({"url": final_url, "reason": "No published contact email found on site"})
                    continue

                best_email = emails[0]
                local_name = best_email.partition("@")[0].replace(".", " ").replace("_", " ").title()
                contact_name = (
                    f"{org} Investment Team"
                    if req.audience == "investors" and local_name.lower() in _PREFERRED_LOCAL_PARTS
                    else (f"{org} Team" if local_name.lower() in _PREFERRED_LOCAL_PARTS else local_name)
                )
                thesis_note = facts[0].quote[:240] if facts else f"Discovered via {final_url}"

                prospects.append(
                    ScrapedProspectDTO(
                        organization=org,
                        website=final_url,
                        full_name=contact_name,
                        role="Investment Team" if req.audience == "investors" else "Team",
                        email=best_email,
                        facts=facts[:4],
                        note=thesis_note,
                    )
                )
            except Exception as exc:
                skipped.append({"url": url, "reason": str(exc)[:180]})

        jelly = JellySignalDTO(
            character=req.character,
            expression="excited" if prospects else "curious",
            message=(
                f"Scraped {scanned} site(s) and found {len(prospects)} verified contact(s) ready for personalized outreach!"
                if prospects
                else f"Scanned {scanned} site(s) — add seed VC/company URLs or broaden the query to find published contacts."
            ),
        )
        return ScrapeDiscoverResponse(
            trace_id=req.trace_id,
            query=req.query,
            sites_scanned=scanned,
            prospects=prospects,
            skipped_sites=skipped,
            jelly=jelly,
        )
