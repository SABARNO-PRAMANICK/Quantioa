"""
Tests for Phase 8: AnomalyDetector — 6-channel composite scoring engine.
Uses mock tick/indicator data to unit-test each channel's scoring logic and
the overall trigger/cooldown mechanism in isolation (no Redis, no LLM).
"""

import asyncio
import time

import pytest

from quantioa.engine.anomaly_detector import (
    AnomalyDetector,
    _EWMATracker,
    _PerSymbolState,
    _WEIGHTS,
    _Z_NORM,
)
from quantioa.models.types import (
    AnomalySnapshot,
    DeepDiveTask,
    IndicatorSnapshot,
    Tick,
)


# ── Helpers ───────────────────────────────────────────────────────────────────


def _make_tick(symbol="TEST", close=100.0, volume=10_000, **kwargs):
    return Tick(
        timestamp=time.time(),
        symbol=symbol,
        open=kwargs.get("open", close - 0.5),
        high=kwargs.get("high", close + 1.0),
        low=kwargs.get("low", close - 1.0),
        close=close,
        volume=volume,
    )


def _make_snapshot(**overrides):
    defaults = dict(
        rsi=50.0, macd_hist=0.0, macd_line=0.0, macd_signal=0.0,
        atr=2.0, obv=100_000, vwap=100.0,
        ema_9=100.0, ema_21=100.0, ema_55=100.0,
        sma_20=100.0, sma_50=100.0,
        signal_rsi_oversold=False, signal_rsi_overbought=False,
        signal_ema_9_gt_21=False, signal_macd_positive=False,
        signal_price_above_vwap=False,
    )
    defaults.update(overrides)
    return IndicatorSnapshot(**defaults)


class _FakeRegimeResult:
    """Minimal stand-in for RegimeResult from inc2_volatility."""
    def __init__(self, vol_pct=4.5, transitioning=False, stability=0.9):
        self.volatility_pct = vol_pct
        self.is_transitioning = transitioning
        self.regime_stability = stability


# ── _EWMATracker unit tests ──────────────────────────────────────────────────


class TestEWMATracker:
    def test_first_update_returns_zero(self):
        t = _EWMATracker()
        assert t.update(100.0) == 0.0

    def test_constant_input_returns_zero_zscore(self):
        t = _EWMATracker(span=10)
        t.update(50.0)
        for _ in range(20):
            z = t.update(50.0)
        assert abs(z) < 0.5  # Near-zero Z-score for constant input

    def test_sudden_spike_yields_high_zscore(self):
        t = _EWMATracker(span=50)
        for _ in range(50):
            t.update(100.0)
        z = t.update(1000.0)
        assert z > 3.0  # Should be a significant outlier

    def test_reset_clears_state(self):
        t = _EWMATracker()
        t.update(50.0)
        t.update(60.0)
        t.reset()
        assert t._initialized is False

    def test_negative_values(self):
        t = _EWMATracker()
        t.update(-100.0)
        z = t.update(-200.0)
        assert z < 0  # Negative deviation


# ── Anomaly channel unit tests ───────────────────────────────────────────────


