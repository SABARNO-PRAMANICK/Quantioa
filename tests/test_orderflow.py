"""Tests for OrderFlowTracker, PathwayForecaster orderflow weighting, and dynamic subscriptions."""

from __future__ import annotations

import time
from unittest.mock import AsyncMock

import pytest

from quantioa.broker.websocket_stream import WebSocketStreamer
from quantioa.engine.orderflow import OrderFlowTracker
from quantioa.engine.pathway_forecaster import PathwayForecaster
from quantioa.models.types import OrderBookLevel


def _make_candles(n: int = 30, base_price: float = 100.0, trend: float = 0.2):
    candles = []
    t0 = 1_700_000_000
    px = base_price
    for i in range(n):
        px += trend
        candles.append(
            {
                "time": t0 + i * 60,
                "open": px - 0.2,
                "high": px + 0.6,
                "low": px - 0.6,
                "close": px,
                "volume": 100.0,
            }
        )
    return candles


class TestOrderFlowTracker:
    def test_cvd_accumulation_and_slopes(self):
        tracker = OrderFlowTracker()
        sym = "BTC/USDC:USDC"
        t0 = 1_700_000_040.0  # aligned inside a 1m bucket

        # 6 minutes of net positive buying
        for m in range(6):
            ts = t0 + m * 60.0
            tracker.on_trade(sym, price=50000.0 + m * 10, size=3.0, side="buy", ts=ts)
            tracker.on_trade(sym, price=50001.0 + m * 10, size=1.0, side="sell", ts=ts + 1.0)

        snap = tracker.get_snapshot(sym)
        assert snap["cvd_1m"] == pytest.approx(2.0)
        assert snap["cvd_total"] == pytest.approx(12.0)
        assert snap["cvd_5m_slope"] > 0.0
        assert snap["cvd_15m_slope"] > 0.0
        assert snap["buy_ratio"] == pytest.approx(0.75)
        assert len(snap["bars"]) == 6

    def test_bearish_absorption_divergence(self):
        tracker = OrderFlowTracker()
        sym = "ETH/USDC:USDC"
        t0 = 1_700_000_040.0

        # Prior 5 bars: strong buying pushes price to 3050 and CVD up to +50
        for m in range(5):
            ts = t0 + m * 60.0
            tracker.on_trade(sym, price=3000.0 + m * 12.5, size=10.0, side="buy", ts=ts)

        # Recent 5 bars: price makes higher high (3080) while aggressive selling drops CVD
        for m in range(5, 10):
            ts = t0 + m * 60.0
            tracker.on_trade(sym, price=3055.0 + (m - 5) * 6.0, size=12.0, side="sell", ts=ts)

        snap = tracker.get_snapshot(sym)
        assert snap["divergence"] == "BEARISH_ABSORPTION"

    def test_bullish_absorption_divergence(self):
        tracker = OrderFlowTracker()
        sym = "SOL/USDC:USDC"
        t0 = 1_700_000_040.0

        # Prior 5 bars: selling pushes price down to 150 and CVD to -50
        for m in range(5):
            ts = t0 + m * 60.0
            tracker.on_trade(sym, price=160.0 - m * 2.5, size=10.0, side="sell", ts=ts)

        # Recent 5 bars: price makes lower low (145) while passive/taker buying lifts CVD
        for m in range(5, 10):
            ts = t0 + m * 60.0
            tracker.on_trade(sym, price=149.0 - (m - 5) * 1.0, size=12.0, side="buy", ts=ts)

        snap = tracker.get_snapshot(sym)
        assert snap["divergence"] == "BULLISH_ABSORPTION"

    def test_l2_obi_calculation(self):
        tracker = OrderFlowTracker()
        sym = "BTC/USDC:USDC"

        bids = [(50000.0, 4.0), (49990.0, 2.0), (49980.0, 2.0), (49970.0, 1.0), (49960.0, 1.0), (49950.0, 99.0)]
        asks = [OrderBookLevel(price=50010.0, quantity=1.0), OrderBookLevel(price=50020.0, quantity=1.0)]
        # top 5 bid vol = 10.0, top 5 ask vol = 2.0 -> (10 - 2) / 12 = +0.6667
        obi = tracker.on_book(sym, bids, asks)
        assert obi == pytest.approx(8.0 / 12.0, rel=1e-4)
        assert tracker.get_snapshot(sym)["obi"] == pytest.approx(0.6667, abs=1e-3)

    def test_aggressive_sweep_detection(self):
        tracker = OrderFlowTracker()
        sym = "BTC/USDC:USDC"
        t0 = time.time() - 30.0

        # Seed 10 baseline trades of $1,000 notional each
        for i in range(10):
            ev = tracker.on_trade(sym, price=100.0, size=10.0, side="buy", ts=t0 + i * 2.0)
            assert ev is None

        # Two consecutive buy prints within < 1s totaling $5,000 (> 3x $1,000 mean)
        burst_ts = time.time()
        assert tracker.on_trade(sym, price=100.0, size=25.0, side="buy", ts=burst_ts) is None
        sweep = tracker.on_trade(sym, price=100.5, size=25.0, side="buy", ts=burst_ts + 0.25)
        assert sweep is not None
        assert sweep["side"] == "BULLISH_SWEEP"
        assert sweep["ratio"] > 3.0
        assert len(tracker.get_snapshot(sym)["recent_sweeps"]) == 1


