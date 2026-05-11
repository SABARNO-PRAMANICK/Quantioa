"""
Position-level risk management — ATR-based trailing stops.

Each open position gets a trailing stop that adjusts with ATR.

Key design decisions (post-whipsaw audit):
  - ATR Floor: On sub-5-minute timeframes, raw ATR produces absurdly tight
    stops (~15 NIFTY points on 3m candles = 0.08% of price). We enforce a
    minimum stop distance of 0.4% of entry price (~80 pts on NIFTY ~20k).
  - Trailing ATR: Uses max(entry_atr, current_atr) so that the trailing
    stop never self-tightens during trending compression.
  - Close-based evaluation: Stops are only triggered when the candle CLOSE
    breaches the stop level, not on intra-bar wicks. This is standard
    institutional practice to avoid noise-induced exits.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# Minimum stop distance as a fraction of entry price.
# 0.004 = 0.4% → ~80 points on NIFTY at ₹20,000.
# This prevents 3-minute ATR noise from producing suicidal stops.
_MIN_STOP_DISTANCE_PCT = 0.004


@dataclass
class StopLevel:
    """Tracks stop-loss for a single position."""

    symbol: str
    side: str  # "LONG" or "SHORT"
    entry_price: float
    stop_price: float
    entry_atr: float = 0.0          # ATR at the time of entry — used for trailing
    target_price: float | None = None
    atr_multiplier: float = 2.0
    highest_since_entry: float = 0.0
    lowest_since_entry: float = float("inf")
    min_stop_distance_pct: float = 0.004


class PositionRiskManager:
    """Manages ATR-based trailing stops for all open positions.

    For LONG: stop = highest_price - effective_atr * multiplier
    For SHORT: stop = lowest_price + effective_atr * multiplier

    The effective ATR is always clamped to a floor of 0.4% of entry price
    to prevent sub-minute timeframe noise from producing unserviceable stops.
    """

    def __init__(self, atr_multiplier: float = 2.0) -> None:
        self._atr_multiplier = atr_multiplier
        self._stops: dict[str, StopLevel] = {}

    def _apply_atr_floor(self, atr: float, entry_price: float, multiplier: float, min_distance_pct: float = _MIN_STOP_DISTANCE_PCT) -> float:
        """Ensure the ATR-based stop distance is never smaller than the noise floor.

        Returns the effective ATR to use (may be larger than the raw ATR).
        The floor guarantees: stop_distance >= min_distance_pct of entry_price.
        """
        min_distance = entry_price * min_distance_pct
        raw_distance = atr * multiplier
        if raw_distance < min_distance:
            # Back-solve: effective_atr = min_distance / multiplier
            floored_atr = min_distance / multiplier if multiplier > 0 else atr
            logger.debug(
                "ATR floor activated: raw_atr=%.2f (dist=%.1f pts) → floored_atr=%.2f (dist=%.1f pts)",
                atr, raw_distance, floored_atr, min_distance,
            )
            return floored_atr
        return atr

    def register_position(
        self,
        symbol: str,
        side: str,
        entry_price: float,
        atr: float,
        custom_stop_price: float | None = None,
        custom_target_price: float | None = None,
        natr: float = 0.0,
        is_extreme_bull: bool = False,
    ) -> StopLevel:
        """Register a new position and set initial stop with Volatility Matrix native logic."""
        if is_extreme_bull:
            base_multiplier = 5.0    # EXTREME BULL RUN - massive wide stop
            min_pct = 0.012          # 1.2% floor (~250 pts on NIFTY) to survive extreme intraday chop
            custom_target_price = None  # Force letting profits run indefinitely
            custom_stop_price = None    # Force ignoring tight AI stops
            logger.info("EXTREME_BULL active: Forcing 5.0x ATR wide trailing stop (1.2%% floor) and disabling AI tight stops/TPs.")
        else:
            min_pct = _MIN_STOP_DISTANCE_PCT
            # Baseline volatility mapping fallback
            if natr > 0.20:
                base_multiplier = 3.0    # CRISIS
            elif natr > 0.15:
                base_multiplier = 2.5    # ELEVATED
            else:
                base_multiplier = 2.0    # CALM (Lower than the generic 3.5, enforces precision)

        if custom_stop_price is not None:
            # Respect AI-provided stop, but still enforce the floor
            min_distance = entry_price * min_pct
            sl_dist = abs(entry_price - custom_stop_price)
            if sl_dist < min_distance:
                # AI stop is too tight — widen it to the floor
                if side == "LONG":
                    stop = entry_price - min_distance
                else:
                    stop = entry_price + min_distance
                logger.info(
                    "AI stop ₹%.2f too tight (%.1f pts < floor %.1f pts). Widened to ₹%.2f",
                    custom_stop_price, sl_dist, min_distance, stop,
                )
            else:
                stop = custom_stop_price
            sl_dist_final = abs(entry_price - stop)
            eff_mult = (sl_dist_final / atr) if atr > 0 else base_multiplier
        else:
            # Apply ATR floor to ensure the stop is never inside noise
            effective_atr = self._apply_atr_floor(atr, entry_price, base_multiplier, min_pct)
            if side == "LONG":
                stop = entry_price - effective_atr * base_multiplier
            else:
                stop = entry_price + effective_atr * base_multiplier
            eff_mult = base_multiplier

        # Store the floored ATR as entry_atr so trailing inherits the floor
        effective_entry_atr = self._apply_atr_floor(atr, entry_price, eff_mult, min_pct)

        sl = StopLevel(
            symbol=symbol,
            side=side,
            entry_price=entry_price,
            stop_price=round(stop, 2),
            entry_atr=effective_entry_atr,  # freeze the FLOORED ATR for trailing
            target_price=round(custom_target_price, 2) if custom_target_price else None,
            atr_multiplier=eff_mult,
            highest_since_entry=entry_price,
            lowest_since_entry=entry_price,
            min_stop_distance_pct=min_pct,
        )
        self._stops[symbol] = sl
        stop_dist = abs(entry_price - stop)
        stop_pct = stop_dist / entry_price * 100 if entry_price > 0 else 0
        logger.info(
            "Stop set for %s %s: ₹%.2f (dist=%.1f pts / %.3f%%) (Target: %s)",
            side, symbol, stop, stop_dist, stop_pct, custom_target_price,
        )
        return sl

    def update(self, symbol: str, current_price: float, atr: float) -> bool:
        """Update trailing stop. Returns True if stop or target is hit.

        IMPORTANT: This uses close-based evaluation. The caller (TradingLoop)
        should pass the candle CLOSE price, not intra-bar highs/lows. This
        prevents noise wicks from triggering premature exits.
        """
        sl = self._stops.get(symbol)
        if not sl:
            return False

        if sl.side == "LONG":
            if sl.target_price and current_price >= sl.target_price:
                return True
            sl.highest_since_entry = max(sl.highest_since_entry, current_price)
            # Use max(entry_atr, atr) for trailing — prevents self-tightening
            # during trending compression where ATR naturally shrinks.
            # The wider ATR gives the position room to breathe through pullbacks.
            trail_atr = max(sl.entry_atr, atr) if sl.entry_atr > 0 else atr
            # Also enforce the floor on the trailing ATR
            trail_atr = self._apply_atr_floor(trail_atr, sl.entry_price, sl.atr_multiplier, sl.min_stop_distance_pct)
            new_stop = sl.highest_since_entry - trail_atr * sl.atr_multiplier
            sl.stop_price = max(sl.stop_price, round(new_stop, 2))  # only trail up
            return current_price <= sl.stop_price
        else:
            if sl.target_price and current_price <= sl.target_price:
                return True
            sl.lowest_since_entry = min(sl.lowest_since_entry, current_price)
            trail_atr = max(sl.entry_atr, atr) if sl.entry_atr > 0 else atr
            trail_atr = self._apply_atr_floor(trail_atr, sl.entry_price, sl.atr_multiplier, sl.min_stop_distance_pct)
            new_stop = sl.lowest_since_entry + trail_atr * sl.atr_multiplier
            sl.stop_price = min(sl.stop_price, round(new_stop, 2))  # only trail down
            return current_price >= sl.stop_price

    def remove(self, symbol: str) -> None:
        self._stops.pop(symbol, None)

    def get_stop(self, symbol: str) -> float | None:
        sl = self._stops.get(symbol)
        return sl.stop_price if sl else None

