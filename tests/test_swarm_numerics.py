"""
Tests for Phase 8: Kalman Filter, VPIN, Volatility Cap.
Covers mathematical correctness and edge cases for standalone numerical components.
"""

import math
import time

import pytest

from quantioa.increments.kalman_filter import KalmanFilter1D
from quantioa.increments.vpin import VPINCalculator, _norm_cdf
from quantioa.engine.volatility_cap import VolatilityCapEnforcer
from quantioa.models.types import Tick


# ── KalmanFilter1D ────────────────────────────────────────────────────────────


class TestKalmanFilter:
    """Core Kalman filter mathematical guarantees."""

    def test_cold_start_returns_first_measurement(self):
        kf = KalmanFilter1D()
        assert kf.update(42.0) == 42.0

    def test_smoothing_dampens_noise(self):
        kf = KalmanFilter1D(process_noise=1e-4, measurement_noise=1e-2)
        kf.update(100.0)
        # Sudden spike — smoothed output should NOT jump to 200
        smoothed = kf.update(200.0)
        assert 100.0 < smoothed < 200.0

    def test_convergence_toward_constant(self):
        kf = KalmanFilter1D()
        kf.update(0.0)
        values = [kf.update(100.0) for _ in range(50)]
        # Should monotonically approach 100
        assert values[-1] > values[0]
        assert values[-1] > 95.0  # Closely converged after 50 steps

    def test_reset_clears_state(self):
        kf = KalmanFilter1D()
        kf.update(50.0)
        kf.update(60.0)
        kf.reset()
        # After reset, next update should cold-start again
        assert kf.update(999.0) == 999.0

    def test_kalman_gain_property(self):
        kf = KalmanFilter1D()
        assert kf.kalman_gain == 0.0  # Not initialised
        kf.update(10.0)
        gain = kf.kalman_gain
        assert 0.0 < gain <= 1.0

    def test_kalman_gain_decreases_with_measurements(self):
        """As more measurements arrive, the filter trusts its model more."""
        kf = KalmanFilter1D(process_noise=1e-4, measurement_noise=1e-2)
        kf.update(10.0)
        gains = [kf.kalman_gain]
        for _ in range(20):
            kf.update(10.0)
            gains.append(kf.kalman_gain)
        # Gain should generally decrease (more certainty = less correction)
        assert gains[-1] < gains[0]

    def test_high_process_noise_tracks_quickly(self):
        fast = KalmanFilter1D(process_noise=1.0, measurement_noise=1e-4)
        fast.update(0.0)
        v = fast.update(100.0)
        # Should nearly track the measurement
        assert v > 90.0

    def test_high_measurement_noise_smooths_heavily(self):
        slow = KalmanFilter1D(process_noise=1e-6, measurement_noise=10.0)
        slow.update(0.0)
        v = slow.update(100.0)
        # Should barely move
        assert v < 50.0

    def test_negative_values_handled(self):
        kf = KalmanFilter1D()
        kf.update(-50.0)
        v = kf.update(-100.0)
        assert v < -50.0

    def test_slots_present(self):
        """Verify __slots__ is used for memory efficiency."""
        kf = KalmanFilter1D()
        assert hasattr(kf, "__slots__")


# ── VPIN Calculator ───────────────────────────────────────────────────────────


class TestNormCDF:
    def test_symmetry(self):
        assert _norm_cdf(0.0) == pytest.approx(0.5)

    def test_positive_z(self):
        assert _norm_cdf(3.0) > 0.99

    def test_negative_z(self):
        assert _norm_cdf(-3.0) < 0.01

    def test_complementary(self):
        assert _norm_cdf(1.5) + _norm_cdf(-1.5) == pytest.approx(1.0)


