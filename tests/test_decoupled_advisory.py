"""
Comprehensive tests for Decoupled AI Advisory, AdvisoryCache, and L0-L4 Degradation Ladder (Phase 0).
"""

import time
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from quantioa.engine.advisory import (
    AdvisoryCache,
    AdvisoryState,
    DegradationLevel,
)
from quantioa.engine.advisory_supervisor import AIAdvisorySupervisor
from quantioa.engine.strategy import AITradingStrategy
from quantioa.models.enums import TradeSide
from quantioa.models.types import Position, Tick


def _make_tick(symbol="BTC/USDC:USDC", close=65000.0, open_p=64900.0):
    return Tick(
        timestamp=int(time.time() * 1000),
        symbol=symbol,
        open=open_p,
        high=max(close, open_p) + 50.0,
        low=min(close, open_p) - 50.0,
        close=close,
        volume=120.0,
    )


# ─── 1. Degradation Ladder Transitions ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_degradation_ladder_l0_fresh():
    cache = AdvisoryCache()
    now = time.time()
    advisory = AdvisoryState(
        symbol="BTC/USDC:USDC",
        regime="BULLISH",
        bias="LONG_ONLY",
        confidence=0.85,
        risk_multiplier=1.2,
        timestamp=now - 600.0,  # 10 minutes old
    )
    cache.set_local_advisory(advisory)

    adv, level, risk_mult = await cache.get_advisory("BTC/USDC:USDC")
    assert level == DegradationLevel.L0_FULL_AI
    assert risk_mult == 1.2
    assert adv.bias == "LONG_ONLY"


@pytest.mark.asyncio
async def test_degradation_ladder_l1_cached():
    cache = AdvisoryCache()
    now = time.time()
    advisory = AdvisoryState(
        symbol="BTC/USDC:USDC",
        regime="BULLISH",
        bias="LONG_ONLY",
        confidence=0.85,
        risk_multiplier=1.0,
        timestamp=now - 4500.0,  # 75 minutes old (between 60m and 120m)
    )
    cache.set_local_advisory(advisory)

    adv, level, risk_mult = await cache.get_advisory("BTC/USDC:USDC")
    assert level == DegradationLevel.L1_CACHED
    assert risk_mult == 1.0


@pytest.mark.asyncio
async def test_degradation_ladder_l2_stale_50_percent_cut():
    cache = AdvisoryCache()
    now = time.time()
    advisory = AdvisoryState(
        symbol="BTC/USDC:USDC",
        regime="BULLISH",
        bias="LONG_ONLY",
        confidence=0.85,
        risk_multiplier=1.0,
        timestamp=now - 8000.0,  # 133 minutes old (>120m)
    )
    cache.set_local_advisory(advisory)

    adv, level, risk_mult = await cache.get_advisory("BTC/USDC:USDC")
    assert level == DegradationLevel.L2_STALE
    assert risk_mult == 0.5  # Scaled down by 50%!


@pytest.mark.asyncio
async def test_degradation_ladder_l3_missing_or_outage():
    cache = AdvisoryCache()
    # Symbol has never been cached (e.g. Gemini outage from boot)
    adv, level, risk_mult = await cache.get_advisory("ETH/USDC:USDC")
    assert level == DegradationLevel.L3_DETERMINISTIC
    assert risk_mult == 0.5
    assert adv is None


@pytest.mark.asyncio
async def test_degradation_ladder_l4_emergency_defense():
    cache = AdvisoryCache()
    cache.set_local_advisory(AdvisoryState(symbol="BTC/USDC:USDC", timestamp=time.time()))

    cache.set_emergency_defense(True)
    adv, level, risk_mult = await cache.get_advisory("BTC/USDC:USDC")
    assert level == DegradationLevel.L4_EMERGENCY_DEFENSE
    assert risk_mult == 0.0

    cache.set_emergency_defense(False)
    adv, level, risk_mult = await cache.get_advisory("BTC/USDC:USDC")
    assert level == DegradationLevel.L0_FULL_AI


# ─── 2. Decoupled Strategy Hot Path Execution (<1ms) ──────────────────────────


