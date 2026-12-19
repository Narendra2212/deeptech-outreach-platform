"""Integration tests for the API against a real database.

Previously these used ``AsyncClient(app=app)``, which newer httpx no longer
supports as a shortcut; the calls hung rather than failing, which is why the
module looked broken. They now go through ``ASGITransport`` explicitly.
"""

import pytest
from httpx import ASGITransport, AsyncClient

from src.dashboard.backend.main import app
from tests.integration.conftest import requires_db

pytestmark = requires_db


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def test_health_check(client):
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


async def test_list_opportunities(client):
    response = await client.get("/api/opportunities")

    assert response.status_code == 200
    data = response.json()
    assert "items" in data
    assert "total" in data


async def test_skill_catalogue_is_served(client):
    """The registry must load inside the running app, not just in isolation."""
    response = await client.get("/api/skills")

    assert response.status_code == 200
    assert response.json()["total"] == 68


async def test_skill_graph_resolves_in_the_app(client):
    response = await client.get("/api/skills/graph")

    assert response.status_code == 200
    body = response.json()
    nodes = set(body["nodes"])
    assert len(nodes) == 70
    for edge in body["edges"]:
        assert edge["from"] in nodes
        assert edge["to"] in nodes


async def test_openapi_schema_builds(client):
    """A malformed response model only surfaces when the schema is generated."""
    response = await client.get("/openapi.json")

    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/finance/metrics" in paths
    assert "/api/fundraising/rounds" in paths
    assert "/api/agents/runs" in paths
