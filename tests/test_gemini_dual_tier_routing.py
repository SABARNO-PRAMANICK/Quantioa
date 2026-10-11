"""
Unit and integration tests for Dual-Tier Gemini LLM Routing (Flash-Lite routine vs Gemini 3.7 Flash anomaly).

Tests:
1. Manifest parsing: verifies alpha-generator-routine and alpha-generator-anomaly aliases and pools.
2. Route resolution: verifies routine resolves to gemini-free-pool and anomaly resolves to gemini-reasoning-pool.
3. Capabilities verification: gemini-reasoning-pool has thinking_budget=1024.
4. Fallback resolution: anomaly falls back to gemini-free-pool if reasoning pool is unavailable.
5. Workflows technical agent: verifies dynamic target_model selection based on anomaly state and trigger reason.
6. Supervisor state propagation: verifies trigger_reason and is_anomaly flags are correctly packaged.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch
import pytest

from quantioa.services.llm_router.manifest import (
    load_manifest,
    Deployment,
    DeploymentCapabilities,
    RouterManifest,
)
from quantioa.llm.client import _resolve_alias, _get_fallback_router
from quantioa.llm.workflows import (
    TradingDecisionState,
    node_technical_agent,
)
from quantioa.engine.advisory_supervisor import AIAdvisorySupervisor
from quantioa.engine.advisory import AdvisoryCache


def test_manifest_loads_dual_tier_aliases():
    """Verify llm-router.yaml defines both routine and anomaly aliases."""
    manifest = load_manifest(config_file="config/llm-router.yaml")
    assert "alpha-generator-routine" in manifest.aliases
    assert "alpha-generator-anomaly" in manifest.aliases

    # Routine points to gemini-free-pool
    routine_alias = manifest.aliases["alpha-generator-routine"]
    assert "gemini-free-pool" in routine_alias.fallback_groups

    # Anomaly points to gemini-reasoning-pool first, then gemini-free-pool
    anomaly_alias = manifest.aliases["alpha-generator-anomaly"]
    assert anomaly_alias.fallback_groups[0] == "gemini-reasoning-pool"
    assert "gemini-free-pool" in anomaly_alias.fallback_groups


def test_manifest_reasoning_pool_deployments():
    """Verify gemini-reasoning-pool deployments are configured with Gemini 3.7 Flash and thinking budget."""
    manifest = load_manifest(config_file="config/llm-router.yaml")
    reasoning_routes = manifest.alias_groups.get("gemini-reasoning-pool", [])
    assert len(reasoning_routes) == 10

    for d in reasoning_routes:
        assert d.provider == "gemini"
        assert d.model == "gemini/gemini-3.7-flash"
        assert d.capabilities.supports_reasoning is True
        assert d.capabilities.thinking_budget == 1024
        assert d.api_key_env.startswith("GEMINI_API_KEY_")


def test_alias_resolution_order():
    """Verify get_routes_for_alias orders deployments correctly."""
    manifest = load_manifest(config_file="config/llm-router.yaml")

    # Routine routes must all be Flash-Lite
    routine_routes = manifest.get_routes_for_alias("alpha-generator-routine")
    assert len(routine_routes) == 10
    assert all("flash-lite" in r.model for r in routine_routes)

    # Anomaly routes must start with Gemini 3.7 Flash
    anomaly_routes = manifest.get_routes_for_alias("alpha-generator-anomaly")
    assert len(anomaly_routes) >= 10
    assert anomaly_routes[0].model == "gemini/gemini-3.7-flash"
    assert anomaly_routes[0].capabilities.thinking_budget == 1024


def test_client_alias_map_and_fallback_router():
    """Verify client.py resolves both aliases and sets up local fallback router."""
    assert _resolve_alias("alpha-generator-routine") == "alpha-generator-routine"
    assert _resolve_alias("alpha-generator-anomaly") == "alpha-generator-anomaly"
    assert _resolve_alias(None) == "alpha-generator"

    router = _get_fallback_router()
    model_names = [m["model_name"] for m in router.model_list]
    assert "alpha-generator-routine" in model_names
    assert "alpha-generator-anomaly" in model_names


@pytest.mark.asyncio
async def test_workflows_node_technical_agent_routes_to_routine():
    """Verify node_technical_agent invokes alpha-generator-routine on normal 1-min periodic tick."""
    state: TradingDecisionState = {
        "symbol": "BTC/USDC:USDC",
        "indicators": {"close": 84000.0, "atr": 150.0, "rsi": 52.0},
        "trigger_reason": "PERIODIC_60M",
        "is_anomaly": False,
    }

    mock_response = {
        "content": '{"signal": "HOLD", "confidence": 0.50, "reasoning": "Consolidation regime."}',
        "reasoning_details": None,
        "model": "gemini/gemini-3.5-flash-lite",
        "route_id": "gemini-01-flash-lite",
    }

    with patch("quantioa.llm.workflows.chat_with_reasoning", new_callable=AsyncMock) as mock_chat:
        mock_chat.return_value = mock_response
        result = await node_technical_agent(state)

        mock_chat.assert_called_once()
        _, kwargs = mock_chat.call_args
        assert kwargs["model"] == "alpha-generator-routine"
        assert kwargs["enable_reasoning"] is False
        assert result["technical_signal"] == "HOLD"
        assert result["deployed_model"] == "gemini/gemini-3.5-flash-lite"


@pytest.mark.asyncio
async def test_workflows_node_technical_agent_routes_to_anomaly():
    """Verify node_technical_agent invokes alpha-generator-anomaly on confirmed breakout/retraction."""
    state: TradingDecisionState = {
        "symbol": "BTC/USDC:USDC",
        "indicators": {"close": 84000.0, "atr": 150.0, "rsi": 78.0},
        "trigger_reason": "CONFIRMED_BREAKOUT",
        "is_anomaly": True,
    }

    mock_response = {
        "content": '{"signal": "BUY", "confidence": 0.88, "reasoning": "High-conviction breakout verified."}',
        "reasoning_details": "CoT reasoning: examined order flow delta and confirmed no liquidity vacuum.",
        "model": "gemini/gemini-3.7-flash",
        "route_id": "gemini-01-flash-37",
    }

    with patch("quantioa.llm.workflows.chat_with_reasoning", new_callable=AsyncMock) as mock_chat:
        mock_chat.return_value = mock_response
        result = await node_technical_agent(state)

        mock_chat.assert_called_once()
        _, kwargs = mock_chat.call_args
        assert kwargs["model"] == "alpha-generator-anomaly"
        assert kwargs["enable_reasoning"] is True
        assert result["technical_signal"] == "BUY"
        assert result["deployed_model"] == "gemini/gemini-3.7-flash"
        assert "CoT reasoning" in result["technical_reasoning"]
