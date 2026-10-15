"""
Unit tests for the trading engine FastAPI service.

Tests: health check, process_ticks with strategy, unknown symbol handling.
"""

import pytest
import sys
from unittest.mock import MagicMock, AsyncMock, patch

# MOCK aiokafka BEFORE importing main
mock_aiokafka = MagicMock()
mock_aiokafka.AIOKafkaConsumer = MagicMock()
sys.modules["aiokafka"] = mock_aiokafka

from fastapi.testclient import TestClient
from quantioa.services.trading.main import app, process_ticks, strategies

client = TestClient(app)


@pytest.fixture
def mock_strategy():
    strategy = AsyncMock()
    strategy.initialize = AsyncMock()
    strategy.on_tick = AsyncMock(return_value={
        "signal": "BUY",
        "confidence": 0.9,
        "reasoning": "Test reasoning",
        "sentiment_score": 0.5,
    })
    return strategy


@pytest.fixture(autouse=True)
def _clean_strategies():
    """Ensure strategies and dual-trigger gate dicts are clean before each test."""
    from quantioa.services.trading.main import last_1m_candle_ts, azte_filters, gemini_governor
    strategies.clear()
    last_1m_candle_ts.clear()
    azte_filters.clear()
    gemini_governor.reset()
    yield
    strategies.clear()
    last_1m_candle_ts.clear()
    azte_filters.clear()
    gemini_governor.reset()


# ── Health Check ─────────────────────────────────────────────────────────


def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "trading-engine"}


# ── Tick Processing & Dual-Trigger Architecture ──────────────────────────


@pytest.mark.asyncio
async def test_process_ticks_with_strategy(mock_strategy):
    """process_ticks should consume one Kafka message and call the strategy."""
    strategies["TEST_SYMBOL"] = mock_strategy

    mock_msg = MagicMock()
    mock_msg.value = {
        "symbol": "TEST_SYMBOL",
        "timestamp": 1234567890,
        "open": 100, "high": 110, "low": 90, "close": 105, "volume": 1000,
    }

    # Build a proper async iterator
    async def _aiter():
        yield mock_msg

    mock_consumer = MagicMock()
    mock_consumer.__aiter__ = lambda self: _aiter()

    with patch("quantioa.services.trading.main.kafka_consumer", mock_consumer):
        await process_ticks()

    mock_strategy.on_tick.assert_called_once()
    tick = mock_strategy.on_tick.call_args[0][0]
    assert tick.symbol == "TEST_SYMBOL"
    assert tick.close == 105


@pytest.mark.asyncio
async def test_process_ticks_no_strategy():
    """Ticks for unknown symbols should be silently ignored."""
    mock_msg = MagicMock()
    mock_msg.value = {"symbol": "UNKNOWN", "close": 100}

    async def _aiter():
        yield mock_msg

    mock_consumer = MagicMock()
    mock_consumer.__aiter__ = lambda self: _aiter()

    with patch("quantioa.services.trading.main.kafka_consumer", mock_consumer):
        await process_ticks()

    # No error — just ignored


@pytest.mark.asyncio
async def test_process_ticks_multiple_candles(mock_strategy):
    """Multiple 1m candle intervals (60s apart) should each trigger AI strategy execution."""
    strategies["SYM"] = mock_strategy

    messages = []
    for i in range(3):
        msg = MagicMock()
        msg.value = {
            "symbol": "SYM", "timestamp": 1000 + (i * 60),
            "open": 100, "high": 110, "low": 90, "close": 100 + i, "volume": 1000,
        }
        messages.append(msg)

    async def _aiter():
        for m in messages:
            yield m

    mock_consumer = MagicMock()
    mock_consumer.__aiter__ = lambda self: _aiter()

    with patch("quantioa.services.trading.main.kafka_consumer", mock_consumer):
        await process_ticks()

    assert mock_strategy.on_tick.call_count == 3


@pytest.mark.asyncio
async def test_sub_ms_ticks_filtered_by_pm_gate(mock_strategy):
    """Sub-ms ticks arriving within 60s without anomalies must NOT trigger duplicate AI executions."""
    strategies["SYM_SUB_MS"] = mock_strategy

    messages = []
    # 5 ticks arriving within 1 second with minor noise
    for i in range(5):
        msg = MagicMock()
        msg.value = {
            "symbol": "SYM_SUB_MS", "timestamp": 1000.0 + (i * 0.1),
            "open": 100, "high": 100.1, "low": 99.9, "close": 100.0 + (i * 0.01), "volume": 10,
        }
        messages.append(msg)

    async def _aiter():
        for m in messages:
            yield m

    mock_consumer = MagicMock()
    mock_consumer.__aiter__ = lambda self: _aiter()

    with patch("quantioa.services.trading.main.kafka_consumer", mock_consumer):
        await process_ticks()

    # Only the first tick triggered the 1m candle evaluation; subsequent 4 sub-ms ticks were filtered
    assert mock_strategy.on_tick.call_count == 1


