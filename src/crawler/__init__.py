"""Web crawler module for DeepTech Outreach Platform."""

from src.crawler.engine import CrawlerEngine
from src.crawler.spiders.government_spider import GovernmentSpider
from src.crawler.spiders.investor_spider import InvestorSpider
from src.crawler.spiders.opportunity_spider import OpportunitySpider
from src.crawler.spiders.startup_spider import StartupSpider

__all__ = [
    "CrawlerEngine",
    "OpportunitySpider",
    "GovernmentSpider",
    "InvestorSpider",
    "StartupSpider",
]
