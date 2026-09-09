"""Spider for crawling startup data."""

from typing import Any
from urllib.parse import urljoin

import scrapy
from bs4 import BeautifulSoup
from scrapy.http import Response

from src.utils.logging import get_logger
from src.utils.validators import generate_slug

logger = get_logger(__name__)


class StartupSpider(scrapy.Spider):
    """Spider for discovering DeepTech startups."""

    name = "startup"

    custom_settings = {
        "DEPTH_LIMIT": 2,
        "DOWNLOAD_DELAY": 1,
    }

    start_urls = [
        "https://www.crunchbase.com/discover/startup",
        "https://angel.co/companies",
        "https://tracxn.com/discover/company",
    ]

    def __init__(
        self,
        sectors: list[str] | None = None,
        countries: list[str] | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.sectors = sectors or []
        self.countries = countries or []

    def start_requests(self):
        """Generate initial requests."""
        for url in self.start_urls:
            yield scrapy.Request(
                url=url,
                callback=self.parse_directory,
                meta={"source": "directory"},
            )

        # Search for sector-specific startups
        for sector in self.sectors[:3]:
            query = f"{sector} startup funding"
            yield scrapy.Request(
                url=f"https://www.google.com/search?q={query.replace(' ', '+')}",
                callback=self.parse_search_results,
                meta={"query": query, "sector": sector},
            )

    def parse_directory(self, response: Response) -> Any:
        """Parse startup directories."""
        if "crunchbase.com" in response.url:
            yield from self._parse_crunchbase(response)
        elif "angel.co" in response.url:
            yield from self._parse_angellist(response)
        else:
            yield from self._parse_generic(response)

    def _parse_crunchbase(self, response: Response) -> Any:
        """Parse Crunchbase startup listings."""
        for card in response.css('[data-testid="grid-row"]'):
            name = card.css("a::text").get("")
            link = card.css("a::attr(href)").get("")

            if link:
                url = urljoin("https://www.crunchbase.com", link)
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_startup_page,
                    meta={"name": name.strip(), "source": "crunchbase"},
                )

    def _parse_angellist(self, response: Response) -> Any:
        """Parse AngelList startup listings."""
        for card in response.css(".startup-card"):
            name = card.css("h3::text, .title::text").get("")
            link = card.css("a::attr(href)").get("")

            if link:
                url = urljoin("https://angel.co", link)
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_startup_page,
                    meta={"name": name.strip(), "source": "angellist"},
                )

    def _parse_generic(self, response: Response) -> Any:
        """Parse generic startup listings."""
        for link in response.css('a[href*="/company"], a[href*="/startup"]'):
            href = link.css("::attr(href)").get("")
            if href:
                url = urljoin(response.url, href)
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_startup_page,
                    meta={"source": "directory"},
                )

    def parse_search_results(self, response: Response) -> Any:
        """Parse Google search results."""
        soup = BeautifulSoup(response.text, "html.parser")

        for result in soup.select("div.g"):
            link_elem = result.select_one("a")
            if link_elem:
                url = link_elem.get("href", "")
                if url.startswith("http"):
                    yield scrapy.Request(
                        url=url,
                        callback=self.parse_startup_page,
                        meta={
                            "source": "search",
                            "query": response.meta.get("query", ""),
                            "sector": response.meta.get("sector", ""),
                        },
                    )

    def parse_startup_page(self, response: Response) -> dict[str, Any]:
        """Parse individual startup page."""
        soup = BeautifulSoup(response.text, "html.parser")

        name = response.meta.get("name", "") or self._extract_name(soup)

        item = {
            "name": name,
            "slug": generate_slug(name),
            "sectors": self._extract_sectors(soup, response),
            "technology": self._extract_technology(soup),
            "country": self._extract_country(soup),
            "city": self._extract_city(soup),
            "website": response.url,
            "linkedin_url": self._extract_linkedin(soup),
            "funding_total": self._extract_funding(soup),
            "funding_stage": self._extract_stage(soup),
            "founded_year": self._extract_founded(soup),
            "employees": self._extract_employees(soup),
            "founders": self._extract_founders(soup),
            "investors": self._extract_investors(soup),
            "description": self._extract_description(soup),
            "raw_data": {
                "scraped_url": response.url,
                "source": response.meta.get("source", ""),
            },
        }

        yield item

    def _extract_name(self, soup: BeautifulSoup) -> str:
        if soup.title:
            return soup.title.get_text(strip=True)[:500]
        h1 = soup.find("h1")
        if h1:
            return h1.get_text(strip=True)[:500]
        return "Unknown Startup"

    def _extract_sectors(self, soup: BeautifulSoup, response: Response) -> list[str]:
        text = soup.get_text().lower()
        sector = response.meta.get("sector", "")
        sectors = [sector] if sector else []

        keywords = {
            "drone": ["drone", "uav"],
            "robotics": ["robot", "robotics"],
            "ai": ["ai", "artificial intelligence", "machine learning"],
            "aerospace": ["aerospace", "space"],
            "defence": ["defense", "defence"],
            "manufacturing": ["manufacturing", "industrial"],
        }

        for s, kws in keywords.items():
            if any(kw in text for kw in kws) and s not in sectors:
                sectors.append(s)

        return sectors if sectors else ["technology"]

    def _extract_technology(self, soup: BeautifulSoup) -> str | None:
        text = soup.get_text()
        import re

        patterns = [
            r"(?:technology|tech stack|built with)[:\s]*(.{0,500}?)(?:\n|\.\s)",
        ]
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE | re.DOTALL)
            if matches:
                return matches[0].strip()
        return None

    def _extract_country(self, soup: BeautifulSoup) -> str:
        text = soup.get_text().lower()
        countries = {
            "india": ["india", "bangalore", "mumbai", "delhi", "hyderabad"],
            "usa": ["usa", "united states", "america", "california", "new york"],
            "uk": ["uk", "united kingdom", "london"],
            "israel": ["israel", "tel aviv"],
        }
        for c, kws in countries.items():
            if any(kw in text for kw in kws):
                return c
        return "unknown"

    def _extract_city(self, soup: BeautifulSoup) -> str | None:
        return None

    def _extract_funding(self, soup: BeautifulSoup) -> float | None:
        text = soup.get_text()
        import re

        patterns = [
            r"(?:funding|raised)[:\s]*[\$€£]?([\d,]+(?:\.\d+)?)\s*(K|M|B)?",
        ]
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                amount = float(matches[0][0].replace(",", ""))
                mult = matches[0][1].upper() if matches[0][1] else ""
                if mult == "K":
                    amount *= 1000
                elif mult == "M":
                    amount *= 1000000
                elif mult == "B":
                    amount *= 1000000000
                return amount
        return None

    def _extract_stage(self, soup: BeautifulSoup) -> str | None:
        text = soup.get_text().lower()
        stages = {
            "pre_seed": ["pre-seed", "preseed"],
            "seed": ["seed"],
            "series_a": ["series a"],
            "series_b": ["series b"],
            "series_c": ["series c"],
        }
        for stage, kws in stages.items():
            if any(kw in text for kw in kws):
                return stage
        return None

    def _extract_founded(self, soup: BeautifulSoup) -> int | None:
        text = soup.get_text()
        import re

        matches = re.findall(r"founded[:\s]*(\d{4})", text, re.IGNORECASE)
        return int(matches[0]) if matches else None

    def _extract_employees(self, soup: BeautifulSoup) -> str | None:
        text = soup.get_text()
        import re

        matches = re.findall(r"(\d+)[-\s]?(\d+)?\s*employees", text, re.IGNORECASE)
        if matches:
            return f"{matches[0][0]}-{matches[0][1]}" if matches[0][1] else matches[0][0]
        return None

    def _extract_founders(self, soup: BeautifulSoup) -> list[str]:
        founders = []
        for elem in soup.select('.founder, [class*="founder"]'):
            name = elem.get_text(strip=True)
            if name and len(name) < 100:
                founders.append(name)
        return founders[:5]

    def _extract_investors(self, soup: BeautifulSoup) -> list[str]:
        investors = []
        for link in soup.select('a[href*="investor"], a[href*="vc"]'):
            text = link.get_text(strip=True)
            if text and len(text) < 100:
                investors.append(text)
        return investors[:10]

    def _extract_description(self, soup: BeautifulSoup) -> str:
        meta = soup.find("meta", attrs={"name": "description"})
        if meta:
            return meta.get("content", "")
        first_p = soup.find("p")
        if first_p:
            return first_p.get_text(strip=True)[:2000]
        return ""

    def _extract_linkedin(self, soup: BeautifulSoup) -> str | None:
        for link in soup.find_all("a", href=True):
            if "linkedin.com" in link["href"]:
                return link["href"]
        return None
