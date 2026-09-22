"""
Phase 8 — Volatility Cap Enforcer.

Implements a per-symbol dynamic daily trade cap based on ATR%. High-volatility
stocks allow more trades per day (capitalising on breakout opportunities).
Low-volatility stocks are capped tightly (fewer entries, less churn).

Cap formula (linear interpolation):
    ATR%  <  low_threshold: max = vol_cap_low_atr_max_trades  (e.g., 10)
    ATR%  >= high_threshold: max = vol_cap_high_atr_max_trades (e.g., 50)
    Between them: linearly interpolated between [10, 50]

The cap is checked by the PM trade gate before execution. Resets at
midnight UTC automatically.
"""

from __future__ import annotations

import logging
import time

from quantioa.config import settings

logger = logging.getLogger(__name__)


class VolatilityCapEnforcer:
    """Deterministic daily trade cap enforcer — zero LLM calls, O(1) per check.

    Usage::

        cap = VolatilityCapEnforcer()

        # Before executing a trade:
        atr_pct = (atr / close) * 100
        if cap.is_allowed("ETH/USDC:USDC", atr_pct):
            # Execute trade
            cap.record_trade("ETH/USDC:USDC")
        else:
            logger.info("Daily cap reached for ETH/USDC:USDC")
    """

    def __init__(self) -> None:
        self._daily_counts: dict[str, int] = {}
        self._reset_date: str = ""
        self._auto_reset()

    # ── Public interface ───────────────────────────────────────────────────

    def is_allowed(self, symbol: str, atr_pct: float) -> bool:
        """Return True if another trade for ``symbol`` is within the daily cap.

        Args:
            symbol: Trading pair symbol string.
            atr_pct: Current ATR as a percentage of close price (ATR/close*100).

        Returns:
            True if a trade may proceed, False if the daily cap is exhausted.
        """
        self._auto_reset()
        cap = self._compute_cap(atr_pct)
        current = self._daily_counts.get(symbol, 0)
        allowed = current < cap
        if not allowed:
            logger.info(
                "VolatilityCap: %s reached daily cap %d (ATR%=%.2f%%)",
                symbol, cap, atr_pct,
            )
        return allowed

    def record_trade(self, symbol: str) -> None:
        """Increment the trade counter for ``symbol`` after a confirmed execution."""
        self._auto_reset()
        self._daily_counts[symbol] = self._daily_counts.get(symbol, 0) + 1
        logger.debug(
            "VolatilityCap: %s trade #%d recorded", symbol, self._daily_counts[symbol]
        )

    def remaining_trades(self, symbol: str, atr_pct: float) -> int:
        """Return how many more trades are allowed for ``symbol`` today."""
        self._auto_reset()
        cap = self._compute_cap(atr_pct)
        return max(0, cap - self._daily_counts.get(symbol, 0))

    def daily_summary(self) -> dict[str, int]:
        """Return today's trade counts per symbol (for observability)."""
        self._auto_reset()
        return dict(self._daily_counts)

    # ── Private helpers ────────────────────────────────────────────────────

    def _compute_cap(self, atr_pct: float) -> int:
        """Compute the dynamic trade cap for the given ATR%.

        Linear interpolation between low and high caps across the ATR range
        [0, vol_cap_atr_threshold_pct]:
            - Below threshold: cap = vol_cap_low_atr_max_trades
            - At/above threshold: cap = vol_cap_high_atr_max_trades
            - Between: linearly interpolated
        """
        low_cap = settings.vol_cap_low_atr_max_trades
        high_cap = settings.vol_cap_high_atr_max_trades
        threshold = settings.vol_cap_atr_threshold_pct

        if atr_pct <= 0.0:
            return low_cap
        if atr_pct >= threshold:
            return high_cap

        # Linear interpolation in (0, threshold)
        ratio = atr_pct / threshold
        return int(low_cap + ratio * (high_cap - low_cap))

    def _auto_reset(self) -> None:
        """Reset daily counts at midnight (UTC) for a new trading session."""
        today = time.strftime("%Y-%m-%d", time.gmtime())
        if today != self._reset_date:
            self._reset_date = today
            self._daily_counts.clear()
            logger.info("VolatilityCap: Daily counts reset for %s", today)
