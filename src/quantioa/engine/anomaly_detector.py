"""
Phase 8 — Statistical Anomaly Detector (Layer 1: Zero-Token Signal Filtering).

Replaces the LNN/Mamba placeholder with a CPU-only, production-ready,
6-channel composite scoring engine. Runs on every tick via a post-tick
callback registered on the TickBuffer. When the composite anomaly score
exceeds the configured threshold, it enqueues a high-priority DeepDiveTask
for the swarm worker pool — interrupting the regular 2-minute heartbeat
cycle with an urgent analysis request.

Six anomaly channels (each normalised to [0, 1]):

    Channel 1 — Volume Spike     (weight 25%)
      EWMA Z-score of tick volume. Volume precedes price — institutional
      block orders create volume surges 100-500ms before a price move.

    Channel 2 — Price Velocity   (weight 20%)
      Rate of price change Z-score (30-tick window). Detects flash crashes
      and breakouts before lagging indicators like RSI/MACD can react.

    Channel 3 — Indicator Divergence  (weight 15%)
      Disagreement score across RSI, MACD, EMA cross, and OBV. Maximum
      disagreement (2 BUY + 2 SELL) = score 1.0. Precedes violent moves.

    Channel 4 — Regime Transition (weight 15%)
      Volatility regime shift detection using VolatilityRegimeDetector's
      is_transitioning and regime_stability. Captures structural market
      character changes (earnings, regulatory, macro events).

    Channel 5 — OFI Surge        (weight 15%)
      EWMA Z-score of the Kalman-smoothed OFI value. Direct measure of
      informed institutional flow entering the market.

    Channel 6 — VPIN Toxicity    (weight 10%)
      Binary-scaled VPIN. If VPIN > threshold, score = 1.0. Lower weight
      because VPIN updates less frequently (on bucket completion only).

Composite = weighted sum of channel scores. Trigger if composite ≥ threshold
AND the per-symbol cooldown has expired (prevents queue flooding).
"""

from __future__ import annotations

import asyncio
import collections
import logging
import time

from quantioa.config import settings
from quantioa.increments.inc2_volatility import RegimeResult
from quantioa.increments.kalman_filter import KalmanFilter1D
from quantioa.models.types import AnomalySnapshot, DeepDiveTask, IndicatorSnapshot, Tick

logger = logging.getLogger(__name__)

# ── Channel weights (must sum to 1.0) ────────────────────────────────────────
_WEIGHTS = {
    "volume_spike": 0.25,
    "price_velocity": 0.20,
    "indicator_divergence": 0.15,
    "regime_transition": 0.15,
    "ofi_surge": 0.15,
    "vpin_toxicity": 0.10,
}

# Normalisation denominator for Z-score channels.
# A Z-score of _Z_NORM sigma maps to a channel score of 1.0.
_Z_NORM = 4.0

# Rolling window for price velocity calculation (number of ticks)
_VELOCITY_WINDOW = 30


class _EWMATracker:
    """Exponentially-Weighted Moving Average tracker for mean and variance.

    Maintains an adaptive mean and variance in O(1) per update with no
    fixed buffer. Uses exponential decay so older observations fade
    naturally — the tracker auto-adapts when volatility regimes shift.
    """

    __slots__ = ("alpha", "mean", "var", "_initialized")

    def __init__(self, span: int = 100) -> None:
        self.alpha = 2.0 / (span + 1)
        self.mean: float = 0.0
        self.var: float = 0.0
        self._initialized: bool = False

    def update(self, value: float) -> float:
        """Update the tracker and return the Z-score of ``value``.

        Returns 0.0 on the first call (no reference distribution yet).
        """
        if not self._initialized:
            self.mean = value
            self.var = 0.0
            self._initialized = True
            return 0.0

        # EWMA mean update
        diff = value - self.mean
        self.mean = self.alpha * value + (1.0 - self.alpha) * self.mean

        # EWMA variance update (using the old mean diff for unbiasedness)
        self.var = self.alpha * diff ** 2 + (1.0 - self.alpha) * self.var

        std = self.var ** 0.5
        return diff / std if std > 1e-10 else 0.0

    def reset(self) -> None:
        self.mean = 0.0
        self.var = 0.0
        self._initialized = False


class _PerSymbolState:
    """All mutable state for a single symbol's anomaly tracking."""

    __slots__ = (
        "volume_ewma",
        "velocity_ewma",
        "ofi_ewma",
        "ofi_kalman",
        "price_window",
        "prev_obv",
        "last_triggered_at",
    )

    def __init__(self) -> None:
        self.volume_ewma = _EWMATracker(span=100)
        self.velocity_ewma = _EWMATracker(span=100)
        self.ofi_ewma = _EWMATracker(span=100)
        self.ofi_kalman = KalmanFilter1D(process_noise=1e-4, measurement_noise=1e-2)
        self.price_window: collections.deque[float] = collections.deque(
            maxlen=_VELOCITY_WINDOW
        )
        self.prev_obv: float = 0.0
        self.last_triggered_at: float = 0.0