@pytest.mark.asyncio
async def test_sub_ms_anomaly_interrupt_triggers_ai(mock_strategy):
    """Sub-ms ticks with a severe spread blowout (>15 bps) or AZTE shock MUST trigger an immediate AI interrupt."""
    strategies["SYM_ANOMALY"] = mock_strategy

    # Message 1: Normal tick
    msg1 = MagicMock()
    msg1.value = {
        "symbol": "SYM_ANOMALY", "timestamp": 1000.0,
        "open": 100, "high": 101, "low": 99, "close": 100.0, "volume": 50,
        "bid": 99.99, "ask": 100.01,
    }

    # Message 2: Arrives 2 seconds later (not 60s) but with a massive spread blowout (20 bps)
    msg2 = MagicMock()
    msg2.value = {
        "symbol": "SYM_ANOMALY", "timestamp": 1002.0,
        "open": 100, "high": 101, "low": 99, "close": 100.0, "volume": 50,
        "bid": 99.85, "ask": 100.10,  # spread = 0.25 on 100 = 25 bps > 15 bps threshold
    }

    messages = [msg1, msg2]

    async def _aiter():
        for m in messages:
            yield m

    mock_consumer = MagicMock()
    mock_consumer.__aiter__ = lambda self: _aiter()

    with patch("quantioa.services.trading.main.kafka_consumer", mock_consumer):
        await process_ticks()

    # Both ticks trigger: 1st by initial 1m candle, 2nd by sub-ms spread blowout anomaly interrupt
    assert mock_strategy.on_tick.call_count == 2


@pytest.mark.asyncio
async def test_sub_ms_anomaly_cooldown_and_clash_in_process_ticks(mock_strategy):
    """Verify GeminiRateGovernor in process_ticks enforces 25s cooldown and clash resolution."""
    strategies["SYM_GOV"] = mock_strategy

    # Message 0: Initial 1m candle at t=1000.0
    msg0 = MagicMock()
    msg0.value = {
        "symbol": "SYM_GOV", "timestamp": 1000.0,
        "open": 100, "high": 100.1, "low": 99.9, "close": 100.0, "volume": 10,
        "bid": 99.99, "ask": 100.01,
    }

    # Message 1: Anomaly at t=1010.0 (spread 25 bps) -> Valid early anomaly call!
    msg1 = MagicMock()
    msg1.value = {
        "symbol": "SYM_GOV", "timestamp": 1010.0,
        "open": 100, "high": 100.1, "low": 99.9, "close": 100.0, "volume": 10,
        "bid": 99.85, "ask": 100.10,
    }

    # Message 2: Anomaly at t=1015.0 (spread 25 bps) -> Gap only 5s < 25s -> Suppressed!
    msg2 = MagicMock()
    msg2.value = {
        "symbol": "SYM_GOV", "timestamp": 1015.0,
        "open": 100, "high": 100.1, "low": 99.9, "close": 100.0, "volume": 10,
        "bid": 99.85, "ask": 100.10,
    }

    # Message 3: Anomaly at t=1057.0 (spread 25 bps) -> Clashes with upcoming 1m candle -> 1m call gets valid flag!
    msg3 = MagicMock()
    msg3.value = {
        "symbol": "SYM_GOV", "timestamp": 1057.0,
        "open": 100, "high": 100.1, "low": 99.9, "close": 100.0, "volume": 10,
        "bid": 99.85, "ask": 100.10,
    }

    messages = [msg0, msg1, msg2, msg3]

    async def _aiter():
        for m in messages:
            yield m

    mock_consumer = MagicMock()
    mock_consumer.__aiter__ = lambda self: _aiter()

    with patch("quantioa.services.trading.main.kafka_consumer", mock_consumer):
        await process_ticks()

    # Calls: msg0 (initial 1m), msg1 (early anomaly), msg3 (clash promoted 1m). msg2 was suppressed!
    assert mock_strategy.on_tick.call_count == 3
