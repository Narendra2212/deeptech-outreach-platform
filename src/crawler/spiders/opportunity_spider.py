"""Spider for crawling accelerators, incubators, grants, and competitions."""
import re
from typing import List, Optional, Dict, Any
from urllib.parse import urljoin, urlparse

import scrapy
from scrapy.http import Response
from bs4 import BeautifulSoup

from src.config.constants import SEARCH_QUERIES, OpportunityType
from src.utils.logging import get_logger
from src.utils.validators import normalize_url, generate_slug
from src.search_engines.manager import SearchEngineManager

logger = get_logger(__name__)


class OpportunitySpider(scrapy.Spider):
    """Spider for discovering funding opportunities."""

    name = "opportunity"
    allowed_domains = []

    # Target platforms and directories
    start_urls = [
        # Accelerators
        "https://www.f6s.com/accelerators",
        "https://www.crunchbase.com/hub/accelerators",
        "https://www.gust.com/accelerators",
        "https://angel.co/accelerators",

        # Grants
        "https://www.grants.gov/web/grants/search-grants.html",
        "https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities",

        # Startup programs
        "https://startupindia.gov.in/content/sih/en/search.html",
    ]

    custom_settings = {
        "DEPTH_LIMIT": 3,
        "DOWNLOAD_DELAY": 2,
    }

    def __init__(
        self,
        sectors: Optional[List[str]] = None,
        countries: Optional[List[str]] = None,
        opportunity_types: Optional[List[str]] = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.sectors = sectors or []
        self.countries = countries or []
        self.opportunity_types = opportunity_types or []
        self.search_manager = SearchEngineManager()
        self.discovered_urls: set = set()

    def start_requests(self):
        """Generate initial requests."""
        # Start with search engine results
        queries = self._build_search_queries()
        for query in queries[:10]:  # Limit initial queries
            yield scrapy.Request(
                url=f"https://www.google.com/search?q={query.replace(' ', '+')}",
                callback=self.parse_search_results,
                meta={"query": query},
                dont_filter=True,
            )

        # Also crawl known directories
        for url in self.start_urls:
            yield scrapy.Request(
                url=url,
                callback=self.parse_directory,
                meta={"source": "directory"},
            )

    def _build_search_queries(self) -> List[str]:
        """Build search queries based on configuration."""
        queries = []

        for opp_type, type_queries in SEARCH_QUERIES.items():
            if self.opportunity_types and opp_type not in self.opportunity_types:
                continue
            for query in type_queries:
                if self.countries:
                    for country in self.countries:
                        queries.append(f"{query} {country}")
                else:
                    queries.append(query)

        return queries

    def parse_search_results(self, response: Response) -> Any:
        """Parse Google search results."""
        soup = BeautifulSoup(response.text, "html.parser")

        for result in soup.select("div.g"):
            title_elem = result.select_one("h3")
            link_elem = result.select_one("a")
            snippet_elem = result.select_one(".VwiC3b")

            if title_elem and link_elem:
                url = link_elem.get("href", "")
                if url.startswith("http") and url not in self.discovered_urls:
                    self.discovered_urls.add(url)
                    yield scrapy.Request(
                        url=url,
                        callback=self.parse_opportunity_page,
                        meta={
                            "title": title_elem.get_text(strip=True),
                            "snippet": snippet_elem.get_text(strip=True) if snippet_elem else "",
                            "source": "search",
                            "query": response.meta.get("query", ""),
                        },
                    )

    def parse_directory(self, response: Response) -> Any:
        """Parse accelerator/grant directories."""
        # F6S parsing
        if "f6s.com" in response.url:
            yield from self._parse_f6s(response)
        # Crunchbase parsing
        elif "crunchbase.com" in response.url:
            yield from self._parse_crunchbase(response)
        # Generic directory parsing
        else:
            yield from self._parse_generic_directory(response)

    def _parse_f6s(self, response: Response) -> Any:
        """Parse F6S accelerator listings."""
        for card in response.css(".company-card, .accelerator-card"):
            name = card.css("h2::text, .title::text").get("")
            link = card.css("a::attr(href)").get("")

            if link:
                url = urljoin(response.url, link)
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_opportunity_page,
                    meta={
                        "name": name.strip(),
                        "source": "f6s",
                    },
                )

    def _parse_crunchbase(self, response: Response) -> Any:
        """Parse Crunchbase listings."""
        for item in response.css('[data-testid="grid-row"]'):
            name = item.css("a::text").get("")
            link = item.css("a::attr(href)").get("")

            if link:
                url = urljoin("https://www.crunchbase.com", link)
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_opportunity_page,
                    meta={
                        "name": name.strip(),
                        "source": "crunchbase",
                    },
                )

    def _parse_generic_directory(self, response: Response) -> Any:
        """Parse generic directory pages."""
        # Look for links that might be opportunity pages
        for link in response.css('a[href*="accelerator"], a[href*="incubator"], '
                                  'a[href*="grant"], a[href*="program"]'):
            href = link.css("::attr(href)").get("")
            if href and not href.startswith(("#", "javascript:")):
                url = urljoin(response.url, href)
                if url not in self.discovered_urls:
                    self.discovered_urls.add(url)
                    yield scrapy.Request(
                        url=url,
                        callback=self.parse_opportunity_page,
                        meta={"source": "directory"},
                    )

    def parse_opportunity_page(self, response: Response) -> Dict[str, Any]:
        """Parse individual opportunity page."""
        soup = BeautifulSoup(response.text, "html.parser")

        # Extract basic information
        title = self._extract_title(soup, response)
        description = self._extract_description(soup)

        # Extract contact information
        email = self._extract_email(soup)
        phone = self._extract_phone(soup)

        # Extract application details
        funding = self._extract_funding(soup)
        deadline = self._extract_deadline(soup)
        duration = self._extract_duration(soup)

        # Determine opportunity type
        opp_type = self._determine_type(response.url, title, description)

        # Extract sectors
        sectors = self._extract_sectors(soup, description)

        # Extract location
        country, city = self._extract_location(soup)

        item = {
            "name": title,
            "slug": generate_slug(title),
            "opportunity_type": opp_type,
            "sectors": sectors,
            "country": country,
            "city": city,
            "website": response.url,
            "application_url": self._extract_application_url(soup, response.url),
            "description": description,
            "eligibility": self._extract_eligibility(soup),
            "requirements": self._extract_requirements(soup),
            "funding_amount": funding,
            "program_duration": duration,
            "application_closes": deadline,
            "is_rolling": "rolling" in (description or "").lower(),
            "email": email,
            "phone": phone,
            "linkedin_url": self._extract_linkedin(soup),
            "twitter_url": self._extract_twitter(soup),
            "contact_form_url": self._extract_contact_form(soup, response.url),
            "notes": f"Source: {response.meta.get('source', 'unknown')}",
            "raw_data": {
                "scraped_url": response.url,
                "source": response.meta.get("source", ""),
                "query": response.meta.get("query", ""),
            },
        }

        yield item

    def _extract_title(self, soup: BeautifulSoup, response: Response) -> str:
        """Extract page title."""
        title = soup.title.get_text(strip=True) if soup.title else ""
        if not title:
            title = response.meta.get("name", "")
        if not title:
            title = response.meta.get("title", "")
        return title[:500]

    def _extract_description(self, soup: BeautifulSoup) -> str:
        """Extract page description."""
        # Meta description
        meta = soup.find("meta", attrs={"name": "description"})
        if meta:
            return meta.get("content", "")

        # First paragraph
        first_p = soup.find("p")
        if first_p:
            return first_p.get_text(strip=True)[:2000]

        return ""

    def _extract_email(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract email from page."""
        email_pattern = r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"
        text = soup.get_text()
        matches = re.findall(email_pattern, text)
        return matches[0] if matches else None

    def _extract_phone(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract phone number from page."""
        phone_pattern = r"[\+]?[(]?[0-9]{3}[)]?[-\s.]?[0-9]{3}[-\s.]?[0-9]{4,6}"
        text = soup.get_text()
        matches = re.findall(phone_pattern, text)
        return matches[0] if matches else None

    def _extract_funding(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract funding amount."""
        text = soup.get_text()
        patterns = [
            r"[\$€£]([\d,]+(?:\.\d+)?)\s*(K|M|B)?",
            r"([\d,]+(?:\.\d+)?)\s*(K|M|B)?\s*(?:USD|EUR|GBP|dollars|euros)",
        ]
        for pattern in patterns:
            matches = re.findall(pattern, text)
            if matches:
                return f"{matches[0][0]} {matches[0][1]}".strip()
        return None

    def _extract_deadline(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract application deadline."""
        text = soup.get_text()
        # Common deadline patterns
        patterns = [
            r"deadline[:\s]*([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
            r"apply by[:\s]*([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
            r"closes[:\s]*([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
        ]
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                return matches[0]
        return None

    def _extract_duration(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract program duration."""
        text = soup.get_text()
        patterns = [
            r"(\d+)\s*(week|month|year)s?\s*(?:program|duration|long)",
            r"program lasts?\s*(\d+)\s*(week|month|year)s?",
        ]
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                return f"{matches[0][0]} {matches[0][1]}s"
        return None

    def _determine_type(self, url: str, title: str, description: str) -> str:
        """Determine opportunity type from content."""
        text = f"{url} {title} {description}".lower()

        if any(word in text for word in ["accelerator", "acceleration"]):
            return OpportunityType.ACCELERATOR
        elif any(word in text for word in ["incubator", "incubation"]):
            return OpportunityType.INCUBATOR
        elif any(word in text for word in ["grant", "funding", "award"]):
            return OpportunityType.GRANT
        elif any(word in text for word in ["competition", "challenge", "hackathon"]):
            return OpportunityType.COMPETITION
        elif any(word in text for word in ["program", "initiative"]):
            return OpportunityType.STARTUP_PROGRAM
        else:
            return OpportunityType.STARTUP_PROGRAM

    def _extract_sectors(self, soup: BeautifulSoup, description: str) -> List[str]:
        """Extract relevant sectors."""
        text = f"{soup.get_text()} {description}".lower()
        sectors = []

        sector_keywords = {
            "ai": ["artificial intelligence", "machine learning", "ml", "deep learning"],
            "drone": ["drone", "uav", "unmanned aerial", "drones"],
            "robotics": ["robot", "robotics", "automation", "autonomous"],
            "aerospace": ["aerospace", "space", "satellite", "aviation"],
            "defence": ["defense", "defence", "military", "security"],
            "manufacturing": ["manufacturing", "factory", "industrial"],
            "iot": ["iot", "internet of things", "sensor", "connected"],
        }

        for sector, keywords in sector_keywords.items():
            if any(kw in text for kw in keywords):
                sectors.append(sector)

        return sectors if sectors else ["deeptech"]

    def _extract_location(self, soup: BeautifulSoup) -> tuple:
        """Extract location information."""
        text = soup.get_text().lower()

        # Country detection
        country_mapping = {
            "india": ["india", "bangalore", "mumbai", "delhi", "hyderabad"],
            "usa": ["usa", "united states", "america", "california", "new york"],
            "uk": ["uk", "united kingdom", "london", "england"],
            "germany": ["germany", "berlin", "munich"],
            "israel": ["israel", "tel aviv", "jerusalem"],
            "singapore": ["singapore"],
        }

        country = "unknown"
        for c, keywords in country_mapping.items():
            if any(kw in text for kw in keywords):
                country = c
                break

        # City extraction (simplified)
        city = None
        return country, city

    def _extract_application_url(self, soup: BeautifulSoup, base_url: str) -> Optional[str]:
        """Extract application URL."""
        for link in soup.find_all("a", href=True):
            href = link["href"].lower()
            text = link.get_text().lower()
            if any(word in href or word in text for word in [
                "apply", "application", "register", "signup", "join"
            ]):
                return urljoin(base_url, link["href"])
        return None

    def _extract_eligibility(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract eligibility criteria."""
        text = soup.get_text()
        patterns = [
            r"eligibility[:\s]*(.{0,500}?)(?:\n|\.\s|requirements)",
            r"who can apply[:\s]*(.{0,500}?)(?:\n|\.\s)",
        ]
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE | re.DOTALL)
            if matches:
                return matches[0].strip()
        return None

    def _extract_requirements(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract application requirements."""
        text = soup.get_text()
        patterns = [
            r"requirements[:\s]*(.{0,500}?)(?:\n|\.\s|deadline)",
            r"what you need[:\s]*(.{0,500}?)(?:\n|\.\s)",
        ]
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE | re.DOTALL)
            if matches:
                return matches[0].strip()
        return None

    def _extract_linkedin(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract LinkedIn URL."""
        for link in soup.find_all("a", href=True):
            if "linkedin.com" in link["href"]:
                return link["href"]
        return None

    def _extract_twitter(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract Twitter/X URL."""
        for link in soup.find_all("a", href=True):
            if any(x in link["href"] for x in ["twitter.com", "x.com"]):
                return link["href"]
        return None

    def _extract_contact_form(self, soup: BeautifulSoup, base_url: str) -> Optional[str]:
        """Extract contact form URL."""
        for link in soup.find_all("a", href=True):
            href = link["href"].lower()
            text = link.get_text().lower()
            if any(word in href or word in text for word in ["contact", "get in touch"]):
                return urljoin(base_url, link["href"])
        return None
