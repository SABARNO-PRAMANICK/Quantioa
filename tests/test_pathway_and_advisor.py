"""Tests for Volume-Adaptive PathwayForecaster and AI AdvisorManager."""

from __future__ import annotations

import time
import pytest

from quantioa.engine.pathway_forecaster import (
    DEFAULT_REFRESH_SECONDS,
    PathwayForecaster,
    select_pathway_count,
)
from quantioa.engine.advisor_mode import (
    AdvisorManager,
    AdvisorProposal,
    ExecutionMode,
)


def _make_candles(n: int = 30, base_price: float = 100.0, trend: float = 0.0, vol: float = 100.0, last_vol: float | None = None):
    candles = []
    t0 = 1_700_000_000
    px = base_price
    for i in range(n):
        px = px + trend
        v = last_vol if (last_vol is not None and i >= n - 5) else vol
        candles.append({
            "time": t0 + i * 60,
            "open": px - 0.3,
            "high": px + 0.8,
            "low": px - 0.8,
            "close": px,
            "volume": v,
        })
    return candles


class TestPathwayForecaster:
    def test_volume_adaptive_pathway_count(self):
        assert select_pathway_count(0.4) == 15
        assert select_pathway_count(0.9) == 25
        assert select_pathway_count(1.3) == 35
        assert select_pathway_count(2.2) == 45

    def test_long_forecast_zones_and_pathways(self):
        candles = _make_candles(30, base_price=100.0, trend=0.4, vol=100.0, last_vol=220.0)
        fc = PathwayForecaster()
        res = fc.compute(
            symbol="BTC/USDC:USDC",
            interval="1m",
            candles=candles,
            interval_seconds=60,
            advisory_bias="LONG_ONLY",
            advisory_confidence=0.8,
        )
        assert res.direction == "LONG"
        assert res.horizon_bars == 10
        assert res.pathway_count == 45  # high RVOL -> 45 paths
        assert len(res.pathways) == 45
        assert len(res.pathways[0].points) == 11  # current + 10 future candles
        assert sum(1 for p in res.pathways if p.is_primary) == 1
        assert abs(sum(res.scenario_probs.values()) - 1.0) < 1e-6
        assert sum(res.scenario_counts.values()) == 45
        assert res.scenario_counts["up"] > res.scenario_counts["down"]
        assert res.stop_loss < res.current_price
        assert res.take_profit is not None and res.take_profit > res.current_price
        assert res.trade_zone is not None
        assert res.trade_zone.low < res.trade_zone.high
        assert res.no_trade_zone.low <= res.no_trade_zone.high
        assert res.refresh_interval_seconds == DEFAULT_REFRESH_SECONDS

    def test_short_forecast_zones(self):
        candles = _make_candles(30, base_price=100.0, trend=-0.4, vol=100.0, last_vol=50.0)
        fc = PathwayForecaster()
        res = fc.compute(
            symbol="ETH/USDC:USDC",
            interval="5m",
            candles=candles,
            interval_seconds=300,
            advisory_bias="SHORT_ONLY",
            advisory_confidence=0.75,
        )
        assert res.direction == "SHORT"
        assert res.pathway_count == 15  # low RVOL -> 15 paths
        assert res.scenario_counts["down"] > res.scenario_counts["up"]
        assert res.stop_loss > res.current_price
        assert res.take_profit is not None and res.take_profit < res.current_price
        assert res.trade_zone is not None

    def test_neutral_forecast_has_no_trade_zone(self):
        candles = _make_candles(30, base_price=100.0, trend=0.0, vol=100.0)
        fc = PathwayForecaster()
        res = fc.compute(
            symbol="SOL/USDC:USDC",
            interval="1m",
            candles=candles,
            interval_seconds=60,
            advisory_bias="NEUTRAL",
        )
        assert res.direction == "NEUTRAL"
        assert res.trade_zone is None
        assert res.take_profit is None
        assert "NO-TRADE" in res.no_trade_zone.label

    def test_12m_cache_and_force_refresh(self):
        candles = _make_candles(25, base_price=100.0, trend=0.2)
        fc = PathwayForecaster(refresh_seconds=720)
        first = fc.get_or_compute("BTC/USDC:USDC", "1m", candles, 60)
        second = fc.get_or_compute("BTC/USDC:USDC", "1m", candles, 60)
        assert first is second

        forced = fc.get_or_compute("BTC/USDC:USDC", "1m", candles, 60, force_refresh=True)
        assert forced is not first


class TestAdvisorManager:
    def _sample_proposal(self, symbol: str = "BTC/USDC:USDC") -> AdvisorProposal:
        return AdvisorProposal(
            symbol=symbol,
            side="BUY",
            direction="LONG",
            entry_price=50000.0,
            notional_usd=2500.0,
            quantity=0.05,
            stop_loss=49200.0,
            take_profit=51500.0,
            risk_reward=1.875,
            max_risk_usd=40.0,
            expected_reward_usd=75.0,
            confidence=0.78,
            kelly_fraction=0.25,
            rvol=1.4,
            pathway_count=13,
            win_probability=0.69,
            trade_zone={"low": 49800.0, "high": 50300.0, "label": "TRADE ZONE (LONG)"},
            no_trade_zone={"low": 49200.0, "high": 49800.0, "label": "NO-TRADE / CHOP"},
            reasoning="Bullish momentum with high RVOL confirmation.",
        )

    def test_defaults_to_advisor_mode_and_deduplicates(self):
        mgr = AdvisorManager()
        assert mgr.is_advisor_mode is True

        p1 = self._sample_proposal("BTC/USDC:USDC")
        p2 = self._sample_proposal("BTC/USDC:USDC")
        mgr.add_or_update_proposal(p1)
        mgr.add_or_update_proposal(p2)
        pending = mgr.get_pending()
        assert len(pending) == 1
        assert pending[0].proposal_id == p2.proposal_id

    def test_confirm_yes_and_no(self):
        mgr = AdvisorManager()
        p1 = self._sample_proposal("BTC/USDC:USDC")
        mgr.add_or_update_proposal(p1)

        approved = mgr.resolve(p1.proposal_id, approved=True)
        assert approved is not None
        assert approved.status == "APPROVED"
        assert len(mgr.get_pending()) == 0

        p2 = self._sample_proposal("ETH/USDC:USDC")
        mgr.add_or_update_proposal(p2)
        rejected = mgr.resolve(p2.proposal_id, approved=False)
        assert rejected is not None
        assert rejected.status == "REJECTED"
        assert len(mgr.get_pending()) == 0

    def test_mode_switch(self):
        mgr = AdvisorManager()
        assert mgr.set_mode("AUTO") == ExecutionMode.AUTO
        assert mgr.is_advisor_mode is False
        assert mgr.set_mode("ADVISOR") == ExecutionMode.ADVISOR
        assert mgr.is_advisor_mode is True


def test_trading_service_imports_cleanly():
    import quantioa.services.trading.main as trading_main

    assert hasattr(trading_main, "pathway_forecaster")
    assert hasattr(trading_main, "advisor_manager")
    assert hasattr(trading_main, "get_chart_forecast")
    assert hasattr(trading_main, "confirm_advisor_proposal")
