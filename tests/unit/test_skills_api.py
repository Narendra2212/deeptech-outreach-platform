"""Tests for the skill catalogue API.

Uses FastAPI's TestClient against the real app. These routes are pure
registry reads and touch no database, so they need no live PostgreSQL.
"""

import pytest
from fastapi.testclient import TestClient

from src.dashboard.backend.routers.skills import router


@pytest.fixture(scope="module")
def client() -> TestClient:
    """A minimal app carrying only the skills router.

    The full dashboard app opens a database connection on startup, which these
    tests do not need and should not require.
    """
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_list_returns_active_skills_only(client):
    response = client.get("/api/skills")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 68
    assert all(item["restricted"] is False for item in body["items"])


def test_list_can_include_restricted(client):
    response = client.get("/api/skills", params={"include_restricted": True})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 70
    restricted = [i for i in body["items"] if i["restricted"]]
    assert {i["name"] for i in restricted} == {
        "payroll-processing",
        "tax-compliance-management",
    }
    assert all(i["restriction_reason"] for i in restricted)


@pytest.mark.parametrize(
    ("pack", "expected"),
    [
        ("fundraising", 15),
        ("cfo", 34),
        ("investor_research", 8),
        ("investor_relations", 11),
    ],
)
def test_list_filters_by_pack(client, pack, expected):
    """CFO has 36 skills, 2 of which are restricted and withheld by default."""
    response = client.get("/api/skills", params={"pack": pack})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == expected
    assert all(i["pack"] == pack for i in body["items"])


def test_list_rejects_unknown_pack(client):
    response = client.get("/api/skills", params={"pack": "nope"})
    assert response.status_code == 404


def test_search_filters_results(client):
    response = client.get("/api/skills", params={"q": "cap table"})

    assert response.status_code == 200
    names = {i["name"] for i in response.json()["items"]}
    assert "cap-table-management" in names


def test_search_combined_with_include_restricted_is_rejected(client):
    """Ambiguous request: search is active-only by design."""
    response = client.get(
        "/api/skills", params={"q": "tax", "include_restricted": True}
    )
    assert response.status_code == 400


def test_get_single_skill_returns_instructions(client):
    response = client.get("/api/skills/cash-monitoring")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "cash-monitoring"
    assert body["pack"] == "cfo"
    assert body["category"] == "cash-treasury"
    assert body["licence"] == "MIT"
    assert len(body["instructions"]) > 200
    assert body["restricted"] is False


def test_restricted_skill_instructions_carry_notice(client):
    response = client.get("/api/skills/payroll-processing")

    assert response.status_code == 200
    body = response.json()
    assert body["restricted"] is True
    assert body["restriction_reason"]
    assert body["instructions"].startswith("> RESTRICTED SKILL — NOT ACTIVE.")


def test_unknown_skill_returns_404(client):
    response = client.get("/api/skills/no-such-skill")
    assert response.status_code == 404


def test_graph_endpoint_resolves(client):
    response = client.get("/api/skills/graph")

    assert response.status_code == 200
    body = response.json()
    assert len(body["nodes"]) == 70

    nodes = set(body["nodes"])
    assert body["edges"]
    for edge in body["edges"]:
        assert edge["from"] in nodes
        assert edge["to"] in nodes
