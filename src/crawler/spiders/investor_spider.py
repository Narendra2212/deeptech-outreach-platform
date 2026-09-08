"""Spider for crawling investor and VC data."""
from typing import List, Optional, Dict, Any
from urllib.parse import urljoin

import scrapy
from scrapy.http import Response
from bs4 import BeautifulSoup

from src.utils.logging import get_logger
from src.utils.validators import normalize_url, generate_slug

logger = get_logger(__name__)


class InvestorSpider(scrapy.Spider):
    """Spider for discovering VC firms, angel investors, and corporate funds."""

    name = "investor"

    custom_settings = {
        "DEPTH_LIMIT": 3,
        "DOWNLOAD_DELAY": 2,
    }

    # Known investor directories
    start_urls = [
        "https://www.crunchbase.com/hub/venture-capital-firms",
        "https://angel.co/investors",
        "https://www.openvc.app/",
        "https://www.f6s.com/investors",
        "https://tracxn.com/discover/investor",
    ]

    def __init__(
        self,
        sectors: Optional[List[str]] = None,
        countries: Optional[List[str]] = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.sectors = sectors or []
        self.countries = countries or []
        self.discovered_urls: set = set()

    def start_requests(self):
        """Generate initial requests."""
        for url in self.start_urls:
            yield scrapy.Request(
                url=url,
                callback=self.parse_directory,
                meta={"source": "directory"},
            )

        # Search for sector-specific investors
        for sector in self.sectors[:5]:
            query = f"{sector} venture capital investors"
            yield scrapy.Request(
                url=f"https://www.google.com/search?q={query.replace(' ', '+')}",
                callback=self.parse_search_results,
                meta={"query": query, "sector": sector},
            )

    def parse_directory(self, response: Response) -> Any:
        """Parse investor directories."""
        if "crunchbase.com" in response.url:
            yield from self._parse_crunchbase(response)
        elif "angel.co" in response.url:
            yield from self._parse_angellist(response)
        elif "openvc.app" in response.url:
            yield from self._parse_openvc(response)
        else:
            yield from self._parse_generic(response)

    def _parse_crunchbase(self, response: Response) -> Any:
        """Parse Crunchbase investor listings."""
        for card in response.css('[data-testid="grid-row"]'):
            name = card.css("a::text").get("")
            link = card.css("a::attr(href)").get("")

            if link:
                url = urljoin("https://www.crunchbase.com", link)
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_investor_page,
                    meta={"name": name.strip(), "source": "crunchbase"},
                )

    def _parse_angellist(self, response: Response) -> Any:
        """Parse AngelList investor listings."""
        for card in response.css(".startup-card, .investor-card"):
            name = card.css("h3::text, .title::text").get("")
            link = card.css("a::attr(href)").get("")

            if link:
                url = urljoin("https://angel.co", link)
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_investor_page,
                    meta={"name": name.strip(), "source": "angellist"},
                )

    def _parse_openvc(self, response: Response) -> Any:
        """Parse OpenVC listings."""
        for row in response.css("tr, .investor-row"):
            name = row.css("td:first-child::text, .name::text").get("")
            link = row.css("a::attr(href)").get("")

            if link:
                url = urljoin("https://www.openvc.app", link)
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_investor_page,
                    meta={"name": name.strip(), "source": "openvc"},
                )

    def _parse_generic(self, response: Response) -> Any:
        """Parse generic investor directories."""
        for link in response.css('a[href*="/investor"], a[href*="/firm"], a[href*="/fund"]'):
            href = link.css("::attr(href)").get("")
            if href:
                url = urljoin(response.url, href)
                if url not in self.discovered_urls:
                    self.discovered_urls.add(url)
                    yield scrapy.Request(
                        url=url,
                        callback=self.parse_investor_page,
                        meta={"source": "directory"},
                    )

    def parse_search_results(self, response: Response) -> Any:
        """Parse Google search results for investors."""
        soup = BeautifulSoup(response.text, "html.parser")

        for result in soup.select("div.g"):
            link_elem = result.select_one("a")
            if link_elem:
                url = link_elem.get("href", "")
                if url.startswith("http") and url not in self.discovered_urls:
                    self.discovered_urls.add(url)
                    yield scrapy.Request(
                        url=url,
                        callback=self.parse_investor_page,
                        meta={
                            "source": "search",
                            "query": response.meta.get("query", ""),
                            "sector": response.meta.get("sector", ""),
                        },
                    )

    def parse_investor_page(self, response: Response) -> Dict[str, Any]:
        """Parse individual investor page."""
        soup = BeautifulSoup(response.text, "html.parser")

        name = response.meta.get("name", "") or self._extract_name(soup)

        item = {
            "name": name,
            "slug": generate_slug(name),
            "investor_type": self._determine_type(soup, response.url),
            "sectors": self._extract_sectors(soup),
            "investment_thesis": self._extract_thesis(soup),
            "country": self._extract_country(soup),
            "city": self._extract_city(soup),
            "website": response.url,
            "ticket_size_min": self._extract_ticket_min(soup),
            "ticket_size_max": self._extract_ticket_max(soup),
            "investment_stages": self._extract_stages(soup),
            "aum": self._extract_aum(soup),
            "email": self._extract_email(soup),
            "linkedin_url": self._extract_linkedin(soup),
            "twitter_url": self._extract_twitter(soup),
            "portfolio": self._extract_portfolio(soup),
            "notes": f"Source: {response.meta.get('source', 'unknown')}",
            "raw_data": {
                "scraped_url": response.url,
                "source": response.meta.get("source", ""),
                "query": response.meta.get("query", ""),
            },
        }

        yield item

    def _extract_name(self, soup: BeautifulSoup) -> str:
        """Extract investor name."""
        if soup.title:
            return soup.title.get_text(strip=True)[:500]
        h1 = soup.find("h1")
        if h1:
            return h1.get_text(strip=True)[:500]
        return "Unknown Investor"

    def _determine_type(self, soup: BeautifulSoup, url: str) -> str:
        """Determine investor type."""
        text = f"{url} {soup.get_text()}".lower()

        if "angel" in text:
            return "angel"
        elif "corporate" in text or "cvc" in text:
            return "corporate"
        elif "family" in text:
            return "family_office"
        elif "government" in text:
            return "government"
        else:
            return "vc"

    def _extract_sectors(self, soup: BeautifulSoup) -> List[str]:
        """Extract investment sectors."""
        text = soup.get_text().lower()
        sectors = []

        keywords = {
            "drone": ["drone", "uav"],
            "robotics": ["robot", "robotics", "automation"],
            "ai": ["ai", "artificial intelligence", "machine learning"],
            "aerospace": ["aerospace", "space"],
            "defence": ["defense", "defence"],
            "manufacturing": ["manufacturing", "industrial"],
            "hardware": ["hardware", "semiconductor", "chip"],
        }

        for sector, kws in keywords.items():
            if any(kw in text for kw in kws):
                sectors.append(sector)

        return sectors if sectors else ["technology"]

    def _extract_thesis(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract investment thesis."""
        text = soup.get_text()
        import re

        patterns = [
            r"(?:thesis|focus|strategy|mandate)[:\s]*(.{0,500}?)(?:\n|\.\s)",
        ]

        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE | re.DOTALL)
            if matches:
                return matches[0].strip()
        return None

    def _extract_country(self, soup: BeautifulSoup) -> str:
        """Extract country."""
        text = soup.get_text().lower()

        countries = {
            "usa": ["usa", "united states", "america", "california", "new york"],
            "uk": ["uk", "united kingdom", "london"],
            "india": ["india", "bangalore", "mumbai"],
            "israel": ["israel", "tel aviv"],
            "germany": ["germany", "berlin"],
            "singapore": ["singapore"],
        }

        for country, keywords in countries.items():
            if any(kw in text for kw in keywords):
                return country

        return "unknown"

    def _extract_city(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract city."""
        text = soup.get_text()
        import re

        # Look for common city patterns
        patterns = [
            r"(?:headquartered in|based in|located in)[:\s]*([A-Za-z\s]+),?",
        ]

        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                return matches[0].strip()
        return None

    def _extract_ticket_min(self, soup: BeautifulSoup) -> Optional[float]:
        """Extract minimum ticket size."""
        text = soup.get_text()
        import re

        patterns = [
            r"(?:check size|ticket size|investment range)[:\s]*[\$€£]?([\d,]+(?:\.\d+)?)\s*(K|M|B)?",
        ]

        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                amount = float(matches[0][0].replace(",", ""))
                multiplier = matches[0][1].upper() if matches[0][1] else ""
                if multiplier == "K":
                    amount *= 1000
                elif multiplier == "M":
                    amount *= 1000000
                elif multiplier == "B":
                    amount *= 1000000000
                return amount
        return None

    def _extract_ticket_max(self, soup: BeautifulSoup) -> Optional[float]:
        """Extract maximum ticket size."""
        text = soup.get_text()
        import re

        patterns = [
            r"(?:up to|maximum|as much as)[:\s]*[\$€£]?([\d,]+(?:\.\d+)?)\s*(K|M|B)?",
        ]

        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                amount = float(matches[0][0].replace(",", ""))
                multiplier = matches[0][1].upper() if matches[0][1] else ""
                if multiplier == "K":
                    amount *= 1000
                elif multiplier == "M":
                    amount *= 1000000
                elif multiplier == "B":
                    amount *= 1000000000
                return amount
        return None

    def _extract_stages(self, soup: BeautifulSoup) -> List[str]:
        """Extract investment stages."""
        text = soup.get_text().lower()
        stages = []

        stage_keywords = {
            "pre_seed": ["pre-seed", "preseed", "idea stage"],
            "seed": ["seed", "early stage"],
            "series_a": ["series a", "early growth"],
            "series_b": ["series b", "growth"],
            "series_c": ["series c", "late stage"],
            "growth": ["growth", "expansion"],
        }

        for stage, keywords in stage_keywords.items():
            if any(kw in text for kw in keywords):
                stages.append(stage)

        return stages

    def _extract_aum(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract AUM."""
        text = soup.get_text()
        import re

        patterns = [
            r"(?:aum|assets under management|fund size)[:\s]*[\$€£]?([\d,]+(?:\.\d+)?)\s*(K|M|B)?",
        ]

        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                return f"{matches[0][0]} {matches[0][1]}".strip()
        return None

    def _extract_email(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract email."""
        import re
        text = soup.get_text()
        matches = re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text)
        return matches[0] if matches else None

    def _extract_linkedin(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract LinkedIn URL."""
        for link in soup.find_all("a", href=True):
            if "linkedin.com" in link["href"]:
                return link["href"]
        return None

    def _extract_twitter(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract Twitter URL."""
        for link in soup.find_all("a", href=True):
            if any(x in link["href"] for x in ["twitter.com", "x.com"]):
                return link["href"]
        return None

    def _extract_portfolio(self, soup: BeautifulSoup) -> List[str]:
        """Extract portfolio companies."""
        portfolio = []
        for link in soup.select('a[href*="portfolio"], a[href*="companies"]'):
            text = link.get_text(strip=True)
            if text and len(text) < 100:
                portfolio.append(text)
        return portfolio[:20]  # Limit to 20