class TestPathwayOrderFlowIntegration:
    def test_orderflow_boosts_and_absorption_shifts_probabilities(self):
        candles = _make_candles(30, base_price=100.0, trend=0.05)
        fc = PathwayForecaster()

        neutral_fc = fc.compute("BTC/USDC:USDC", "1m", candles, 60, orderflow=None)
        bullish_of = {
            "cvd_1m": 5.0,
            "cvd_5m_slope": 0.9,
            "obi": 0.7,
            "buy_ratio": 0.85,
            "divergence": None,
            "recent_sweeps": [],
        }
        bull_fc = fc.compute("BTC/USDC:USDC", "1m", candles, 60, orderflow=bullish_of)
        assert bull_fc.scenario_probs["up"] > neutral_fc.scenario_probs["up"]
        assert bull_fc.to_dict()["orderflow_summary"]["obi"] == 0.7

        abs_of = {
            "cvd_1m": -2.0,
            "cvd_5m_slope": 0.2,
            "obi": 0.1,
            "buy_ratio": 0.5,
            "divergence": "BEARISH_ABSORPTION",
            "recent_sweeps": [],
        }
        abs_fc = fc.compute("BTC/USDC:USDC", "1m", candles, 60, orderflow=abs_of)
        assert abs_fc.scenario_probs["up"] < bull_fc.scenario_probs["up"]
        assert abs_fc.scenario_probs["down"] > bull_fc.scenario_probs["down"]

    def test_sweep_triggers_forecast_roll_forward(self):
        candles = _make_candles(25, base_price=100.0, trend=0.1)
        fc = PathwayForecaster(refresh_seconds=720)
        first = fc.get_or_compute("BTC/USDC:USDC", "1m", candles, 60)
        assert first is not None

        same = fc.get_or_compute("BTC/USDC:USDC", "1m", candles, 60)
        assert same is first

        sweep_of = {
            "cvd_1m": 20.0,
            "cvd_5m_slope": 0.8,
            "obi": 0.5,
            "buy_ratio": 0.8,
            "divergence": None,
            "recent_sweeps": [{"side": "BULLISH_SWEEP", "ts": time.time() + 1.0}],
        }
        rolled = fc.get_or_compute("BTC/USDC:USDC", "1m", candles, 60, orderflow=sweep_of)
        assert rolled is not first


class TestDynamicSymbolSubscription:
    def test_lru_subscription_caps_and_pins_core(self):
        class _Ex:
            watch_tickers = AsyncMock()
            watch_order_book = AsyncMock()
            watch_trades = AsyncMock()
            fetch_order_book = AsyncMock()

        class _Adp:
            _exchange = _Ex()

        ws = WebSocketStreamer(_Adp(), max_active_symbols=5)
        ws.subscribe_symbol("ARB/USDC:USDC")
        ws.subscribe_symbol("OP/USDC:USDC")
        ws.subscribe_symbol("SUI/USDC:USDC")  # should evict ARB (oldest non-core)

        assert len(ws._symbols) == 5
        assert "BTC/USDC:USDC" in ws._symbols
        assert "ETH/USDC:USDC" in ws._symbols
        assert "SOL/USDC:USDC" in ws._symbols
        assert "ARB/USDC:USDC" not in ws._symbols
        assert "SUI/USDC:USDC" in ws._symbols
