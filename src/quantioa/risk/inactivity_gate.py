"""
Low-Volatility Regime Inactivity Gate with 6-Hour Hysteresis (Phase 4).

Eliminates whip-sawing and execution friction in low-volatility, non-trending chop regimes:
1. Regime Filter:
   - ADX < 20.0 (Absence of directional trend)
   - ATR% percentile rank < 30.0 (Compressed volatility range)
2. 6-Hour Hysteresis:
   - Entering chop instantly locks the Inactivity Gate (blocks new entries).
   - Re-opening entries requires maintaining non-chop regime continuously for >= 6 hours (21,600s).
   - Any transient chop reading during the 6-hour window immediately resets the recovery timer.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)

DEFAULT_ADX_THRESHOLD = 20.0
DEFAULT_ATR_RANK_THRESHOLD = 30.0
DEFAULT_HYSTERESIS_SECONDS = 6.0 * 3600.0  # 6 hours = 21,600s


@dataclass(frozen=True)
class GateStatus:
    """Telemetry report for the Inactivity Gate."""

    is_entry_allowed: bool
    is_chop: bool
    adx: float
    atr_rank: float
    recovery_seconds_remaining: float
    reason: str


class InactivityGate:
    """Controls order entry permissions based on volatility regimes with 6-hour hysteresis."""

    def __init__(
        self,
        adx_threshold: float = DEFAULT_ADX_THRESHOLD,
        atr_rank_threshold: float = DEFAULT_ATR_RANK_THRESHOLD,
        hysteresis_seconds: float = DEFAULT_HYSTERESIS_SECONDS,
        initial_allowed: bool = True,
    ) -> None:
        self.adx_threshold = adx_threshold
        # Support both 0-1 and 0-100 scales for percentile rank
        self.atr_rank_threshold = atr_rank_threshold if atr_rank_threshold > 1.0 else atr_rank_threshold * 100.0
        self.hysteresis_seconds = hysteresis_seconds

        self._is_entry_allowed: bool = initial_allowed
        self._chop_detected: bool = False
        self._recovery_start_time: float | None = None
        self._last_eval_time: float = 0.0

    def evaluate(
        self,
        adx: float,
        atr_rank: float,
        timestamp: float | None = None,
    ) -> GateStatus:
        """Evaluate market conditions and update gate state.

        Args:
            adx: Average Directional Index (0-100).
            atr_rank: ATR percentile rank (0-100 or 0.0-1.0).
            timestamp: Unix timestamp in seconds (defaults to current time).

        Returns:
            GateStatus detailing whether entries are allowed and recovery progress.
        """
        now = timestamp if timestamp is not None else time.time()
        self._last_eval_time = now

        # Warm-up / missing data: an ADX of 0 means the indicator has not seen
        # enough bars yet — that is NOT a chop regime.
        #
        # Fail-OPEN on purpose: we must never block trading because a metric is
        # unavailable, and a previously-locked gate must not be able to stay
        # locked forever simply because ADX never warms up.
        if adx is None or adx <= 0.0:
            self._is_entry_allowed = True
            self._chop_detected = False
            self._recovery_start_time = None
            return GateStatus(
                is_entry_allowed=True,
                is_chop=False,
                adx=0.0,
                atr_rank=0.0,
                recovery_seconds_remaining=0.0,
                reason="Indicator warm-up (ADX unavailable) — entries permitted.",
            )

        # Normalize atr_rank to 0-100
        norm_atr_rank = atr_rank * 100.0 if atr_rank <= 1.0 else atr_rank

        is_chop = (adx < self.adx_threshold) and (norm_atr_rank < self.atr_rank_threshold)
        self._chop_detected = is_chop

        if is_chop:
            # Market is in chop -> instantly close gate and reset recovery timer
            self._is_entry_allowed = False
            self._recovery_start_time = None
            reason = (
                f"Chop regime active: ADX={adx:.1f} < {self.adx_threshold}, "
                f"ATR rank={norm_atr_rank:.1f}% < {self.atr_rank_threshold}%. Entries frozen."
            )
            return GateStatus(
                is_entry_allowed=False,
                is_chop=True,
                adx=adx,
                atr_rank=norm_atr_rank,
                recovery_seconds_remaining=self.hysteresis_seconds,
                reason=reason,
            )

        # Market is NOT in chop
        if self._is_entry_allowed:
            # Already open and healthy
            return GateStatus(
                is_entry_allowed=True,
                is_chop=False,
                adx=adx,
                atr_rank=norm_atr_rank,
                recovery_seconds_remaining=0.0,
                reason="Market conditions active: Trend and volatility expand beyond chop thresholds.",
            )

        # Gate is currently locked, evaluating 6-hour hysteresis recovery
        if self._recovery_start_time is None:
            self._recovery_start_time = now
            logger.info("Inactivity Gate: Chop condition cleared. 6-hour hysteresis recovery clock started.")

        elapsed = now - self._recovery_start_time
        remaining = max(0.0, self.hysteresis_seconds - elapsed)

        if elapsed >= self.hysteresis_seconds:
            # 6 consecutive hours of healthy conditions achieved!
            self._is_entry_allowed = True
            self._recovery_start_time = None
            logger.info("Inactivity Gate: 6-hour hysteresis satisfied. Entries unlocked.")
            return GateStatus(
                is_entry_allowed=True,
                is_chop=False,
                adx=adx,
                atr_rank=norm_atr_rank,
                recovery_seconds_remaining=0.0,
                reason="6-hour hysteresis satisfied. Entries unlocked.",
            )

        # Still within the 6-hour waiting window
        reason = f"Hysteresis recovery in progress: {remaining:.0f}s remaining before unlocking."
        return GateStatus(
            is_entry_allowed=False,
            is_chop=False,
            adx=adx,
            atr_rank=norm_atr_rank,
            recovery_seconds_remaining=remaining,
            reason=reason,
        )

    def is_entry_allowed(self) -> bool:
        """Quick check whether new trade entries are currently permitted."""
        return self._is_entry_allowed
