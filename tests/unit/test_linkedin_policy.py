"""Tests for LinkedIn access policy and compliant discovery.

The point of these is narrow and important: prove the platform never fetches
LinkedIn, and never returns an email address sourced from it.
"""

import pytest

from src.integrations.linkedin import (
    LinkedInPolicyError,
    LinkedInSearchService,
    assert_not_linkedin_fetch,
    is_linkedin_url,
    parse_linkedin_reference,
)


class Hit:
    def __init__(self, url, title, rank=1):
        self.url = url
        self.title = title
        self.rank = rank


class StubSearch:
    def __init__(self, results):
        self.results = results
        self.queries: list[str] = []

    async def search(self, query, num_results=10, sources=None):
        self.queries.append(query)
        return self.results


# --------------------------------------------------------------------------
# Policy guard
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/in/asha-rao",
        "https://linkedin.com/company/acme",
        "https://in.linkedin.com/in/dev",
        "https://uk.linkedin.com/in/sam",
        "https://lnkd.in/abc123",
    ],
)
def test_linkedin_hosts_are_recognised(url):
    assert is_linkedin_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://acme.com/team",
        "https://notlinkedin.com/in/x",
        "",
    ],
)
def test_non_linkedin_urls_are_not_flagged(url):
    assert is_linkedin_url(url) is False


def test_fetching_linkedin_is_refused_with_the_alternative_named():
    """Whoever hits this needs to know what to do instead."""
    with pytest.raises(LinkedInPolicyError) as exc:
        assert_not_linkedin_fetch("https://www.linkedin.com/in/asha-rao")

    message = str(exc.value)
    assert "User Agreement" in message
    assert "search-engine metadata" in message
    assert "src.investors.enrichment" in message


def test_non_linkedin_fetch_is_permitted():
    assert assert_not_linkedin_fetch("https://acme.com/team") is None


def test_service_fetch_method_always_refuses():
    """A caller reaching for a fetch finds a refusal, not an absent method."""
    with pytest.raises(LinkedInPolicyError):
        LinkedInSearchService.fetch("https://www.linkedin.com/in/x")

    with pytest.raises(LinkedInPolicyError, match="does not fetch pages"):
        LinkedInSearchService.fetch("https://example.com/x")


# --------------------------------------------------------------------------
# Reference parsing
# --------------------------------------------------------------------------


def test_profile_reference_from_a_search_result():
    reference = parse_linkedin_reference(
        url="https://www.linkedin.com/in/asha-rao",
        title="Asha Rao - Partner at Deeptech Capital | LinkedIn",
        discovered_via="google",
    )

    assert reference is not None
    assert reference.is_profile is True
    assert reference.slug == "asha-rao"
    assert reference.display_name == "Asha Rao"
    assert reference.headline == "Partner at Deeptech Capital"
    assert reference.discovered_via == "google"


def test_company_reference():
    reference = parse_linkedin_reference(
        url="https://www.linkedin.com/company/deeptech-capital",
        title="Deeptech Capital | LinkedIn",
    )

    assert reference is not None
    assert reference.is_company is True
    assert reference.slug == "deeptech-capital"
    assert reference.display_name == "Deeptech Capital"


def test_reference_records_metadata_as_its_source():
    """A consumer must not mistake this for scraped profile content."""
    reference = parse_linkedin_reference(
        url="https://www.linkedin.com/in/x", title="X | LinkedIn"
    )

    assert reference.as_dict()["source"] == "search_engine_metadata"


def test_non_profile_linkedin_url_yields_nothing():
    assert parse_linkedin_reference(url="https://www.linkedin.com/feed/") is None


def test_non_linkedin_url_yields_nothing():
    assert parse_linkedin_reference(url="https://acme.com/team") is None


def test_title_without_a_separator_still_gives_a_name():
    reference = parse_linkedin_reference(
        url="https://www.linkedin.com/in/x", title="Asha Rao | LinkedIn"
    )

    assert reference.display_name == "Asha Rao"
    assert reference.headline is None


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------


