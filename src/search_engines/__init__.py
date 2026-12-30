"""Search engines for web discovery (Tavily, SerpAPI, DuckDuckGo)."""

from src.search_engines.duckduckgo import DuckDuckGoSearchEngine
from src.search_engines.manager import LicensedSearch, SearchEngineManager, licensed_search
from src.search_engines.serpapi import SerpAPISearchEngine
from src.search_engines.tavily import TavilySearchEngine

__all__ = [
    "TavilySearchEngine",
    "SerpAPISearchEngine",
    "DuckDuckGoSearchEngine",
    "SearchEngineManager",
    "LicensedSearch",
    "licensed_search",
]
