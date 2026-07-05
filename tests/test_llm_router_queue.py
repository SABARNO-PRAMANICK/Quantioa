"""
Tests for the LLM Router lease queue.

Tests: lease selection, in-flight limits, lease release, cooldown skipping,
       no-stampede, TTL behavior, earliest retry-after calculation.
"""

from __future__ import annotations

import time
import pytest
import fakeredis.aioredis

from quantioa.services.llm_router.lease_queue import LeaseQueue
from quantioa.services.llm_router.manifest import Deployment, DeploymentCapabilities
from quantioa.services.llm_router.schemas import RouteState
from quantioa.services.llm_router.state import RouteStateManager


# ─── Fixtures ──────────────────────────────────────────────────────────────────


def _make_deployment(route_id: str, priority: int = 10, max_concurrency: int = 2, quota_scope: str = "") -> Deployment:
    return Deployment(
        route_id=route_id,
        alias_group="test-pool",
        provider="gemini",
        model="gemini/test-model",
        api_key_env="TEST_KEY",
        priority=priority,
        quota_scope=quota_scope or route_id,
        max_concurrency=max_concurrency,
        capabilities=DeploymentCapabilities(),
    )


@pytest.fixture
async def redis():
    r = fakeredis.aioredis.FakeRedis()
    yield r
    await r.aclose()


@pytest.fixture
async def state_manager(redis):
    return RouteStateManager(redis)


@pytest.fixture
async def queue(redis, state_manager):
    return LeaseQueue(redis, state_manager, lease_ttl=30)


# ─── Lease Selection ──────────────────────────────────────────────────────────


class TestLeaseSelection:
    @pytest.mark.asyncio
    async def test_select_best_route(self, queue):
        d1 = _make_deployment("route-a", priority=20)
        d2 = _make_deployment("route-b", priority=10)
        result = await queue.select_and_lease([d1, d2])
        assert result is not None
        deployment, lease = result
        assert deployment.route_id == "route-b"  # lower priority = preferred

    @pytest.mark.asyncio
    async def test_skips_attempted_routes(self, queue):
        d1 = _make_deployment("route-a", priority=10)
        d2 = _make_deployment("route-b", priority=20)
        result = await queue.select_and_lease([d1, d2], attempted_route_ids={"route-a"})
        assert result is not None
        assert result[0].route_id == "route-b"

    @pytest.mark.asyncio
    async def test_returns_none_when_all_attempted(self, queue):
        d1 = _make_deployment("route-a")
        result = await queue.select_and_lease([d1], attempted_route_ids={"route-a"})
        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_for_empty_candidates(self, queue):
        result = await queue.select_and_lease([])
        assert result is None


# ─── Concurrency Limits ──────────────────────────────────────────────────────


class TestConcurrencyLimits:
    @pytest.mark.asyncio
    async def test_max_concurrency_enforced(self, queue):
        d = _make_deployment("route-a", max_concurrency=1)
        result1 = await queue.select_and_lease([d])
        assert result1 is not None
        # Second lease should fail
        result2 = await queue.select_and_lease([d])
        assert result2 is None

    @pytest.mark.asyncio
    async def test_release_allows_new_lease(self, queue):
        d = _make_deployment("route-a", max_concurrency=1)
        result1 = await queue.select_and_lease([d])
        assert result1 is not None
        await queue.release_lease(result1[1])
        result2 = await queue.select_and_lease([d])
        assert result2 is not None


# ─── Cooldown Skipping ────────────────────────────────────────────────────────