def test_query_is_scoped_to_profiles():
    query = LinkedInSearchService.build_query(company="Acme Ventures", role="partner")

    assert "site:linkedin.com/in" in query
    assert '"Acme Ventures"' in query
    assert '"partner"' in query


async def test_find_decision_makers_returns_profiles():
    search = StubSearch(
        [
            Hit(
                "https://www.linkedin.com/in/asha-rao",
                "Asha Rao - Partner at Acme Ventures | LinkedIn",
            ),
            Hit("https://acme.com/team", "Acme Team"),
        ]
    )

    result = await LinkedInSearchService(search).find_decision_makers(
        "Acme Ventures", roles=["partner"], max_roles=1
    )

    assert len(result.profiles) == 1
    assert result.profiles[0].display_name == "Asha Rao"
    assert result.non_linkedin_skipped == 1


async def test_discovery_never_returns_an_email():
    """Harvesting a contact from LinkedIn would breach the terms."""
    search = StubSearch(
        [
            Hit(
                "https://www.linkedin.com/in/asha-rao",
                "Asha Rao - Partner | LinkedIn",
            )
        ]
    )

    result = await LinkedInSearchService(search).find_decision_makers(
        "Acme", roles=["partner"], max_roles=1
    )
    payload = result.profiles[0].as_dict()

    assert "email" not in payload
    assert "work_email" not in payload


async def test_duplicate_profiles_are_collapsed():
    search = StubSearch(
        [
            Hit("https://www.linkedin.com/in/asha-rao", "Asha Rao - Partner | LinkedIn"),
            Hit("https://www.linkedin.com/in/asha-rao", "Asha Rao - GP | LinkedIn"),
        ]
    )

    result = await LinkedInSearchService(search).find_decision_makers(
        "Acme", roles=["partner"], max_roles=1
    )

    assert len(result.profiles) == 1


async def test_role_count_is_capped():
    """Each role is a paid query on Google CSE and SerpAPI."""
    search = StubSearch([])

    await LinkedInSearchService(search).find_decision_makers(
        "Acme", roles=["a", "b", "c", "d", "e", "f"], max_roles=2
    )

    assert len(search.queries) == 2


async def test_search_failure_does_not_abort_discovery():
    class Failing:
        async def search(self, query, num_results=10, sources=None):
            raise RuntimeError("provider down")

    result = await LinkedInSearchService(Failing()).find_decision_makers(
        "Acme", roles=["partner"], max_roles=1
    )

    assert result.references == []


# --------------------------------------------------------------------------
# The legacy module must no longer scrape
# --------------------------------------------------------------------------


def test_legacy_module_no_longer_fetches_or_parses_pages():
    """The page-fetching path was removed, not merely deprecated.

    Checked against the parsed AST rather than the file text, because the module
    docstring deliberately names what was removed and a substring search would
    match the explanation.
    """
    import ast
    import pathlib

    tree = ast.parse(
        pathlib.Path("src/linkedin/discovery.py").read_text(encoding="utf-8")
    )

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported.update(alias.name for alias in node.names)

    assert "BeautifulSoup" not in imported
    assert "bs4" not in imported
    assert "AsyncHTTPClient" not in imported
    assert not any("http" in name for name in imported)

    functions = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "_parse_profile" not in functions


async def test_legacy_wrapper_returns_no_email(monkeypatch):
    class StubManager:
        async def search(self, query, num_results=10, sources=None):
            return [
                Hit(
                    "https://www.linkedin.com/in/asha-rao",
                    "Asha Rao - Partner | LinkedIn",
                )
            ]

    monkeypatch.setattr(
        "src.search_engines.manager.SearchEngineManager", lambda: StubManager()
    )

    from src.linkedin.discovery import LinkedInDiscovery

    profiles = await LinkedInDiscovery().search_profiles(company="Acme")

    assert len(profiles) == 1
    assert profiles[0]["email"] is None
    assert profiles[0]["source"] == "search_engine_metadata"
