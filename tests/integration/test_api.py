"""Integration tests for API."""

import pytest
from httpx import AsyncClient

from src.dashboard.backend.main import app


class TestAPI:
    @pytest.fixture
    async def client(self):
        async with AsyncClient(app=app, base_url="http://test") as ac:
            yield ac

    @pytest.mark.asyncio
    async def test_health_check(self, client):
        response = await client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"

    @pytest.mark.asyncio
    async def test_list_opportunities(self, client):
        response = await client.get("/api/opportunities")
        assert response.status_code == 200
        data = response.json()
        assert "items" in data
        assert "total" in data
