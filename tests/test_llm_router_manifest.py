"""
Tests for LLM Router manifest parsing and validation.

Tests: valid configs, missing fields, duplicate route IDs, invalid groups, env var refs.
"""

from __future__ import annotations

import pytest

from quantioa.services.llm_router.manifest import (
    Deployment,
    RouterManifest,
    load_manifest,
    _validate_manifest,
)


# ─── Fixtures ──────────────────────────────────────────────────────────────────


def _valid_raw() -> dict:
    return {
        "aliases": {
            "alpha-generator": {
                "fallback_groups": ["pool-a", "pool-b"],
            },
        },
        "deployments": [
            {
                "route_id": "route-a1",
                "alias_group": "pool-a",
                "provider": "gemini",
                "model": "gemini/gemini-3.1-flash-lite-preview",
                "api_key_env": "GEMINI_API_KEY_01",
                "priority": 10,
                "quota_scope": "gemini-project-01",
                "max_concurrency": 4,
            },
            {
                "route_id": "route-b1",
                "alias_group": "pool-b",
                "provider": "openrouter",
                "model": "openrouter/google/gemini-3.1-flash-lite-preview",
                "api_key_env": "OPENROUTER_API_KEY_01",
                "priority": 20,
            },
        ],
    }


# ─── Valid Config ──────────────────────────────────────────────────────────────


class TestValidManifest:
    def test_valid_config_parses(self):
        manifest = _validate_manifest(_valid_raw())
        assert len(manifest.deployments) == 2
        assert len(manifest.aliases) == 1
        assert "pool-a" in manifest.alias_groups
        assert "pool-b" in manifest.alias_groups

    def test_deployment_fields(self):
        manifest = _validate_manifest(_valid_raw())
        d = manifest.deployments["route-a1"]
        assert d.route_id == "route-a1"
        assert d.provider == "gemini"
        assert d.api_key_env == "GEMINI_API_KEY_01"
        assert d.quota_scope == "gemini-project-01"
        assert d.max_concurrency == 4

    def test_default_quota_scope(self):
        manifest = _validate_manifest(_valid_raw())
        d = manifest.deployments["route-b1"]
        # Default quota_scope is route_id
        assert d.quota_scope == "route-b1"

    def test_alias_resolution(self):
        manifest = _validate_manifest(_valid_raw())
        routes = manifest.get_routes_for_alias("alpha-generator")
        assert len(routes) == 2
        # pool-a first (priority 10), pool-b second (priority 20)
        assert routes[0].route_id == "route-a1"
        assert routes[1].route_id == "route-b1"

    def test_unknown_alias_returns_all(self):
        manifest = _validate_manifest(_valid_raw())
        routes = manifest.get_routes_for_alias("nonexistent")
        assert len(routes) == 2


# ─── Invalid Config ───────────────────────────────────────────────────────────


class TestInvalidManifest:
    def test_no_deployments_raises(self):
        with pytest.raises(ValueError, match="at least one deployment"):
            _validate_manifest({"aliases": {}, "deployments": []})

    def test_missing_route_id_raises(self):
        raw = _valid_raw()
        raw["deployments"][0]["route_id"] = ""
        with pytest.raises(ValueError, match="missing route_id"):
            _validate_manifest(raw)

    def test_duplicate_route_id_raises(self):
        raw = _valid_raw()
        raw["deployments"][1]["route_id"] = "route-a1"
        with pytest.raises(ValueError, match="Duplicate route_id"):
            _validate_manifest(raw)

    def test_missing_alias_group_raises(self):
        raw = _valid_raw()
        raw["deployments"][0]["alias_group"] = ""
        with pytest.raises(ValueError, match="missing alias_group"):
            _validate_manifest(raw)

    def test_missing_provider_raises(self):
        raw = _valid_raw()
        raw["deployments"][0]["provider"] = ""
        with pytest.raises(ValueError, match="missing provider"):
            _validate_manifest(raw)

    def test_missing_model_raises(self):
        raw = _valid_raw()
        raw["deployments"][0]["model"] = ""
        with pytest.raises(ValueError, match="missing model"):
            _validate_manifest(raw)

    def test_missing_api_key_env_raises(self):
        raw = _valid_raw()
        raw["deployments"][0]["api_key_env"] = ""
        with pytest.raises(ValueError, match="missing api_key_env"):
            _validate_manifest(raw)

    def test_invalid_fallback_group_raises(self):
        raw = _valid_raw()
        raw["aliases"]["alpha-generator"]["fallback_groups"] = ["nonexistent-pool"]
        with pytest.raises(ValueError, match="unknown group"):
            _validate_manifest(raw)


# ─── Load Manifest ────────────────────────────────────────────────────────────


class TestLoadManifest:
    def test_no_config_raises(self, monkeypatch):
        monkeypatch.delenv("LLM_ROUTER_CONFIG_JSON", raising=False)
        monkeypatch.delenv("LLM_ROUTER_CONFIG_FILE", raising=False)
        with pytest.raises(ValueError, match="No router manifest"):
            load_manifest()

    def test_invalid_json_raises(self, monkeypatch):
        monkeypatch.setenv("LLM_ROUTER_CONFIG_JSON", "{invalid json")
        with pytest.raises(ValueError, match="Invalid LLM_ROUTER_CONFIG_JSON"):
            load_manifest()

    def test_missing_file_raises(self, monkeypatch):
        monkeypatch.setenv("LLM_ROUTER_CONFIG_FILE", "/nonexistent/path.yaml")
        with pytest.raises(ValueError, match="Config file not found"):
            load_manifest()
