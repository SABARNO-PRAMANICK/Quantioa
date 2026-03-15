"""
Tests for Phase 8: TickBuffer — Redis write pipeline, callbacks, trimming.
Uses fakeredis for the Redis layer. All streaming indicators run for real
(pure Python, no I/O).
"""

from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from quantioa.models.types import Tick
from quantioa.services.data.tick_buffer import TickBuffer


# ── Helpers ──────────────────────────────────────────────────────────────────

def _tick(
    symbol: str = "RELIANCE",
    close: float = 2850.0,
    volume: float = 5000.0,
    ts: float | None = None,
) -> Tick:
    """Create a minimal Tick for testing."""
    return Tick(
        timestamp=ts or time.time(),
        symbol=symbol,
        open=close - 5,
        high=close + 5,
        low=close - 10,
        close=close,
        volume=volume,
    )


@pytest.fixture
def fake_redis():
    """Return a fakeredis async client, or skip if not installed."""
    try:
        import fakeredis.aioredis
        return fakeredis.aioredis.FakeRedis(decode_responses=True)
    except ImportError:
        pytest.skip("fakeredis not installed")


@pytest.fixture
def buffer():
    """Return a TickBuffer with a dummy redis_url (will be overridden)."""
    return TickBuffer(redis_url="redis://localhost:6379/0", symbols=["RELIANCE", "TCS"])


@pytest.fixture
def buffer_with_redis(buffer, fake_redis):
    """Inject fakeredis into the buffer."""
    buffer._redis = fake_redis
    return buffer


# ── In-Memory State Tests ────────────────────────────────────────────────────


class TestTickBufferInMemory:
    @pytest.mark.asyncio
    async def test_on_tick_updates_indicator_suite(self, buffer_with_redis):
        """After processing a tick, get_current_indicators should return data."""
        await buffer_with_redis._on_tick(_tick())

        snapshot = buffer_with_redis.get_current_indicators("RELIANCE")
        assert snapshot is not None
        assert hasattr(snapshot, "rsi")
        assert hasattr(snapshot, "atr")

    @pytest.mark.asyncio
    async def test_on_tick_stores_raw_tick(self, buffer_with_redis):
        t = _tick(symbol="TCS", close=3500.0)
        await buffer_with_redis._on_tick(t)

        raw = buffer_with_redis.get_current_tick("TCS")
        assert raw is not None
        assert raw.close == 3500.0

    @pytest.mark.asyncio
    async def test_auto_expand_unknown_symbol(self, buffer_with_redis):
        """Ticks for unregistered symbols should auto-create indicator suites."""
        assert "INFY" not in buffer_with_redis._suites
        await buffer_with_redis._on_tick(_tick(symbol="INFY"))
        assert "INFY" in buffer_with_redis._suites
        assert buffer_with_redis.get_current_indicators("INFY") is not None


# ── Redis Write Pipeline Tests ──────────────────────────────────────────────