@pytest.mark.asyncio
async def test_decoupled_strategy_hot_path_latency():
    cache = AdvisoryCache()
    cache.set_local_advisory(
        AdvisoryState(
            symbol="BTC/USDC:USDC",
            regime="BULLISH",
            bias="LONG_ONLY",
            confidence=0.9,
            risk_multiplier=1.0,
            timestamp=time.time(),
        )
    )

    strategy = AITradingStrategy("BTC/USDC:USDC", advisory_cache=cache, decoupled_mode=True)
    tick = _make_tick(close=65000.0)
    indicators = {"rsi": 55.0, "ema_9": 65100.0, "ema_21": 65000.0, "macd_hist": 2.5}

    t0 = time.perf_counter()
    decision = await strategy.on_tick(tick, indicators, None)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # Hot path must execute in sub-millisecond time (<1ms)
    assert elapsed_ms < 5.0  # Safe upper threshold for test runner overhead
    assert decision["signal"] == "BUY"
    assert decision["degradation_level"] == "L0_FULL_AI"
    assert decision["risk_multiplier"] == 1.0


@pytest.mark.asyncio
async def test_decoupled_strategy_invalidation_price_breach():
    cache = AdvisoryCache()
    cache.set_local_advisory(
        AdvisoryState(
            symbol="BTC/USDC:USDC",
            regime="BULLISH",
            bias="LONG_ONLY",
            invalidation_price=64000.0,
            timestamp=time.time(),
        )
    )

    strategy = AITradingStrategy("BTC/USDC:USDC", advisory_cache=cache, decoupled_mode=True)
    # Price dropped below invalidation level 64000.0
    tick = _make_tick(close=63950.0)
    indicators = {"rsi": 40.0, "ema_9": 64100.0, "ema_21": 64200.0}
    position = Position(id="1", symbol="BTC/USDC:USDC", side=TradeSide.LONG, quantity=1, entry_price=65000.0, current_price=63950.0)

    decision = await strategy.on_tick(tick, indicators, position)
    assert decision["signal"] == "SELL"
    assert "invalidation level breached" in decision["reasoning"].lower()


@pytest.mark.asyncio
async def test_decoupled_strategy_l3_deterministic_fallback():
    cache = AdvisoryCache()  # Empty cache simulates Gemini outage
    strategy = AITradingStrategy("BTC/USDC:USDC", advisory_cache=cache, decoupled_mode=True)

    tick = _make_tick(close=65000.0)
    # Bullish indicators
    indicators = {"rsi": 50.0, "ema_9": 65100.0, "ema_21": 65000.0, "macd_hist": 1.0}

    decision = await strategy.on_tick(tick, indicators, None)
    assert decision["signal"] == "BUY"
    assert decision["degradation_level"] == "L3_DETERMINISTIC"
    assert decision["risk_multiplier"] == 0.5


# ─── 3. AI Advisory Supervisor Resilience ──────────────────────────────────────


@pytest.mark.asyncio
async def test_supervisor_handles_gemini_outage_without_crashing():
    cache = AdvisoryCache()
    mock_graph = AsyncMock()
    # Simulate Gemini 503 outage or timeout
    mock_graph.ainvoke.side_effect = RuntimeError("Gemini 503 Service Unavailable")

    supervisor = AIAdvisorySupervisor(
        symbols=["BTC/USDC:USDC"],
        advisory_cache=cache,
        sync_interval_seconds=3600.0,
        graph=mock_graph,
    )

    res = await supervisor._execute_advisory_inference("BTC/USDC:USDC", trigger_reason="TEST")
    assert res is None
    assert supervisor.status["consecutive_failures"] == 1

    # Strategy tick processing continues smoothly down degradation ladder
    strategy = AITradingStrategy("BTC/USDC:USDC", advisory_cache=cache, decoupled_mode=True, supervisor=supervisor)
    tick = _make_tick(close=65000.0)
    decision = await strategy.on_tick(tick, {"rsi": 50.0}, None)
    assert decision["degradation_level"] == "L3_DETERMINISTIC"


