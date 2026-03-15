"""
Tests for Phase 8: Circuit Breaker (async integration with fakeredis).
Also tests: DeepDiveTask priority ordering, TradeProposal structure,
AnomalySnapshot fields — the Phase 8 data model contracts.
"""

import asyncio
import time

import pytest

from quantioa.models.types import AnomalySnapshot, DeepDiveTask, TradeProposal


# ── Data Model Contract Tests ────────────────────────────────────────────────


class TestDeepDiveTask:
    def test_priority_ordering_anomaly_before_heartbeat(self):
        anomaly = DeepDiveTask(symbol="X", source="anomaly", priority=0)
        heartbeat = DeepDiveTask(symbol="Y", source="heartbeat", priority=1)
        assert anomaly < heartbeat

    def test_priority_queue_ordering(self):
        q = asyncio.PriorityQueue()
        # Insert out of order
        q.put_nowait((1, DeepDiveTask(symbol="HB1", source="heartbeat", priority=1)))
        q.put_nowait((0, DeepDiveTask(symbol="AN1", source="anomaly", priority=0)))
        q.put_nowait((1, DeepDiveTask(symbol="HB2", source="heartbeat", priority=1)))

        # Should come out: anomaly first, then heartbeats
        first = q.get_nowait()
        assert first[1].source == "anomaly"

    def test_timestamp_auto_set(self):
        t = DeepDiveTask(symbol="TEST", source="heartbeat", priority=1)
        assert t.created_at > 0
        assert time.time() - t.created_at < 5.0  # Created just now


class TestTradeProposal:
    def test_all_fields_present(self):
        p = TradeProposal(
            symbol="RELIANCE",
            action="BUY",
            confidence=0.85,
            entry_price=2850.0,
            stop_loss=2800.0,
            take_profit=2950.0,
            reasoning="RSI oversold bounce",
            worker_id=2,
        )
        assert p.symbol == "RELIANCE"
        assert p.action == "BUY"
        assert p.confidence == 0.85
        assert p.worker_id == 2
        assert p.created_at > 0

    def test_hold_proposal(self):
        p = TradeProposal(
            symbol="TCS", action="HOLD", confidence=0.0,
            entry_price=0, stop_loss=0, take_profit=0,
            reasoning="No conviction", worker_id=0,
        )
        assert p.action == "HOLD"


class TestAnomalySnapshot:
    def test_all_channel_scores_present(self):
        snap = AnomalySnapshot(
            symbol="X",
            composite_score=0.72,
            volume_spike_score=0.8,
            price_velocity_score=0.5,
            indicator_divergence_score=0.6,
            regime_transition_score=0.3,
            ofi_surge_score=0.9,
            vpin_toxicity_score=1.0,
            triggered=True,
        )
        assert snap.triggered is True
        assert snap.composite_score == 0.72
        assert snap.vpin_toxicity_score == 1.0


# ── Circuit Breaker Tests (pure state machine, mocked Redis) ─────────────────


class TestCircuitBreakerStateMachine:
    """Test the circuit breaker state machine logic using fakeredis.

    These tests verify the 3-state machine transitions without a real Redis
    server. If fakeredis is not installed, these tests are skipped.
    """

    @pytest.fixture
    def redis_mock(self):
        try:
            import fakeredis.aioredis
            return fakeredis.aioredis.FakeRedis(decode_responses=True)
        except ImportError:
            pytest.skip("fakeredis not installed — skipping circuit breaker tests")

    @pytest.fixture
    def breaker(self, redis_mock):
        from quantioa.services.data.circuit_breaker import DataFeedCircuitBreaker
        return DataFeedCircuitBreaker(
            redis_client=redis_mock,
            broker_name="test",
            fail_max=3,
            timeout_seconds=5,
        )

    @pytest.mark.asyncio
    async def test_initial_state_is_closed(self, breaker):
        state = await breaker.get_state()
        assert state == "CLOSED"

    @pytest.mark.asyncio
    async def test_calls_permitted_when_closed(self, breaker):
        assert await breaker.is_call_permitted() is True

    @pytest.mark.asyncio
    async def test_failures_trip_to_open(self, breaker):
        for _ in range(3):  # fail_max = 3
            await breaker.record_failure()
        state = await breaker.get_state()
        assert state == "OPEN"

    @pytest.mark.asyncio
    async def test_calls_blocked_when_open(self, breaker):
        for _ in range(3):
            await breaker.record_failure()
        assert await breaker.is_call_permitted() is False

    @pytest.mark.asyncio
    async def test_success_resets_failure_count(self, breaker):
        await breaker.record_failure()
        await breaker.record_failure()
        await breaker.record_success()
        # Should be back at 0 failures, still CLOSED
        state = await breaker.get_state()
        assert state == "CLOSED"
        assert await breaker.is_call_permitted() is True

    @pytest.mark.asyncio
    async def test_force_close(self, breaker):
        for _ in range(3):
            await breaker.record_failure()
        assert await breaker.get_state() == "OPEN"
        await breaker.force_close()
        assert await breaker.get_state() == "CLOSED"

    @pytest.mark.asyncio
    async def test_diagnostics_returns_dict(self, breaker):
        await breaker.record_failure()
        diag = await breaker.get_diagnostics()
        assert isinstance(diag, dict)
        assert "failures" in diag

    @pytest.mark.asyncio
    async def test_half_open_transition_after_timeout(self, breaker):
        """OPEN → HALF_OPEN after timeout, then success → CLOSED."""
        # Trip to OPEN
        for _ in range(3):
            await breaker.record_failure()
        assert await breaker.get_state() == "OPEN"

        # Manually set opened_at in the past to simulate timeout
        await breaker._redis.hset(
            breaker._key, "opened_at", str(time.time() - 10)
        )

        # Should transition to HALF_OPEN and allow one test
        assert await breaker.is_call_permitted() is True
        state = await breaker.get_state()
        assert state == "HALF_OPEN"

        # Success in HALF_OPEN → CLOSED
        await breaker.record_success()
        assert await breaker.get_state() == "CLOSED"

    @pytest.mark.asyncio
    async def test_half_open_failure_returns_to_open(self, breaker):
        """HALF_OPEN failure → back to OPEN."""
        for _ in range(3):
            await breaker.record_failure()
        await breaker._redis.hset(
            breaker._key, "opened_at", str(time.time() - 10)
        )
        await breaker.is_call_permitted()  # → HALF_OPEN

        await breaker.record_failure()  # Test fails
        assert await breaker.get_state() == "OPEN"
