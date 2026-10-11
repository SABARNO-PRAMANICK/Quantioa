"""
Unit tests for LLM Router Upstream 503 Hardening, Adaptive Timeout, and Retry Budget (Phase 1).
"""

import time
import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from quantioa.services.llm_router.errors import (
    ErrorCategory,
    classify_error,
)
from quantioa.services.llm_router.manifest import (
    Deployment,
    DeploymentCapabilities,
    RouterManifest,
)
from quantioa.services.llm_router.router import (
    AdaptiveTimeoutTracker,
    LLMRouter,
    NoRouteAvailableError,
    RetryBudgetTracker,
)
from quantioa.services.llm_router.schemas import RouteState


# ─── 1. 503 vs 429 Classification ─────────────────────────────────────────────


def test_classify_503_service_unavailable():
    exc = type("Err", (Exception,), {"status_code": 503})("Service Unavailable")
    res = classify_error(exc)
    assert res.category == ErrorCategory.SERVICE_UNAVAILABLE
    assert res.status_code == 503
    assert res.retryable_on_other_route is False


def test_classify_429_rate_limited():
    exc = type("Err", (Exception,), {"status_code": 429})("Rate limit exceeded")
    res = classify_error(exc)
    assert res.category == ErrorCategory.RATE_LIMITED
    assert res.status_code == 429
    assert res.retryable_on_other_route is True


# ─── 2. Adaptive p95 Timeout ───────────────────────────────────────────────────


def test_adaptive_timeout_tracker_default():
    tracker = AdaptiveTimeoutTracker()
    timeout = tracker.get_timeout()
    assert 8.0 <= timeout <= 45.0
    # Default is 1.5 * 12 + 2 * 2 = 22.0
    assert timeout == 22.0


def test_adaptive_timeout_tracker_with_samples():
    tracker = AdaptiveTimeoutTracker()
    # Add fast responses (e.g. 1.0s to 2.0s)
    for _ in range(20):
        tracker.record_latency(1.5)
    # p95 will be 1.5, sigma 0.0 -> 1.5 * 1.5 = 2.25 -> clamped to min 8.0s
    assert tracker.get_timeout() == 8.0

    # Add slow responses (e.g. 35s)
    for _ in range(20):
        tracker.record_latency(35.0)
    # Calculated will exceed 45.0 -> clamped to 45.0s
    assert tracker.get_timeout() == 45.0


# ─── 3. 15% Retry Budget Cap ───────────────────────────────────────────────────


def test_retry_budget_tracker_enforces_15_percent():
    tracker = RetryBudgetTracker(window_seconds=60.0, retry_cap_fraction=0.15)

    # 10 first attempts
    for _ in range(10):
        tracker.record_first_attempt()

    # 1 retry out of 10 is 10% <= 15% -> allowed
    assert tracker.can_retry() is True
    tracker.record_retry()

    # 2nd retry out of 10 would be 20% > 15% -> rejected!
    assert tracker.can_retry() is False

    # Add 10 more first attempts (total 20 attempts)
    for _ in range(10):
        tracker.record_first_attempt()

    # Now 2 retries out of 20 is 10% <= 15% -> allowed!
    assert tracker.can_retry() is True
    tracker.record_retry()

    # 3 retries out of 20 is 15% -> allowed!
    assert tracker.can_retry() is True
    tracker.record_retry()

    # 4 retries out of 20 would be 20% > 15% -> rejected!
    assert tracker.can_retry() is False


# ─── 4. Router 503 Key Rotation Prevention ─────────────────────────────────────


@pytest.mark.asyncio
async def test_503_does_not_rotate_keys_of_same_model():
    """Verify that a 503 on gemini-01 backs off the model and does NOT hammer gemini-02 or gemini-03."""
    d1 = Deployment(
        route_id="gemini-01",
        alias_group="pool",
        provider="gemini",
        model="gemini/gemini-3.5-flash-lite",
        api_key_env="K1",
        priority=1,
    )
    d2 = Deployment(
        route_id="gemini-02",
        alias_group="pool",
        provider="gemini",
        model="gemini/gemini-3.5-flash-lite",
        api_key_env="K2",
        priority=2,
    )
    d3 = Deployment(
        route_id="gemini-03",
        alias_group="pool",
        provider="gemini",
        model="gemini/gemini-3.5-flash-lite",
        api_key_env="K3",
        priority=3,
    )

    manifest = MagicMock(spec=RouterManifest)
    manifest.get_routes_for_alias.return_value = [d1, d2, d3]

    state_mgr = AsyncMock()
    state_mgr.get_model_consecutive_503.return_value = 0
    state_mgr.set_model_cooldown = AsyncMock()
    state_mgr.set_cooling_down = AsyncMock()

    lease_queue = AsyncMock()
    lease_mock = MagicMock()
    # First lease returns d1
    lease_queue.select_and_lease.return_value = (d1, lease_mock)
    lease_queue.get_earliest_retry_after.return_value = 15.0

    router = LLMRouter(manifest, state_mgr, lease_queue)

    # Mock call_provider to simulate 503 Service Unavailable
    with patch("quantioa.services.llm_router.router.call_provider") as mock_call:
        exc_503 = type("Err", (Exception,), {"status_code": 503})("Service Unavailable")
        mock_call.side_effect = exc_503

        with pytest.raises(NoRouteAvailableError) as exc_info:
            await router.route_request(
                alias="alpha-generator",
                messages=[{"role": "user", "content": "hello"}],
            )

        assert "503" in str(exc_info.value)
        # Verify call_provider was called EXACTLY ONCE (did NOT rotate to d2 or d3!)
        assert mock_call.call_count == 1
        # Verify model cooldown was set
        state_mgr.set_model_cooldown.assert_called_once()
        args = state_mgr.set_model_cooldown.call_args[0]
        assert args[0] == "gemini/gemini-3.5-flash-lite"
        # Consecutive failure count passed was 1
        assert args[2] == 1