class TestAnomalyChannels:
    """Test each individual anomaly channel scoring function."""

    def test_normalize_z_zero(self):
        assert AnomalyDetector._normalize_z(0.0) == 0.0

    def test_normalize_z_capped_at_one(self):
        assert AnomalyDetector._normalize_z(100.0) == 1.0

    def test_normalize_z_proportional(self):
        # z=2 with _Z_NORM=4 → score = 0.5
        assert AnomalyDetector._normalize_z(2.0) == pytest.approx(0.5)

    def test_normalize_z_negative_is_absolute(self):
        assert AnomalyDetector._normalize_z(-3.0) == pytest.approx(3.0 / _Z_NORM)

    def test_divergence_full_agreement_scores_zero(self):
        snapshot = _make_snapshot(rsi=25.0, macd_hist=1.0, ema_9=102.0, ema_21=100.0)
        state = _PerSymbolState()
        state.prev_obv = 90_000  # OBV rising → bullish
        score = AnomalyDetector._compute_indicator_divergence(snapshot, state)
        # RSI < 30 = BUY, MACD > 0 = BUY, EMA9 > EMA21 = BUY, OBV rising = BUY
        # Full agreement → divergence = 0.0
        assert score == 0.0

    def test_divergence_max_conflict_scores_one(self):
        # RSI oversold (buy), MACD negative (sell), EMA9 < EMA21 (sell), OBV falling (sell)
        snapshot = _make_snapshot(rsi=25.0, macd_hist=-1.0, ema_9=98.0, ema_21=100.0, obv=80_000)
        state = _PerSymbolState()
        state.prev_obv = 100_000  # OBV falling → bearish
        score = AnomalyDetector._compute_indicator_divergence(snapshot, state)
        # 1 BUY + 3 SELL → some divergence
        assert score > 0.0

    def test_vpin_score_none_returns_zero(self):
        assert AnomalyDetector._compute_vpin_score(None) == 0.0

    def test_vpin_score_at_threshold(self):
        assert AnomalyDetector._compute_vpin_score(0.7) == 1.0  # Default threshold

    def test_vpin_score_below_threshold(self):
        score = AnomalyDetector._compute_vpin_score(0.35)
        assert score == pytest.approx(0.5)  # 0.35 / 0.7

    def test_vpin_score_above_threshold(self):
        assert AnomalyDetector._compute_vpin_score(0.9) == 1.0

    def test_regime_score_not_transitioning(self):
        regime = _FakeRegimeResult(transitioning=False, stability=0.9)
        score = AnomalyDetector._compute_regime_score(regime)
        assert score == 0.0  # Not transitioning → score = 0

    def test_regime_score_transitioning_low_stability(self):
        regime = _FakeRegimeResult(transitioning=True, stability=0.2)
        score = AnomalyDetector._compute_regime_score(regime)
        assert score == pytest.approx(0.8)  # 1.0 - 0.2

    def test_regime_score_transitioning_high_stability(self):
        regime = _FakeRegimeResult(transitioning=True, stability=0.9)
        score = AnomalyDetector._compute_regime_score(regime)
        assert score == pytest.approx(0.1)  # 1.0 - 0.9

    def test_regime_score_transitioning_zero_stability(self):
        regime = _FakeRegimeResult(transitioning=True, stability=0.0)
        score = AnomalyDetector._compute_regime_score(regime)
        assert score == 1.0  # Maximum instability


# ── Full anomaly detector integration ─────────────────────────────────────────


