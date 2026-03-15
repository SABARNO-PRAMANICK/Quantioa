"""
Increment 6: VPIN — Volume-Synchronized Probability of Informed Trading.

VPIN measures the fraction of volume that is "informed" — i.e., driven by
traders who have superior short-term information about price direction. A
high VPIN value is a leading indicator of toxic order flow that precedes
flash crashes and adverse price dislocations.

Mathematical foundation:
    1. Bulk Volume Classification (BVC):
       buy_vol_τ  = Σ Vᵢ · Φ((Pᵢ - Pᵢ₋₁) / σ_ΔP)
       sell_vol_τ = total_vol_τ - buy_vol_τ

       where Φ is the standard normal CDF, and σ_ΔP is the EWMA standard
       deviation of price changes. This approximates order direction without
       requiring individual fill-level data (not available from OHLCV feeds).

    2. Volume buckets:
       Instead of calendar time, trades accumulate into fixed-volume buckets of
       size V = estimated_daily_volume / bucket_count. This "volume time"
       normalization ensures the metric is comparable across different activity
       regimes.

    3. VPIN metric (rolling window of n buckets):
       VPIN = Σ|buy_vol_τ - sell_vol_τ| / (n × V)

Constraint:
    Upstox/Zerodha WebSocket provides OHLCV candles, not individual fills.
    BVC is used to approximate buy/sell classification from close-open spread.

References:
    Easley et al., 2012 — "Flow Toxicity and Liquidity in a High-Frequency
    World", Review of Financial Studies.
"""

from __future__ import annotations

import collections
import logging
import math
import time

from quantioa.config import settings
from quantioa.models.types import Tick

logger = logging.getLogger(__name__)

# ── Standard normal CDF approximation ───────────────────────────────────────
# Uses the math.erf-based closed form: Φ(z) = (1 + erf(z/√2)) / 2
# Accurate to ~10⁻⁷ — more than sufficient for BVC classification.


def _norm_cdf(z: float) -> float:
    """Standard normal cumulative distribution function Φ(z)."""
    return (1.0 + math.erf(z / math.sqrt(2.0))) / 2.0


