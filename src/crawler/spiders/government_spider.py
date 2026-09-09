"""Spider for crawling government portals and grants."""

from typing import Any
from urllib.parse import urljoin

import scrapy
from bs4 import BeautifulSoup
from scrapy.http import Response

from src.config.constants import GOVERNMENT_PORTALS, OpportunityType
from src.utils.logging import get_logger
from src.utils.validators import generate_slug

logger = get_logger(__name__)


class GovernmentSpider(scrapy.Spider):
    """Spider for discovering government grants and programs."""

    name = "government"

    custom_settings = {
        "DEPTH_LIMIT": 4,
        "DOWNLOAD_DELAY": 3,
        "CONCURRENT_REQUESTS": 4,
    }

    def __init__(
        self,
        countries: list[str] | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.countries = countries or []
        self.start_urls = self._build_start_urls()
        self.discovered_urls: set = set()

    def _build_start_urls(self) -> list[str]:
        """Build start URLs from government portals."""
        urls = []

        for country, portals in GOVERNMENT_PORTALS.items():
            if self.countries and country not in self.countries:
                continue
            for portal in portals:
                urls.append(f"https://{portal}")

        return urls

    def start_requests(self):
        """Generate initial requests."""
        for url in self.start_urls:
            yield scrapy.Request(
                url=url,
                callback=self.parse_portal,
                meta={"source": "government_portal", "country": self._detect_country(url)},
            )

    def _detect_country(self, url: str) -> str:
        """Detect country from URL."""
        for country, portals in GOVERNMENT_PORTALS.items():
            if any(portal in url for portal in portals):
                return country
        return "unknown"

    def parse_portal(self, response: Response) -> Any:
        """Parse government portal pages."""
        country = response.meta.get("country", "unknown")

        # Look for grant/funding links
        for link in response.css("a"):
            href = link.css("::attr(href)").get("")
            text = link.css("::text").get("").lower()

            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue

            # Check if link is related to grants/funding
            funding_keywords = [
                "grant",
                "funding",
                "scheme",
                "program",
                "call",
                "tender",
                "proposal",
                "application",
                "financial",
                "support",
                "subsidy",
                "innovation",
                "startup",
                "R&D",
                "research",
                "development",
            ]

            if any(kw in text or kw in href.lower() for kw in funding_keywords):
                url = urljoin(response.url, href)
                if url not in self.discovered_urls:
                    self.discovered_urls.add(url)
                    yield scrapy.Request(
                        url=url,
                        callback=self.parse_grant_page,
                        meta={
                            "source": "government_portal",
                            "country": country,
                            "parent_url": response.url,
                        },
                    )

    def parse_grant_page(self, response: Response) -> dict[str, Any]:
        """Parse individual grant page."""
        soup = BeautifulSoup(response.text, "html.parser")

        title = self._extract_title(soup)
        description = self._extract_description(soup)

        # Extract funding details
        funding = self._extract_funding_amount(soup)
        deadline = self._extract_deadline(soup)
        eligibility = self._extract_eligibility(soup)

        # Extract TRL level
        trl_level = self._extract_trl(soup)

        # Extract application link
        application_url = self._extract_application_url(soup, response.url)

        # Extract PDF links
        pdf_links = self._extract_pdf_links(soup, response.url)

        item = {
            "name": title,
            "slug": generate_slug(title),
            "opportunity_type": OpportunityType.GOVERNMENT_PROGRAM,
            "sectors": self._extract_sectors(soup),
            "country": response.meta.get("country", "unknown"),
            "website": response.url,
            "application_url": application_url,
            "description": description,
            "eligibility": eligibility,
            "requirements": self._extract_requirements(soup),
            "funding_amount": funding,
            "application_closes": deadline,
            "trl_level": trl_level,
            "is_rolling": "rolling" in (description or "").lower()
            or "continuous" in (description or "").lower(),
            "email": self._extract_email(soup),
            "phone": self._extract_phone(soup),
            "notes": f"Government portal: {response.meta.get('parent_url', '')}",
            "raw_data": {
                "source": "government",
                "country": response.meta.get("country", ""),
                "pdf_links": pdf_links,
                "scraped_url": response.url,
            },
        }

        yield item

    def _extract_title(self, soup: BeautifulSoup) -> str:
        """Extract page title."""
        if soup.title:
            return soup.title.get_text(strip=True)[:500]
        h1 = soup.find("h1")
        if h1:
            return h1.get_text(strip=True)[:500]
        return "Unknown Government Program"

    def _extract_description(self, soup: BeautifulSoup) -> str:
        """Extract page description."""
        meta = soup.find("meta", attrs={"name": "description"})
        if meta:
            return meta.get("content", "")

        # Look for content sections
        for selector in ["#content", ".content", "main", "article"]:
            elem = soup.select_one(selector)
            if elem:
                return elem.get_text(strip=True)[:2000]

        return ""

    def _extract_funding_amount(self, soup: BeautifulSoup) -> str | None:
        """Extract funding amount from government pages."""
        text = soup.get_text()
        import re

        patterns = [
            r"(?:funding|budget|grant|amount)[:\s]*[\$€£]?([\d,]+(?:\.\d+)?)\s*(?:K|M|B|Crore|Lakh)?",
            r"(?:up to|maximum|ceiling)[:\s]*[\$€£]?([\d,]+(?:\.\d+)?)",
        ]

        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                return matches[0]
        return None

    def _extract_deadline(self, soup: BeautifulSoup) -> str | None:
        """Extract application deadline."""
        text = soup.get_text()
        import re

        patterns = [
            r"(?:last date|deadline|closing date|apply by)[:\s]*([\d]{1,2}[/-][\d]{1,2}[/-][\d]{2,4})",
            r"(?:last date|deadline)[:\s]*([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
        ]

        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                return matches[0]
        return None

    def _extract_eligibility(self, soup: BeautifulSoup) -> str | None:
        """Extract eligibility criteria."""
        text = soup.get_text()
        import re

        patterns = [
            r"(?:eligibility|who can apply|eligible)[:\s]*(.{0,800}?)(?:\n|how to apply|application)",
        ]

        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE | re.DOTALL)
            if matches:
                return matches[0].strip()
        return None

    def _extract_trl(self, soup: BeautifulSoup) -> str | None:
        """Extract TRL level if mentioned."""
        text = soup.get_text().lower()
        import re

        matches = re.findall(r"trl\s*([1-9])", text)
        if matches:
            return matches[0]
        return None

    def _extract_sectors(self, soup: BeautifulSoup) -> list[str]:
        """Extract relevant sectors."""
        text = soup.get_text().lower()
        sectors = []

        keywords = {
            "drone": ["drone", "uav"],
            "robotics": ["robot", "robotics"],
            "ai": ["artificial intelligence", "machine learning", "ai"],
            "aerospace": ["aerospace", "space"],
            "defence": ["defense", "defence", "military"],
            "manufacturing": ["manufacturing", "industry"],
        }

        for sector, kws in keywords.items():
            if any(kw in text for kw in kws):
                sectors.append(sector)

        return sectors if sectors else ["technology"]

    def _extract_requirements(self, soup: BeautifulSoup) -> str | None:
        """Extract application requirements."""
        text = soup.get_text()
        import re

        patterns = [
            r"(?:requirements|documents needed|what to submit)[:\s]*(.{0,800}?)(?:\n|contact|apply)",
        ]

        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE | re.DOTALL)
            if matches:
                return matches[0].strip()
        return None

    def _extract_application_url(self, soup: BeautifulSoup, base_url: str) -> str | None:
        """Extract application URL."""
        for link in soup.find_all("a", href=True):
            href = link["href"].lower()
            text = link.get_text().lower()
            if any(word in href or word in text for word in ["apply", "application", "register"]):
                return urljoin(base_url, link["href"])
        return None

    def _extract_pdf_links(self, soup: BeautifulSoup, base_url: str) -> list[str]:
        """Extract PDF document links."""
        pdfs = []
        for link in soup.find_all("a", href=True):
            if link["href"].lower().endswith(".pdf"):
                pdfs.append(urljoin(base_url, link["href"]))
        return pdfs

    def _extract_email(self, soup: BeautifulSoup) -> str | None:
        """Extract email from page."""
        import re

        text = soup.get_text()
        matches = re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text)
        return matches[0] if matches else None

    def _extract_phone(self, soup: BeautifulSoup) -> str | None:
        """Extract phone number."""
        import re

        text = soup.get_text()
        matches = re.findall(r"[\+]?[(]?[0-9]{3}[)]?[-\s.]?[0-9]{3}[-\s.]?[0-9]{4,6}", text)
        return matches[0] if matches else None
