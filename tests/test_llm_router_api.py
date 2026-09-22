"""
Tests for the LLM Router FastAPI endpoints.

Tests: endpoint contracts, auth, health, route status, error responses.
"""

from __future__ import annotations

import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
from fastapi.testclient import TestClient

from quantioa.services.llm_router.main import app, _init_components


# ─── Fixtures ──────────────────────────────────────────────────────────────────


VALID_MANIFEST_JSON = json.dumps({
    "aliases": {
        "alpha-generator": {"fallback_groups": ["pool-a"]},
        "sentiment": {"fallback_groups": ["pool-a"]},
    },
    "deployments": [
        {
            "route_id": "test-route-a",
            "alias_group": "pool-a",
            "provider": "gemini",
            "model": "gemini/test-model",
            "api_key_env": "TEST_GEMINI_KEY",
            "priority": 10,
            "max_concurrency": 4,
        },
    ],
})


@pytest.fixture
def client(monkeypatch):
    """Create a test client with mocked Redis and manifest."""
    monkeypatch.setenv("LLM_ROUTER_CONFIG_JSON", VALID_MANIFEST_JSON)
    monkeypatch.setenv("LLM_ROUTER_INTERNAL_TOKEN", "test-token")
    monkeypatch.setenv("TEST_GEMINI_KEY", "fake-api-key")

    # We use the sync TestClient which handles lifespan
    # Patch Redis to use fakeredis
    with patch("quantioa.services.llm_router.main.aioredis") as mock_aioredis:
        fake_redis = fakeredis.aioredis.FakeRedis()
        mock_aioredis.from_url.return_value = fake_redis
        with TestClient(app) as c:
            yield c


# ─── Health Endpoint ──────────────────────────────────────────────────────────


class TestHealthEndpoint:
    def test_health_returns_200(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["service"] == "llm-router"
        assert data["total_routes"] >= 0


# ─── Auth ─────────────────────────────────────────────────────────────────────


class TestAuth:
    def test_routes_requires_auth(self, client):
        resp = client.get("/routes")
        assert resp.status_code == 401

    def test_routes_with_valid_token(self, client):
        resp = client.get(
            "/routes",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200

    def test_routes_with_invalid_token(self, client):
        resp = client.get(
            "/routes",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert resp.status_code == 401


# ─── Route Admin Endpoints ───────────────────────────────────────────────────


class TestRouteAdmin:
    def test_list_routes(self, client):
        resp = client.get(
            "/routes",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        routes = resp.json()
        assert len(routes) >= 1
        assert routes[0]["route_id"] == "test-route-a"

    def test_get_route(self, client):
        resp = client.get(
            "/routes/test-route-a",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["route_id"] == "test-route-a"
        assert data["provider"] == "gemini"

    def test_get_nonexistent_route(self, client):
        resp = client.get(
            "/routes/nonexistent",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 404

    def test_reset_route(self, client):
        resp = client.post(
            "/routes/test-route-a/reset",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "reset"

    def test_reload_manifest(self, client):
        resp = client.post(
            "/reload",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "reloaded"