class AnomalyDetector:
    """CPU-only, stateless-per-tick anomaly detector for the swarm.

    Registered as a post-tick callback on ``TickBuffer``. On every tick,
    runs the 6-channel composite pipeline. If triggered, pushes a
    high-priority ``DeepDiveTask`` onto the orchestrator's task queue.

    Usage::

        detector = AnomalyDetector(task_queue=orchestrator.task_queue)
        tick_buffer.register_post_tick_callback(detector.on_tick)
    """

    def __init__(self, task_queue: asyncio.PriorityQueue) -> None:
        """Initialise the anomaly detector.

        Args:
            task_queue: The swarm orchestrator's priority queue. Triggered
                anomalies push ``DeepDiveTask(priority=0)`` here directly.
        """
        self._task_queue = task_queue
        self._state: dict[str, _PerSymbolState] = {}
        self._threshold = settings.anomaly_composite_trigger
        self._cooldown = settings.anomaly_cooldown_seconds

        # Counters for observability
        self._total_ticks: int = 0
        self._total_triggers: int = 0

    # ── Public callback ───────────────────────────────────────────────────

    async def on_tick(
        self,
        tick: Tick,
        snapshot: IndicatorSnapshot,
        ofi_value: float,
        vpin_value: float | None,
        regime_result: RegimeResult,
    ) -> AnomalySnapshot:
        """Process a single tick and optionally enqueue a DeepDiveTask.

        This is called by TickBuffer after every tick. It must be fast.

        Args:
            tick: The raw incoming tick.
            snapshot: Indicator snapshot from StreamingIndicatorSuite.
            ofi_value: Raw OFI from OrderFlowAnalyzer (pre-Kalman).
            vpin_value: Latest VPIN (None if no bucket has completed yet).
            regime_result: Regime classification from VolatilityRegimeDetector.

        Returns:
            AnomalySnapshot with all 6 channel scores and the composite.
        """
        self._total_ticks += 1
        symbol = tick.symbol
        state = self._get_or_create_state(symbol)

        # ── Channel 1: Volume Spike ────────────────────────────────────
        vol_z = state.volume_ewma.update(tick.volume)
        ch1 = self._normalize_z(vol_z)

        # ── Channel 2: Price Velocity ──────────────────────────────────
        state.price_window.append(tick.close)
        if len(state.price_window) == _VELOCITY_WINDOW:
            oldest = state.price_window[0]
            velocity = (tick.close - oldest) / oldest if oldest > 1e-10 else 0.0
        else:
            velocity = 0.0
        vel_z = state.velocity_ewma.update(velocity)
        ch2 = self._normalize_z(vel_z)

        # ── Channel 3: Indicator Divergence ────────────────────────────
        ch3 = self._compute_indicator_divergence(snapshot, state)
        # Update OBV reference for next tick
        state.prev_obv = snapshot.obv or 0.0

        # ── Channel 4: Regime Transition ──────────────────────────────
        ch4 = self._compute_regime_score(regime_result)

        # ── Channel 5: OFI Surge (Kalman-smoothed) ────────────────────
        smoothed_ofi = state.ofi_kalman.update(ofi_value)
        ofi_z = state.ofi_ewma.update(smoothed_ofi)
        ch5 = self._normalize_z(ofi_z)

        # ── Channel 6: VPIN Toxicity ───────────────────────────────────
        ch6 = self._compute_vpin_score(vpin_value)

        # ── Composite weighted sum ─────────────────────────────────────
        composite = (
            _WEIGHTS["volume_spike"] * ch1
            + _WEIGHTS["price_velocity"] * ch2
            + _WEIGHTS["indicator_divergence"] * ch3
            + _WEIGHTS["regime_transition"] * ch4
            + _WEIGHTS["ofi_surge"] * ch5
            + _WEIGHTS["vpin_toxicity"] * ch6
        )

        # ── Trigger logic ──────────────────────────────────────────────
        now = time.time()
        cooldown_ok = (now - state.last_triggered_at) >= self._cooldown
        triggered = composite >= self._threshold and cooldown_ok

        if triggered:
            state.last_triggered_at = now
            self._total_triggers += 1
            task = DeepDiveTask(
                symbol=symbol,
                source="anomaly",
                priority=0,  # Urgent — jumps ahead of heartbeat tasks
            )
            await self._task_queue.put((task.priority, task))
            logger.info(
                "AnomalyDetector: %s triggered (score=%.3f) | "
                "vol=%.2f price=%.2f div=%.2f regime=%.2f ofi=%.2f vpin=%.2f",
                symbol, composite, ch1, ch2, ch3, ch4, ch5, ch6,
            )

        return AnomalySnapshot(
            symbol=symbol,
            composite_score=round(composite, 4),
            volume_spike_score=round(ch1, 4),
            price_velocity_score=round(ch2, 4),
            indicator_divergence_score=round(ch3, 4),
            regime_transition_score=round(ch4, 4),
            ofi_surge_score=round(ch5, 4),
            vpin_toxicity_score=round(ch6, 4),
            triggered=triggered,
        )

    # ── Channel implementations ───────────────────────────────────────────

    @staticmethod
    def _normalize_z(z: float) -> float:
        """Map a Z-score to a [0, 1] channel score.

        Z = ±4σ → score = 1.0
        Z = 0   → score = 0.0
        """
        return min(abs(z) / _Z_NORM, 1.0)

    @staticmethod
    def _compute_indicator_divergence(
        snapshot: IndicatorSnapshot,
        state: _PerSymbolState,
    ) -> float:
        """Score indicator disagreement in [0, 1].

        Assigns a directional vote to each indicator:
            RSI < 30 → +1 (bullish),  RSI > 70 → -1 (bearish), else 0
            MACD histogram > 0 → +1, else -1
            EMA9 > EMA21 → +1, else -1
            OBV rising → +1, else -1

        Disagreement = 1 - |sum(votes)| / len(votes)
        Maximum (2 vs 2) → 1.0, Full agreement (4-0) → 0.0.
        """
        signals: list[int] = []

        # RSI momentum
        rsi = snapshot.rsi or 50.0
        if rsi < 30:
            signals.append(1)
        elif rsi > 70:
            signals.append(-1)
        else:
            signals.append(0)

        # MACD direction
        macd_hist = snapshot.macd_hist or 0.0
        signals.append(1 if macd_hist > 0 else -1)

        # EMA crossover trend
        ema_9 = snapshot.ema_9 or 0.0
        ema_21 = snapshot.ema_21 or 0.0
        if ema_9 and ema_21:
            signals.append(1 if ema_9 > ema_21 else -1)

        # OBV flow direction
        obv = snapshot.obv or 0.0
        if state.prev_obv != 0.0:
            signals.append(1 if obv > state.prev_obv else -1)

        non_zero = [s for s in signals if s != 0]
        if len(non_zero) < 2:
            return 0.0

        agreement = abs(sum(non_zero)) / len(non_zero)
        return 1.0 - agreement  # 0 = full agreement, 1 = maximum conflict

    @staticmethod
    def _compute_regime_score(regime_result: RegimeResult) -> float:
        """Score regime instability in [0, 1].

        Score = 1 - regime_stability when transitioning, 0 otherwise.
        A highly unstable regime (stability → 0) yields maximum score.
        """
        if not regime_result.is_transitioning:
            return 0.0
        stability = max(0.0, min(regime_result.regime_stability, 1.0))
        return 1.0 - stability

    @staticmethod
    def _compute_vpin_score(vpin_value: float | None) -> float:
        """Score VPIN toxicity in [0, 1].

        Below threshold: score scales linearly from 0 → 1 as VPIN → threshold.
        At or above threshold: score = 1.0 (hard cap).
        None (no bucket yet): score = 0.0.
        """
        if vpin_value is None:
            return 0.0
        threshold = settings.vpin_toxicity_threshold
        if vpin_value >= threshold:
            return 1.0
        return vpin_value / threshold if threshold > 0 else 0.0

    # ── State management ──────────────────────────────────────────────────

    def _get_or_create_state(self, symbol: str) -> _PerSymbolState:
        if symbol not in self._state:
            self._state[symbol] = _PerSymbolState()
            logger.debug("AnomalyDetector: initialised state for %s", symbol)
        return self._state[symbol]

    # ── Observability ─────────────────────────────────────────────────────

    @property
    def trigger_rate(self) -> float:
        """Fraction of ticks that triggered an anomaly (diagnostic)."""
        if self._total_ticks == 0:
            return 0.0
        return self._total_triggers / self._total_ticks

    def stats(self) -> dict:
        """Return runtime statistics for logging and monitoring."""
        return {
            "total_ticks": self._total_ticks,
            "total_triggers": self._total_triggers,
            "trigger_rate_pct": round(self.trigger_rate * 100, 3),
            "symbols_tracked": len(self._state),
            "threshold": self._threshold,
            "cooldown_seconds": self._cooldown,
        }
