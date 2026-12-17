"""Tests for 4-stage LivePositionTracker exits and per-currency volatility-adjusted leverage."""

from __future__ import annotations

import time
import pytest

from quantioa.engine.live_risk import (
    LivePositionTracker,
    compute_volatility_sized_notional,
    get_asset_leverage_cap,
)


class TestPerCurrencyVolatilityLeverage:
    def test_asset_leverage_caps_differ_by_beta(self):
        assert get_asset_leverage_cap("BTC/USDC:USDC") == 3.0
        assert get_asset_leverage_cap("ETH/USDC:USDC") == 2.0
        assert get_asset_leverage_cap("PAXG/USDC:USDC") == 2.0
        assert get_asset_leverage_cap("SOL/USDC:USDC") == 1.5
        assert get_asset_leverage_cap("ARB/USDC:USDC") == 1.25

    def test_atr_sizing_scales_down_high_vol_assets_and_respects_gross_cap(self):
        eq = 100_000.0
        btc_notional = compute_volatility_sized_notional(
            "BTC/USDC:USDC", equity=eq, price=50_000.0, atr=150.0
        )
        sol_notional = compute_volatility_sized_notional(
            "SOL/USDC:USDC", equity=eq, price=50.0, atr=0.60
        )
        # SOL has higher % ATR -> smaller notional than BTC
        assert sol_notional < btc_notional
        assert sol_notional <= eq * 1.5

        # Gross portfolio cap (2.0x = $200k) limits remaining allocation
        capped = compute_volatility_sized_notional(
            "ETH/USDC:USDC", equity=eq, price=2000.0, atr=8.0, current_gross_notional=190_000.0
        )
        assert capped <= 10_000.0


class TestLivePositionTracker:
    def test_fee_cleared_breakeven_lock_prevents_winner_turning_loser(self):
        tracker = LivePositionTracker()
        t0 = 1_700_000_000.0
        sym = "SOL/USDC:USDC"

        # Short @ 100.0 drops to 99.70 (+0.30% > +0.25% BE trigger) -> locks stop at 99.88 (+0.12% profit)
        assert tracker.evaluate(sym, "SHORT", 100.0, 99.70, atr=0.20, now=t0) is None
        st = tracker.get_state(sym)
        assert st is not None
        assert st["breakeven_locked"] is True
        assert st["trailing_stop_price"] == pytest.approx(99.88, rel=1e-4)

        # Price bounces back above 99.88 -> exits with BREAKEVEN_LOCK (still profitable after fees!)
        exit_reason = tracker.evaluate(sym, "SHORT", 100.0, 99.90, atr=0.20, now=t0 + 30)
        assert exit_reason == "BREAKEVEN_LOCK"

    def test_monotonic_chandelier_trailing_stop(self):
        tracker = LivePositionTracker()
        t0 = 1_700_000_000.0
        sym = "BTC/USDC:USDC"

        # Long @ 100.0 rallies to 101.20 (+1.2% -> 0.8 * ATR trail)
        assert tracker.evaluate(sym, "LONG", 100.0, 100.50, atr=0.40, now=t0) is None
        assert tracker.evaluate(sym, "LONG", 100.0, 101.20, atr=0.40, now=t0 + 10) is None
        st = tracker.get_state(sym)
        # MFE 101.20 - 0.8 * 0.40 = 100.88
        assert st["trailing_stop_price"] == pytest.approx(100.88, rel=1e-4)

        # Retrace to 100.85 triggers TRAILING_STOP
        assert tracker.evaluate(sym, "LONG", 100.0, 100.85, atr=0.40, now=t0 + 20) == "TRAILING_STOP"

    def test_sideways_stagnation_time_stop(self):
        tracker = LivePositionTracker(stagnation_seconds=1200.0)
        t0 = 1_700_000_000.0
        sym = "ETH/USDC:USDC"

        assert tracker.evaluate(sym, "SHORT", 1000.0, 999.5, atr=2.0, now=t0) is None
        # Still flat after 21 minutes -> TIME_STOP_STAGNATION
        exit_reason = tracker.evaluate(sym, "SHORT", 1000.0, 999.8, atr=2.0, now=t0 + 1260.0)
        assert exit_reason == "TIME_STOP_STAGNATION"

    def test_orderflow_and_forecast_contradiction_exit(self):
        tracker = LivePositionTracker()
        t0 = time.time()
        sym = "SOL/USDC:USDC"

        assert tracker.evaluate(sym, "SHORT", 53.86, 53.95, atr=0.15, now=t0) is None
        exit_reason = tracker.evaluate(
            sym,
            "SHORT",
            53.86,
            53.96,
            atr=0.15,
            orderflow={
                "obi": 0.45,
                "divergence": "BULLISH_ABSORPTION",
                "recent_sweeps": [{"side": "BULLISH_SWEEP", "ts": t0 + 5}],
            },
            forecast_direction="LONG",
            forecast_probs={"up": 0.51, "sideways": 0.44, "down": 0.05},
            now=t0 + 10,
        )
        assert exit_reason == "ORDERFLOW_FLIP"