class TestVPINCalculator:
    def _make_tick(self, close, volume=10_000, open_p=None):
        return Tick(
            timestamp=time.time(),
            symbol="TEST",
            open=open_p if open_p is not None else close - 0.5,
            high=close + 1.0,
            low=close - 1.0,
            close=close,
            volume=volume,
        )

    def test_no_vpin_before_bucket_fills(self):
        calc = VPINCalculator(
            bucket_count=10, estimated_daily_volume=1_000_000
        )
        # One tick of 10k vol against bucket size of 100k → no VPIN yet
        result = calc.update(self._make_tick(100.0, volume=10_000))
        assert result is None

    def test_vpin_returned_on_bucket_completion(self):
        calc = VPINCalculator(
            bucket_count=10, estimated_daily_volume=100_000
        )
        # Bucket size = 10,000. Feed 11 ticks of 1,000 each → complete 1 bucket
        result = None
        for i in range(12):
            r = calc.update(self._make_tick(100.0 + i * 0.1, volume=1_000))
            if r is not None:
                result = r
        assert result is not None
        assert 0.0 <= result <= 1.0

    def test_vpin_bounded_zero_one(self):
        calc = VPINCalculator(
            bucket_count=5, estimated_daily_volume=50_000
        )
        results = []
        for i in range(200):
            r = calc.update(self._make_tick(100.0 + i * 0.5, volume=5_000))
            if r is not None:
                results.append(r)
        for v in results:
            assert 0.0 <= v <= 1.0

    def test_latest_vpin_property(self):
        calc = VPINCalculator(
            bucket_count=5, estimated_daily_volume=50_000
        )
        assert calc.latest_vpin is None
        for i in range(100):
            calc.update(self._make_tick(100.0 + i * 0.1, volume=5_000))
        assert calc.latest_vpin is not None

    def test_is_toxic_property(self):
        calc = VPINCalculator(
            bucket_count=5, estimated_daily_volume=50_000
        )
        assert calc.is_toxic is False  # No data yet

    def test_reset_session_clears_state(self):
        calc = VPINCalculator(
            bucket_count=5, estimated_daily_volume=50_000
        )
        for i in range(100):
            calc.update(self._make_tick(100.0 + i, volume=5_000))
        assert calc.latest_vpin is not None

        calc.reset_session()
        assert calc.latest_vpin is None

    def test_reset_session_with_new_volume(self):
        calc = VPINCalculator(
            bucket_count=10, estimated_daily_volume=100_000
        )
        calc.reset_session(estimated_daily_volume=200_000)
        assert calc._bucket_size == 20_000


# ── VolatilityCapEnforcer ─────────────────────────────────────────────────────


class TestVolatilityCapEnforcer:
    def test_low_atr_returns_low_cap(self):
        cap = VolatilityCapEnforcer()
        assert cap._compute_cap(0.0) == 10

    def test_high_atr_returns_high_cap(self):
        cap = VolatilityCapEnforcer()
        assert cap._compute_cap(3.0) == 50

    def test_mid_atr_interpolated(self):
        cap = VolatilityCapEnforcer()
        mid_cap = cap._compute_cap(1.5)
        assert 10 < mid_cap < 50

    def test_is_allowed_under_cap(self):
        cap = VolatilityCapEnforcer()
        assert cap.is_allowed("RELIANCE", 0.0) is True

    def test_is_allowed_after_cap_reached(self):
        cap = VolatilityCapEnforcer()
        for _ in range(10):
            cap.record_trade("RELIANCE")
        # Low ATR cap = 10, should be blocked now
        assert cap.is_allowed("RELIANCE", 0.0) is False

    def test_remaining_trades(self):
        cap = VolatilityCapEnforcer()
        assert cap.remaining_trades("TCS", 0.0) == 10
        cap.record_trade("TCS")
        assert cap.remaining_trades("TCS", 0.0) == 9

    def test_daily_summary(self):
        cap = VolatilityCapEnforcer()
        cap.record_trade("RELIANCE")
        cap.record_trade("RELIANCE")
        cap.record_trade("TCS")
        summary = cap.daily_summary()
        assert summary["RELIANCE"] == 2
        assert summary["TCS"] == 1

    def test_independent_symbol_counts(self):
        cap = VolatilityCapEnforcer()
        for _ in range(10):
            cap.record_trade("RELIANCE")
        assert cap.is_allowed("RELIANCE", 0.0) is False
        assert cap.is_allowed("TCS", 0.0) is True

    def test_negative_atr_returns_low_cap(self):
        cap = VolatilityCapEnforcer()
        assert cap._compute_cap(-1.0) == 10