class TestTickBufferRedis:
    @pytest.mark.asyncio
    async def test_on_tick_writes_to_redis(self, buffer_with_redis, fake_redis):
        """After a tick, ticks:{symbol} sorted set should have 1 member."""
        await buffer_with_redis._on_tick(_tick())

        count = await fake_redis.zcard("ticks:RELIANCE")
        assert count == 1

    @pytest.mark.asyncio
    async def test_enriched_payload_contains_all_fields(self, buffer_with_redis, fake_redis):
        """Redis member JSON should have all indicator fields."""
        await buffer_with_redis._on_tick(_tick())

        members = await fake_redis.zrange("ticks:RELIANCE", 0, -1)
        assert len(members) == 1

        data = json.loads(members[0])
        expected_keys = {
            "timestamp", "close", "open", "high", "low", "volume",
            "rsi", "macd_hist", "macd_line", "macd_signal",
            "atr", "obv", "vwap", "ema_9", "ema_21", "ema_55",
            "sma_20", "sma_50", "ofi", "atr_pct",
        }
        for key in expected_keys:
            assert key in data, f"Missing key: {key}"

    @pytest.mark.asyncio
    async def test_on_tick_updates_volatility_rank(self, buffer_with_redis, fake_redis):
        """volatility_rank sorted set should have the symbol after tick."""
        # Need to produce non-zero ATR — feed multiple ticks with varied prices
        for i in range(60):
            await buffer_with_redis._on_tick(
                _tick(close=2850.0 + (i % 10) * 5, ts=time.time() + i)
            )

        score = await fake_redis.zscore("volatility_rank", "RELIANCE")
        # Score may be 0 if ATR hasn't warmed up, but the key should exist
        assert score is not None

    @pytest.mark.asyncio
    async def test_get_top_volatile_symbols(self, buffer_with_redis, fake_redis):
        """Should return symbols sorted by ATR% descending."""
        await fake_redis.zadd("volatility_rank", {"RELIANCE": 2.5, "TCS": 1.8, "INFY": 3.1})

        top = await buffer_with_redis.get_top_volatile_symbols(n=2)
        assert top == ["INFY", "RELIANCE"]

    @pytest.mark.asyncio
    async def test_get_indicator_snapshot_lookback(self, buffer_with_redis, fake_redis):
        """Only ticks within the lookback window should be returned."""
        now = time.time()
        # Write a recent tick and an old tick
        await buffer_with_redis._on_tick(_tick(ts=now, close=2850))
        await buffer_with_redis._on_tick(_tick(ts=now - 7200, close=2800))  # 2h ago

        result = await buffer_with_redis.get_indicator_snapshot("RELIANCE", lookback_minutes=30)
        # Only the recent tick should be in the result
        assert len(result) == 1
        assert result[0]["close"] == 2850


# ── Callback Tests ──────────────────────────────────────────────────────────


class TestTickBufferCallbacks:
    @pytest.mark.asyncio
    async def test_callback_fired_on_tick(self, buffer_with_redis):
        """Registered async callback should be called with tick data."""
        received = []

        async def _cb(tick, snapshot, ofi, vpin, regime):
            received.append((tick.symbol, snapshot, ofi))

        buffer_with_redis.register_post_tick_callback(_cb)
        await buffer_with_redis._on_tick(_tick())

        assert len(received) == 1
        assert received[0][0] == "RELIANCE"

    @pytest.mark.asyncio
    async def test_callback_error_does_not_crash(self, buffer_with_redis):
        """A failing callback should be logged, not crash the buffer."""
        async def _bad_cb(*args):
            raise ValueError("boom")

        buffer_with_redis.register_post_tick_callback(_bad_cb)

        # Should not raise
        await buffer_with_redis._on_tick(_tick())

        # Verify the buffer is still functional
        snapshot = buffer_with_redis.get_current_indicators("RELIANCE")
        assert snapshot is not None


# ── Lifecycle Tests ─────────────────────────────────────────────────────────


class TestTickBufferLifecycle:
    @pytest.mark.asyncio
    async def test_start_registers_callback(self):
        """start() should register _on_tick on the WS client."""
        buf = TickBuffer(redis_url="redis://localhost:6379/0", symbols=["X"])
        ws = MagicMock()
        ws.register_callback = MagicMock()

        # Patch Redis connection so it doesn't actually connect
        import fakeredis.aioredis
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                "redis.asyncio.from_url",
                lambda *a, **kw: fakeredis.aioredis.FakeRedis(decode_responses=True),
            )
            await buf.start(ws)

        ws.register_callback.assert_called_once_with(buf._on_tick)

    @pytest.mark.asyncio
    async def test_stop_closes_redis(self, buffer_with_redis, fake_redis):
        """stop() should close the Redis connection."""
        await buffer_with_redis.stop()
        assert buffer_with_redis._redis is None

    def test_ready_symbols_empty_before_warmup(self, buffer):
        """No symbols should be ready before processing 55 ticks."""
        assert buffer.ready_symbols == []