@pytest.mark.asyncio
async def test_503_fallback_to_different_model_when_available():
    """Verify that when 503 occurs on Gemini, router skips Gemini keys but DOES allow failover to Grok."""
    d_gemini_1 = Deployment(
        route_id="gemini-01",
        alias_group="pool",
        provider="gemini",
        model="gemini/gemini-3.5-flash-lite",
        api_key_env="K1",
        priority=1,
    )
    d_gemini_2 = Deployment(
        route_id="gemini-02",
        alias_group="pool",
        provider="gemini",
        model="gemini/gemini-3.5-flash-lite",
        api_key_env="K2",
        priority=2,
    )
    d_grok = Deployment(
        route_id="grok-fallback",
        alias_group="pool",
        provider="openrouter",
        model="openrouter/x-ai/grok-4.3",
        api_key_env="OR_KEY",
        priority=10,
    )

    manifest = MagicMock(spec=RouterManifest)
    manifest.get_routes_for_alias.return_value = [d_gemini_1, d_gemini_2, d_grok]

    state_mgr = AsyncMock()
    state_mgr.get_model_consecutive_503.return_value = 0
    state_mgr.set_model_cooldown = AsyncMock()
    state_mgr.set_cooling_down = AsyncMock()
    state_mgr.reset_model_503 = AsyncMock()

    lease_queue = AsyncMock()
    lease_mock_1 = MagicMock()
    lease_mock_2 = MagicMock()

    # First lease gives gemini-01, second lease gives grok-fallback (gemini-02 skipped!)
    lease_queue.select_and_lease.side_effect = [
        (d_gemini_1, lease_mock_1),
        (d_grok, lease_mock_2),
    ]

    router = LLMRouter(manifest, state_mgr, lease_queue)
    # Give plenty of first attempts so retry budget is not breached
    for _ in range(20):
        router.retry_budget.record_first_attempt()

    mock_resp = MagicMock()
    mock_resp.choices = [MagicMock()]
    mock_resp.choices[0].message.content = "Grok response"
    mock_resp.choices[0].message.reasoning_details = None
    mock_resp.usage.prompt_tokens = 10
    mock_resp.usage.completion_tokens = 5

    with patch("quantioa.services.llm_router.router.call_provider") as mock_call:
        # First call (gemini-01) fails with 503, second call (grok) succeeds
        mock_call.side_effect = [
            type("Err", (Exception,), {"status_code": 503})("Gemini 503 Down"),
            mock_resp,
        ]

        result = await router.route_request(
            alias="alpha-generator",
            messages=[{"role": "user", "content": "hello"}],
        )

        assert result["content"] == "Grok response"
        assert result["model"] == "openrouter/x-ai/grok-4.3"
        # Total calls: 2 (gemini-01 then grok; gemini-02 was NEVER called!)
        assert mock_call.call_count == 2
        # Gemini model cooldown was recorded
        state_mgr.set_model_cooldown.assert_called_once()
        assert state_mgr.set_model_cooldown.call_args[0][0] == "gemini/gemini-3.5-flash-lite"


def test_retry_budget_window_eviction():
    tracker = RetryBudgetTracker(window_seconds=1.0, retry_cap_fraction=0.15)
    # Record 10 active attempts
    for _ in range(10):
        tracker.record_first_attempt()
    # Add old retries from 2 seconds ago that should be evicted
    tracker._retries.append(time.time() - 2.0)
    tracker._retries.append(time.time() - 2.0)

    # Old retries get evicted so projected retries is 1 / 10 = 10% <= 15% -> True
    assert tracker.can_retry() is True
