"""Tests for the CLI and the startup collector.

The CLI tests exist because five commands previously printed a message and
exited zero without doing anything. A command that reports success while doing
nothing is worse than an absent one, so these assert on exit codes.
"""

import json

import pytest
from typer.testing import CliRunner

from src.cli.main import app
from src.startups.collector import (
    CollectedStartup,
    StartupCollector,
    looks_like_company_site,
)

runner = CliRunner()


class Hit:
    def __init__(self, url, title, snippet="", source="stub", rank=1):
        self.url = url
        self.title = title
        self.snippet = snippet
        self.source = source
        self.rank = rank


class StubSearch:
    def __init__(self, results):
        self.results = results
        self.queries: list[str] = []

    async def search(self, query, num_results=10, sources=None):
        self.queries.append(query)
        return self.results


# --------------------------------------------------------------------------
# CLI: commands must not report success while doing nothing
# --------------------------------------------------------------------------


def test_help_lists_every_command():
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    for command in (
        "crawl",
        "discover-grants",
        "verify-emails",
        "rank",
        "generate-outreach",
        "export",
        "import-financials",
        "dashboard",
        "scheduler",
    ):
        assert command in result.output


def test_rank_fails_when_the_profile_is_missing():
    result = runner.invoke(app, ["rank", "--config", "does-not-exist.json"])

    assert result.exit_code == 1
    assert "profile not found" in result.output


def test_rank_fails_on_malformed_json(tmp_path):
    path = tmp_path / "profile.json"
    path.write_text("{not json", encoding="utf-8")

    result = runner.invoke(app, ["rank", "--config", str(path)])

    assert result.exit_code == 1
    assert "not valid JSON" in result.output


def test_rank_names_the_missing_profile_fields(tmp_path):
    path = tmp_path / "profile.json"
    path.write_text(json.dumps({"name": "Aerora"}), encoding="utf-8")

    result = runner.invoke(app, ["rank", "--config", str(path)])

    assert result.exit_code == 1
    assert "missing required fields" in result.output
    assert "sectors" in result.output


def test_export_rejects_an_unknown_type():
    result = runner.invoke(app, ["export", "bananas"])

    assert result.exit_code == 1
    assert "unknown type" in result.output


def test_generate_outreach_rejects_an_unknown_template():
    result = runner.invoke(
        app, ["generate-outreach", "--opportunity", "1", "--template", "telepathy"]
    )

    assert result.exit_code == 1
    assert "unknown template" in result.output


def test_import_financials_fails_on_a_missing_file():
    result = runner.invoke(app, ["import-financials", "nope.csv", "--actor", "finance@aerora.test"])

    assert result.exit_code == 1
    assert "file not found" in result.output


def test_import_financials_rejects_an_unknown_basis(tmp_path):
    path = tmp_path / "f.csv"
    path.write_text("month,saas\n2027-01,1000\n", encoding="utf-8")

    result = runner.invoke(
        app,
        ["import-financials", str(path), "--actor", "a", "--basis", "vibes"],
    )

    assert result.exit_code == 1
    assert "unknown basis" in result.output


def test_scheduler_rejects_an_unknown_action():
    """It previously accepted any action and printed it back."""
    result = runner.invoke(app, ["scheduler", "restart"])

    assert result.exit_code == 1
    assert "unknown action" in result.output
    # Tells the operator what actually starts a worker.
    assert "celery -A" in result.output


def test_scheduler_schedule_lists_the_jobs():
    result = runner.invoke(app, ["scheduler", "schedule"])

    assert result.exit_code == 0
    assert "find-grants" in result.output
    assert "send-mail" in result.output


def test_every_beat_entry_is_a_registered_task():
    from src.scheduler.tasks import celery_app

    names = {entry["task"] for entry in celery_app.conf.beat_schedule.values()}
    assert names and names <= set(celery_app.tasks)


def test_dashboard_defaults_to_localhost():
    """0.0.0.0 exposed an API that can authorise outreach to every interface."""
    import inspect

    from src.cli.main import dashboard

    default = inspect.signature(dashboard).parameters["host"].default
    assert getattr(default, "default", default) == "127.0.0.1"


# --------------------------------------------------------------------------
# Startup collector: publisher and listicle rejection
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "title"),
    [
        ("https://techcrunch.com/2025/01/drone-startups", "Top 10 Drone Startups"),
        ("https://www.crunchbase.com/organization/acme", "Acme | Crunchbase"),
        ("https://inc42.com/features/best-robotics", "Best Robotics Companies"),
        ("https://www.linkedin.com/company/acme", "Acme | LinkedIn"),
        ("https://medium.com/@someone/drones", "Drones in 2025"),
    ],
)
def test_publisher_pages_are_rejected(url, title):
    """A search for startups returns mostly articles about startups."""
    assert looks_like_company_site(url=url, title=title) is False