class VPINCalculator:
    """Computes VPIN from OHLCV candle data using Bulk Volume Classification.

    The calculator operates in volume time: ticks accumulate into buckets
    of fixed volume. VPIN is reported on bucket completion, not every tick.

    Usage::

        calc = VPINCalculator()
        for tick in ticks:
            vpin = calc.update(tick)
            if vpin is not None and vpin > 0.7:
                # Toxic flow detected — consider halting
                ...
    """

    def __init__(
        self,
        bucket_count: int | None = None,
        lookback_buckets: int | None = None,
        estimated_daily_volume: float = 1_000_000,
    ) -> None:
        """Initialise the VPIN calculator.

        Args:
            bucket_count: Number of equal-volume buckets per session.
                Defaults to ``settings.vpin_bucket_count``.
            lookback_buckets: Rolling window of buckets for VPIN calculation.
                Defaults to ``settings.vpin_lookback_buckets``.
            estimated_daily_volume: Total expected daily volume for the symbol.
                This sets the bucket size. Updated dynamically on reset.
        """
        self._n_buckets = bucket_count or settings.vpin_bucket_count
        self._lookback = lookback_buckets or settings.vpin_lookback_buckets
        self._daily_volume = estimated_daily_volume
        self._bucket_size: float = estimated_daily_volume / self._n_buckets

        # Current bucket accumulators
        self._bucket_buy: float = 0.0
        self._bucket_sell: float = 0.0
        self._bucket_vol: float = 0.0

        # Rolling window of completed bucket imbalances |buy - sell|
        self._imbalances: collections.deque[float] = collections.deque(
            maxlen=self._lookback
        )

        # EWMA for σ_ΔP (standard deviation of price changes for BVC)
        self._ewma_mean: float = 0.0
        self._ewma_var: float = 0.0
        self._ewma_alpha: float = 2.0 / (100 + 1)  # span=100
        self._price_initialized: bool = False
        self._prev_close: float | None = None

        # Latest VPIN value (None until first bucket fills)
        self._latest_vpin: float | None = None

        # Session tracking
        self._reset_date: str = ""
        self._bucket_count_today: int = 0

    # ── Public interface ───────────────────────────────────────────────────

    def update(self, tick: Tick) -> float | None:
        """Process a new OHLCV tick and return VPIN if a bucket just completed.

        Args:
            tick: Incoming OHLCV tick from the broker WebSocket.

        Returns:
            VPIN value [0, 1] if a volume bucket completed this tick,
            otherwise ``None``.
        """
        self._auto_reset()

        # Update σ_ΔP via EWMA
        self._update_price_std(tick.close)

        # BVC: classify tick volume into buy and sell fractions
        buy_vol, sell_vol = self._classify_volume(tick)

        # Accumulate into current bucket
        self._bucket_buy += buy_vol
        self._bucket_sell += sell_vol
        self._bucket_vol += tick.volume

        # Check if bucket is filled
        if self._bucket_vol >= self._bucket_size:
            return self._complete_bucket()

        return None

    @property
    def latest_vpin(self) -> float | None:
        """Most recently computed VPIN value (None before first bucket fills)."""
        return self._latest_vpin

    @property
    def is_toxic(self) -> bool:
        """True if latest VPIN exceeds the configured toxicity threshold."""
        if self._latest_vpin is None:
            return False
        return self._latest_vpin > settings.vpin_toxicity_threshold

    def reset_session(self, estimated_daily_volume: float | None = None) -> None:
        """Reset bucket state at market open for a new trading session.

        Args:
            estimated_daily_volume: Updated volume estimate for the new session.
                If None, the previous estimate is retained.
        """
        if estimated_daily_volume is not None:
            self._daily_volume = estimated_daily_volume
            self._bucket_size = self._daily_volume / self._n_buckets

        self._bucket_buy = 0.0
        self._bucket_sell = 0.0
        self._bucket_vol = 0.0
        self._imbalances.clear()
        self._latest_vpin = None
        self._bucket_count_today = 0
        self._prev_close = None
        logger.debug("VPIN: Session reset (bucket_size=%.0f)", self._bucket_size)

    # ── Private helpers ────────────────────────────────────────────────────

    def _classify_volume(self, tick: Tick) -> tuple[float, float]:
        """BVC: classify tick volume into buy/sell using normal CDF.

        buy_vol  = volume × Φ((close - open) / σ_ΔP)
        sell_vol = volume - buy_vol

        For zero price change or uninitialised σ, defaults to 50/50 split.
        """
        if not self._price_initialized or self._ewma_var < 1e-12:
            return tick.volume * 0.5, tick.volume * 0.5

        price_change = tick.close - tick.open
        sigma = math.sqrt(self._ewma_var)
        z = price_change / sigma if sigma > 1e-10 else 0.0
        buy_pct = _norm_cdf(z)
        buy_vol = tick.volume * buy_pct
        sell_vol = tick.volume * (1.0 - buy_pct)
        return buy_vol, sell_vol

    def _update_price_std(self, close: float) -> None:
        """Update the EWMA variance of price changes for BVC normalisation."""
        if self._prev_close is None:
            self._prev_close = close
            self._ewma_mean = 0.0
            self._ewma_var = 0.0
            self._price_initialized = True
            return

        delta = close - self._prev_close
        self._prev_close = close

        # EWMA update for mean and variance
        old_mean = self._ewma_mean
        self._ewma_mean = (
            self._ewma_alpha * delta + (1 - self._ewma_alpha) * self._ewma_mean
        )
        diff = delta - old_mean
        self._ewma_var = (
            self._ewma_alpha * diff ** 2 + (1 - self._ewma_alpha) * self._ewma_var
        )

    def _complete_bucket(self) -> float:
        """Finalise the current bucket and compute the new VPIN."""
        imbalance = abs(self._bucket_buy - self._bucket_sell)
        self._imbalances.append(imbalance)
        self._bucket_count_today += 1

        # Reset current bucket
        self._bucket_buy = 0.0
        self._bucket_sell = 0.0
        self._bucket_vol = 0.0

        # Compute VPIN only once we have at least one bucket
        n = len(self._imbalances)
        if n == 0 or self._bucket_size <= 0:
            return 0.0

        vpin = sum(self._imbalances) / (n * self._bucket_size)
        self._latest_vpin = min(vpin, 1.0)  # clamp to [0, 1]

        logger.debug(
            "VPIN: bucket #%d completed | VPIN=%.4f | toxic=%s",
            self._bucket_count_today,
            self._latest_vpin,
            self.is_toxic,
        )
        return self._latest_vpin

    def _auto_reset(self) -> None:
        """Auto-reset at midnight (IST) for a new trading day."""
        today = time.strftime("%Y-%m-%d")
        if today != self._reset_date:
            self._reset_date = today
            self.reset_session()
