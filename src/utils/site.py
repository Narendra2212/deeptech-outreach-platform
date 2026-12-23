"""Reading an organisation's own public website, politely and safely.

Addresses come from search results and imports, so they are untrusted: only
public internet hosts are opened, whatever a name or a redirect resolves to.
Pages that robots.txt closes to us are not read.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import aiohttp
from aiohttp.resolver import ThreadedResolver
from bs4 import BeautifulSoup

from src.config.settings import get_settings
from src.grants.discovery import RobotsCache

MAX_BYTES = 2_000_000
MAX_REDIRECTS = 4
#: Pages worth opening, most useful first.
_USEFUL = (
    "contact", "vendor", "supplier", "tender", "procurement", "purchase", "about", "team",
    "people", "thesis", "invest", "portfolio", "focus", "what-we-do",
)  # fmt: skip
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_PHONE_RE = re.compile(
    r"(?<![\d.])(?:\+91[\s-]?)?(?:\(?0?\d{2,5}\)?[\s-]?)\d{3,5}[\s-]?\d{3,5}(?![\d.])"
)


class SiteError(RuntimeError):
    """The website could not be read."""


@dataclass
class Page:
    url: str
    title: str
    text: str
    links: list[tuple[str, str]] = field(default_factory=list)


class _PublicOnly(ThreadedResolver):
    """Refuses names that point inside our own network."""

    async def resolve(self, host, port=0, family=socket.AF_INET):
        found = await super().resolve(host, port, family)
        if any(not ipaddress.ip_address(r["host"].partition("%")[0]).is_global for r in found):
            raise OSError(f"{host} is not a public address")
        return found


def _check_public(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.port not in (None, 80, 443):
        raise SiteError(f"{url} is not an ordinary web address")
    try:
        literal = ipaddress.ip_address(parsed.hostname or "")
    except ValueError:
        return
    if not literal.is_global:
        raise SiteError(f"{url} is not a public address")


_WEB_PAGES = ("text/html", "text/plain", "application/xhtml+xml")


async def fetch_public(url: str, *, timeout: float = 20) -> tuple[str, str]:
    """The final address and HTML of a public page."""
    url, _, body, charset = await fetch_file(url, _WEB_PAGES, timeout=timeout)
    try:
        return url, body[:MAX_BYTES].decode(charset, "replace")
    except LookupError as exc:
        raise SiteError(f"{url} uses an unknown text encoding") from exc


async def fetch_file(
    url: str, kinds: tuple[str, ...], *, timeout: float = 20, max_bytes: int = MAX_BYTES
) -> tuple[str, str, bytes, str]:
    """The final address, content type, bytes and charset of a public file."""
    options = {
        "timeout": aiohttp.ClientTimeout(total=timeout),
        "headers": {"User-Agent": get_settings().user_agent, "Accept": ",".join(kinds)},
        "connector": aiohttp.TCPConnector(resolver=_PublicOnly()),
    }
    async with aiohttp.ClientSession(**options) as session:
        for _ in range(MAX_REDIRECTS + 1):
            _check_public(url)
            try:
                async with session.get(url, allow_redirects=False) as response:
                    if response.status in (301, 302, 303, 307, 308):
                        url = urljoin(url, response.headers.get("Location", ""))
                        continue
                    if response.status != 200:
                        raise SiteError(f"{url} answered {response.status}")
                    kind = response.content_type
                    if kind not in kinds:
                        raise SiteError(f"{url} is {kind}, which is not read here")
                    body = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        body += chunk
                        if len(body) > max_bytes:
                            break
                    return url, kind, bytes(body), response.charset or "utf-8"
            except (aiohttp.ClientError, OSError, TimeoutError) as exc:
                raise SiteError(f"{url} could not be read: {exc}") from exc
    raise SiteError(f"{url} redirects too many times")


Fetch = Callable[[str], Awaitable[tuple[str, str]]]


def same_site(host: str | None, domain: str) -> bool:
    host = (host or "").lower().removeprefix("www.")
    return host == domain or host.endswith(f".{domain}")


async def read_site(domain: str, *, fetch: Fetch = fetch_public, max_pages: int = 6) -> list[Page]:
    """The home page and the few pages most likely to matter."""
    settings = get_settings()

    async def robots_text(url: str) -> str:
        return (await fetch(url))[1]

    robots = RobotsCache(user_agent=settings.user_agent, fetch_text=robots_text)
    pages: list[Page] = []

    async def read(url: str) -> Page | None:
        if not await robots.allows(url):
            return None
        if pages:
            asked = await robots.crawl_delay(url) or 0
            # A site asking for minutes between pages is read one page at a time.
            if asked > 30:
                return None
            await asyncio.sleep(max(settings.crawl_delay, asked))
        final, markup = await fetch(url)
        if not same_site(urlparse(final).hostname, domain):
            raise SiteError(f"{domain} now leads to {urlparse(final).hostname}")
        page = parse_page(final, markup)
        pages.append(page)
        return page

    home = await read(f"https://{domain}/")
    if home is None:
        raise SiteError(f"{domain} asks not to be read automatically")
    ranked: dict[str, int] = {}
    for url, words in home.links:
        parsed = urlparse(url)
        if not same_site(parsed.hostname, domain) or parsed.path.lower().endswith(
            (".pdf", ".jpg", ".png", ".zip", ".docx", ".xlsx")
        ):
            continue
        haystack = f"{parsed.path} {words}".lower()
        rank = next((i for i, word in enumerate(_USEFUL) if word in haystack), None)
        clean = parsed._replace(fragment="", query="").geturl()
        if rank is not None and clean.rstrip("/") != home.url.rstrip("/"):
            ranked[clean] = min(rank, ranked.get(clean, rank))
    for url in sorted(ranked, key=ranked.__getitem__)[: max_pages - 1]:
        try:
            await read(url)
        except SiteError:
            continue
    return pages


def parse_page(url: str, markup: str) -> Page:
    soup = BeautifulSoup(markup, "html.parser")
    title = soup.title.get_text(strip=True)[:300] if soup.title else ""
    links = [
        (urljoin(url, a["href"]), a.get_text(" ", strip=True))
        for a in soup.find_all("a", href=True)
    ]
    for node in soup(["script", "style", "noscript", "template"]):
        node.decompose()
    text = re.sub(r"[ \t]+", " ", soup.get_text("\n", strip=True))
    # An address behind a "write to us" link is published just as much.
    mails = [
        u.removeprefix("mailto:").partition("?")[0] for u, _ in links if u.startswith("mailto:")
    ]
    return Page(url=url, title=title, text="\n".join([text, *mails]), links=links)


def around(text: str, start: int, end: int, width: int = 90) -> str:
    return " ".join(text[max(0, start - width) : end + width].split())


def published_emails(pages: list[Page], domain: str) -> dict[str, tuple[Page, str]]:
    """Addresses at the organisation's own domain, each with its page and context."""
    found: dict[str, tuple[Page, str]] = {}
    for page in pages:
        for match in _EMAIL_RE.finditer(page.text):
            address = match.group(0).lower().strip(".")
            if same_site(address.partition("@")[2], domain) and address not in found:
                found[address] = (page, around(page.text, *match.span()))
    return found


def published_phones(pages: list[Page]) -> dict[str, tuple[Page, str]]:
    found: dict[str, tuple[Page, str]] = {}
    for page in pages:
        for match in _PHONE_RE.finditer(page.text):
            context = around(page.text, *match.span(), 40)
            digits = re.sub(r"\D", "", match.group(0))
            if 10 <= len(digits) <= 13 and re.search(r"phone|tel|call|mob|fax|\+91", context, re.I):
                found.setdefault(match.group(0).strip(), (page, context))
    return found