@pytest.mark.parametrize(
    "title",
    [
        "Top 25 Drone Companies",
        "10 Best Robotics Startups to Watch",
        "Acme raises $20M Series B",
        "Drone Industry News",
        "2025 Guide to Autonomous Systems",
    ],
)
def test_listicle_and_news_titles_are_rejected(title):
    assert looks_like_company_site(url="https://example.com/", title=title) is False


def test_editorial_paths_are_rejected_on_any_host():
    assert looks_like_company_site(url="https://acme.com/blog/our-journey", title="Acme") is False


def test_deep_paths_are_rejected():
    """A company's own site is reached at its root or a shallow path."""
    assert looks_like_company_site(url="https://acme.com/a/b/c/d/e", title="Acme") is False


def test_company_homepage_is_accepted():
    assert (
        looks_like_company_site(
            url="https://aeroradynamics.com/", title="Aerora Dynamics | Industrial Drones"
        )
        is True
    )


async def test_collection_keeps_companies_and_rejects_publishers():
    search = StubSearch(
        [
            Hit("https://aeroradynamics.com/", "Aerora Dynamics | Drones", "We build drones."),
            Hit("https://techcrunch.com/2025/drones", "Top 10 Drone Startups"),
            Hit("https://skyfleet.io/", "SkyFleet", "Autonomous inspection."),
        ]
    )

    result = await StartupCollector(search).collect(["drone"], max_queries=1)

    names = {s.name for s in result.startups}
    assert names == {"Aerora Dynamics", "SkyFleet"}
    assert result.rejected_publishers == 1


async def test_name_comes_from_the_site_not_the_headline():
    """'Top 10 Drone Startups in 2025' must never become a company name."""
    search = StubSearch(
        [Hit("https://skyfleet.io/about", "SkyFleet - Autonomous Drone Inspection")]
    )

    result = await StartupCollector(search).collect(["drone"], max_queries=1)

    assert result.startups[0].name == "SkyFleet"


async def test_name_falls_back_to_the_domain():
    search = StubSearch(
        [
            Hit(
                "https://skyfleet.io/",
                "Autonomous aerial inspection for industrial assets at scale",
            )
        ]
    )

    result = await StartupCollector(search).collect(["drone"], max_queries=1)

    # The title is a tagline, not a name, so the domain is used.
    assert result.startups[0].name == "Skyfleet"


async def test_website_is_normalised_to_the_root():
    search = StubSearch([Hit("https://www.skyfleet.io/products/x", "SkyFleet")])

    result = await StartupCollector(search).collect(["drone"], max_queries=1)

    assert result.startups[0].website == "https://skyfleet.io"


async def test_duplicate_hosts_are_collapsed():
    search = StubSearch(
        [
            Hit("https://skyfleet.io/", "SkyFleet"),
            Hit("https://skyfleet.io/team", "SkyFleet"),
        ]
    )

    result = await StartupCollector(search).collect(["drone"], max_queries=1)

    assert len(result.startups) == 1
    assert result.duplicates == 1


async def test_queries_are_built_from_sectors_not_hardcoded():
    """A baked-in year goes stale; sector-derived queries do not."""
    search = StubSearch([])

    await StartupCollector(search).collect(["quantum"], max_queries=2)

    assert all("quantum" in q for q in search.queries)
    assert not any("2024" in q or "2025" in q for q in search.queries)


async def test_query_count_is_capped():
    search = StubSearch([])

    await StartupCollector(search).collect(["a", "b", "c", "d", "e"], max_queries=3)

    assert len(search.queries) == 3


async def test_search_failure_does_not_abort_collection():
    class Failing:
        async def search(self, query, num_results=10, sources=None):
            raise RuntimeError("provider down")

    result = await StartupCollector(Failing()).collect(["drone"], max_queries=1)

    assert result.startups == []


async def test_legacy_collect_all_shape_is_preserved():
    """The crawler engine depends on this dictionary shape."""
    search = StubSearch([Hit("https://skyfleet.io/", "SkyFleet", "Drones.")])

    rows = await StartupCollector(search).collect_all(["drone"])

    assert rows[0]["name"] == "SkyFleet"
    assert rows[0]["website"] == "https://skyfleet.io"
    assert rows[0]["raw_data"]["collection_method"] == "search_result_filtered"


def test_collected_startup_truncates_for_the_column_widths():
    startup = CollectedStartup(name="x" * 900, website="https://x.io", description="y" * 5000)
    payload = startup.as_dict()

    assert len(payload["name"]) == 500
    assert len(payload["description"]) == 2000