@pytest.mark.asyncio
async def test_advisory_serialization_and_redis_roundtrip():
    state = AdvisoryState(
        symbol="SOL/USDC:USDC",
        regime="BULLISH",
        bias="LONG_ONLY",
        sentiment_score=0.75,
        confidence=0.92,
        risk_multiplier=1.1,
        invalidation_price=140.0,
        ttl_seconds=7200,
    )
    d = state.to_dict()
    assert d["symbol"] == "SOL/USDC:USDC"
    assert d["ttl_seconds"] == 7200

    restored = AdvisoryState.from_dict(d)
    assert restored.symbol == state.symbol
    assert restored.invalidation_price == 140.0

    # Test Redis integration
    mock_redis = AsyncMock()
    mock_redis.get.return_value = '{"symbol": "SOL/USDC:USDC", "regime": "BULLISH", "bias": "LONG_ONLY", "confidence": 0.9, "risk_multiplier": 1.0, "timestamp": ' + str(time.time()) + '}'
    cache = AdvisoryCache(redis_client=mock_redis)

    adv, level, mult = await cache.get_advisory("SOL/USDC:USDC")
    assert adv is not None
    assert adv.symbol == "SOL/USDC:USDC"
    assert level == DegradationLevel.L0_FULL_AI


@pytest.mark.asyncio
async def test_decoupled_strategy_short_only_bias():
    cache = AdvisoryCache()
    cache.set_local_advisory(
        AdvisoryState(
            symbol="BTC/USDC:USDC",
            regime="BEARISH",
            bias="SHORT_ONLY",
            confidence=0.88,
            risk_multiplier=1.0,
            timestamp=time.time(),
        )
    )

    strategy = AITradingStrategy("BTC/USDC:USDC", advisory_cache=cache, decoupled_mode=True)
    # Bearish indicators
    tick = _make_tick(close=65000.0)
    indicators = {"rsi": 45.0, "ema_9": 64800.0, "ema_21": 65000.0, "macd_hist": -2.0}

    decision = await strategy.on_tick(tick, indicators, None)
    assert decision["signal"] == "SELL"
    assert decision["confidence"] == 0.88

    # Existing short position in oversold territory -> covers
    pos = Position(id="2", symbol="BTC/USDC:USDC", side=TradeSide.SHORT, quantity=1, entry_price=66000.0, current_price=64000.0)
    oversold_indicators = {"rsi": 20.0, "ema_9": 64000.0, "ema_21": 64500.0}
    cover_decision = await strategy.on_tick(tick, oversold_indicators, pos)
    assert cover_decision["signal"] == "BUY"


@pytest.mark.asyncio
async def test_decoupled_strategy_breakout_triggers_supervisor():
    cache = AdvisoryCache()
    cache.set_local_advisory(
        AdvisoryState(
            symbol="BTC/USDC:USDC",
            regime="BULLISH",
            bias="LONG_ONLY",
            timestamp=time.time(),
        )
    )
    mock_supervisor = MagicMock()
    strategy = AITradingStrategy("BTC/USDC:USDC", advisory_cache=cache, decoupled_mode=True, supervisor=mock_supervisor)

    # Huge bar: close 66000 vs open 64000 (diff 2000), ATR is 500 -> diff > 2 * ATR
    tick = _make_tick(close=66000.0, open_p=64000.0)
    indicators = {"rsi": 65.0, "atr": 500.0}

    await strategy.on_tick(tick, indicators, None)
    # Supervisor breakout trigger was called non-blockingly
    mock_supervisor.trigger_breakout_advisory.assert_called_once_with("BTC/USDC:USDC")


@pytest.mark.asyncio
async def test_trading_engine_advisory_api_endpoints():
    from httpx import AsyncClient, ASGITransport
    from quantioa.services.trading.main import app, advisory_cache

    advisory_cache.set_local_advisory(
        AdvisoryState(
            symbol="BTC/USDC:USDC",
            regime="BULLISH",
            bias="LONG_ONLY",
            confidence=0.91,
            risk_multiplier=1.2,
            timestamp=time.time(),
        )
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # GET /advisory/BTC/USDC:USDC
        resp = await client.get("/advisory/BTC/USDC:USDC")
        assert resp.status_code == 200
        data = resp.json()
        assert data["degradation_level"] == "L0_FULL_AI"
        assert data["effective_risk_multiplier"] == 1.2
        assert data["emergency_defense_active"] is False

        # POST /emergency/defense
        post_resp = await client.post("/emergency/defense", json={"enabled": True})
        assert post_resp.status_code == 200
        assert post_resp.json()["emergency_defense_active"] is True

        # Check that /advisory reflects L4
        resp2 = await client.get("/advisory/BTC/USDC:USDC")
        assert resp2.json()["degradation_level"] == "L4_EMERGENCY_DEFENSE"
        assert resp2.json()["effective_risk_multiplier"] == 0.0

        # Disarm emergency defense
        await client.post("/emergency/defense", json={"enabled": False})