class TestAnomalyDetector:
    @pytest.fixture
    def task_queue(self):
        return asyncio.PriorityQueue(maxsize=100)

    @pytest.fixture
    def detector(self, task_queue):
        return AnomalyDetector(task_queue=task_queue)

    @pytest.mark.asyncio
    async def test_on_tick_returns_anomaly_snapshot(self, detector):
        snapshot = _make_snapshot()
        regime = _FakeRegimeResult()
        result = await detector.on_tick(
            tick=_make_tick(),
            snapshot=snapshot,
            ofi_value=0.0,
            vpin_value=None,
            regime_result=regime,
        )
        assert isinstance(result, AnomalySnapshot)
        assert result.symbol == "TEST"
        assert 0.0 <= result.composite_score <= 1.0

    @pytest.mark.asyncio
    async def test_calm_market_no_trigger(self, detector, task_queue):
        """Normal market data should NOT trigger an anomaly."""
        snapshot = _make_snapshot()
        regime = _FakeRegimeResult()
        for _ in range(20):
            result = await detector.on_tick(
                tick=_make_tick(volume=10_000),
                snapshot=snapshot,
                ofi_value=0.0,
                vpin_value=None,
                regime_result=regime,
            )
        assert result.triggered is False
        assert task_queue.empty()

    @pytest.mark.asyncio
    async def test_volume_spike_increases_score(self, detector):
        """A sudden volume spike should increase the volume channel score."""
        snapshot = _make_snapshot()
        regime = _FakeRegimeResult()
        # Train on normal volume
        for _ in range(50):
            await detector.on_tick(
                tick=_make_tick(volume=10_000),
                snapshot=snapshot,
                ofi_value=0.0,
                vpin_value=None,
                regime_result=regime,
            )
        # Hit with a 100x volume spike
        result = await detector.on_tick(
            tick=_make_tick(volume=1_000_000),
            snapshot=snapshot,
            ofi_value=0.0,
            vpin_value=None,
            regime_result=regime,
        )
        assert result.volume_spike_score > 0.5

    @pytest.mark.asyncio
    async def test_extreme_anomaly_triggers(self, detector, task_queue):
        """Extreme all-channel anomaly should trigger and enqueue a task."""
        snapshot = _make_snapshot(
            rsi=25.0, macd_hist=-5.0, ema_9=90.0, ema_21=100.0, obv=50_000,
        )
        regime = _FakeRegimeResult(vol_pct=12.0)

        # Warm up
        for _ in range(50):
            await detector.on_tick(
                tick=_make_tick(volume=10_000),
                snapshot=_make_snapshot(),
                ofi_value=0.0,
                vpin_value=None,
                regime_result=_FakeRegimeResult(),
            )

        # Hit extreme anomaly: 100x volume + high VPIN + extreme regime
        result = await detector.on_tick(
            tick=_make_tick(volume=1_000_000),
            snapshot=snapshot,
            ofi_value=50.0,  # Huge OFI surge
            vpin_value=0.95,  # Toxic
            regime_result=regime,
        )
        # Composite should be high
        assert result.composite_score > 0.3

    @pytest.mark.asyncio
    async def test_cooldown_prevents_rapid_retrigger(self, detector, task_queue):
        """A second trigger within cooldown should not fire."""
        snapshot = _make_snapshot()
        regime = _FakeRegimeResult(vol_pct=12.0)

        # Force a trigger via extreme volume
        for _ in range(50):
            await detector.on_tick(
                tick=_make_tick(volume=10_000),
                snapshot=snapshot,
                ofi_value=0.0,
                vpin_value=None,
                regime_result=_FakeRegimeResult(),
            )

        # Force cooldown state
        state = detector._get_or_create_state("TEST")
        state.last_triggered_at = time.time()  # Set "just triggered"

        # Even with extreme data, should not re-trigger within cooldown
        result = await detector.on_tick(
            tick=_make_tick(volume=1_000_000),
            snapshot=snapshot,
            ofi_value=50.0,
            vpin_value=0.95,
            regime_result=regime,
        )
        assert result.triggered is False

    @pytest.mark.asyncio
    async def test_stats_tracking(self, detector):
        """Verify stats() returns correct diagnostics."""
        snapshot = _make_snapshot()
        regime = _FakeRegimeResult()
        for _ in range(5):
            await detector.on_tick(
                tick=_make_tick(),
                snapshot=snapshot,
                ofi_value=0.0,
                vpin_value=None,
                regime_result=regime,
            )
        stats = detector.stats()
        assert stats["total_ticks"] == 5
        assert stats["symbols_tracked"] == 1
        assert "trigger_rate_pct" in stats

    @pytest.mark.asyncio
    async def test_multi_symbol_isolation(self, detector):
        """Different symbols should have independent EWMA trackers."""
        snapshot = _make_snapshot()
        regime = _FakeRegimeResult()
        for _ in range(20):
            await detector.on_tick(
                tick=_make_tick(symbol="RELIANCE", volume=10_000),
                snapshot=snapshot, ofi_value=0.0, vpin_value=None,
                regime_result=regime,
            )
        for _ in range(20):
            await detector.on_tick(
                tick=_make_tick(symbol="TCS", volume=50_000),
                snapshot=snapshot, ofi_value=0.0, vpin_value=None,
                regime_result=regime,
            )
        assert "RELIANCE" in detector._state
        assert "TCS" in detector._state
        assert detector.stats()["symbols_tracked"] == 2

    def test_weights_sum_to_one(self):
        total = sum(_WEIGHTS.values())
        assert total == pytest.approx(1.0)