class TestCooldownSkipping:
    @pytest.mark.asyncio
    async def test_skips_cooling_route(self, queue, state_manager):
        d1 = _make_deployment("route-a", priority=10)
        d2 = _make_deployment("route-b", priority=20)
        # Cool down route-a
        await state_manager.set_cooling_down("route-a", time.time() + 60)
        result = await queue.select_and_lease([d1, d2])
        assert result is not None
        assert result[0].route_id == "route-b"

    @pytest.mark.asyncio
    async def test_skips_exhausted_route(self, queue, state_manager):
        d1 = _make_deployment("route-a", priority=10)
        d2 = _make_deployment("route-b", priority=20)
        await state_manager.mark_exhausted("route-a")
        result = await queue.select_and_lease([d1, d2])
        assert result is not None
        assert result[0].route_id == "route-b"

    @pytest.mark.asyncio
    async def test_skips_disabled_route(self, queue, state_manager):
        d1 = _make_deployment("route-a", priority=10)
        d2 = _make_deployment("route-b", priority=20)
        await state_manager.mark_disabled("route-a")
        result = await queue.select_and_lease([d1, d2])
        assert result is not None
        assert result[0].route_id == "route-b"

    @pytest.mark.asyncio
    async def test_skips_scope_cooldown(self, queue, state_manager):
        d1 = _make_deployment("route-a", priority=10, quota_scope="shared-scope")
        d2 = _make_deployment("route-b", priority=20)
        await state_manager.set_scope_cooldown("shared-scope", time.time() + 60)
        result = await queue.select_and_lease([d1, d2])
        assert result is not None
        assert result[0].route_id == "route-b"

    @pytest.mark.asyncio
    async def test_all_cooling_returns_none(self, queue, state_manager):
        d1 = _make_deployment("route-a")
        d2 = _make_deployment("route-b")
        await state_manager.set_cooling_down("route-a", time.time() + 60)
        await state_manager.set_cooling_down("route-b", time.time() + 60)
        result = await queue.select_and_lease([d1, d2])
        assert result is None


# ─── Earliest Retry After ────────────────────────────────────────────────────


class TestEarliestRetryAfter:
    @pytest.mark.asyncio
    async def test_returns_soonest_cooldown(self, queue, state_manager):
        d1 = _make_deployment("route-a")
        d2 = _make_deployment("route-b")
        now = time.time()
        await state_manager.set_cooling_down("route-a", now + 60)
        await state_manager.set_cooling_down("route-b", now + 10)
        retry_after = await queue.get_earliest_retry_after([d1, d2])
        assert 5 < retry_after < 15  # approximately 10 seconds

    @pytest.mark.asyncio
    async def test_returns_zero_when_no_cooldowns(self, queue):
        d = _make_deployment("route-a")
        retry_after = await queue.get_earliest_retry_after([d])
        assert retry_after == 0.0


# ─── Concurrency Stress Tests & Rate Limits ─────────────────────────────────

import asyncio

class TestConcurrencyStressAndRateLimits:
    @pytest.mark.asyncio
    async def test_concurrent_leases_do_not_exceed_limit(self, queue):
        d = _make_deployment("route-stress", max_concurrency=3)
        
        # Spawn 10 concurrent requests
        results = await asyncio.gather(*[
            queue.select_and_lease([d]) for _ in range(10)
        ])
        
        # Only 3 should succeed, 7 should be None
        successes = [r for r in results if r is not None]
        assert len(successes) == 3
        
        # Release one and verify another can be leased
        await queue.release_lease(successes[0][1])
        result = await queue.select_and_lease([d])
        assert result is not None

    @pytest.mark.asyncio
    async def test_rpm_rate_limit(self, queue):
        d = _make_deployment("route-rpm", max_concurrency=10)
        d.rpm = 2
        
        r1 = await queue.select_and_lease([d])
        assert r1 is not None
        r2 = await queue.select_and_lease([d])
        assert r2 is not None
        
        # 3rd should fail due to RPM limit
        r3 = await queue.select_and_lease([d])
        assert r3 is None
        
    @pytest.mark.asyncio
    async def test_capabilities_filtering(self, queue):
        d_no_reasoning = _make_deployment("route-basic", priority=10)
        d_no_reasoning.capabilities.supports_reasoning = False
        d_reasoning = _make_deployment("route-smart", priority=20)
        d_reasoning.capabilities.supports_reasoning = True
        
        # Asking for reasoning should skip route-basic despite lower priority
        caps = DeploymentCapabilities(supports_reasoning=True)
        r = await queue.select_and_lease([d_no_reasoning, d_reasoning], requested_capabilities=caps)
        assert r is not None
        assert r[0].route_id == "route-smart"
