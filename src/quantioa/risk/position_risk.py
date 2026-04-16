"""
Position-level risk management — ATR-based trailing stops.

Each open position gets a trailing stop that adjusts with ATR.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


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


class PositionRiskManager:
    """Manages ATR-based trailing stops for all open positions.

    For LONG: stop = highest_price - atr * multiplier
    For SHORT: stop = lowest_price + atr * multiplier
    """

    def __init__(self, atr_multiplier: float = 2.0) -> None:
        self._atr_multiplier = atr_multiplier
        self._stops: dict[str, StopLevel] = {}

    def register_position(
        self,
        symbol: str,
        side: str,
        entry_price: float,
        atr: float,
        custom_stop_price: float | None = None,
        custom_target_price: float | None = None,
        natr: float = 0.0,
    ) -> StopLevel:
        """Register a new position and set initial stop with Volatility Matrix native logic."""
        # Baseline volatility mapping fallback
        if natr > 0.20:
            base_multiplier = 3.0    # CRISIS
        elif natr > 0.15:
            base_multiplier = 2.5    # ELEVATED
        else:
            base_multiplier = 2.0    # CALM (Lower than the generic 3.5, enforces precision)

        if custom_stop_price is not None:
            stop = custom_stop_price
            sl_dist = abs(entry_price - custom_stop_price)
            eff_mult = (sl_dist / atr) if atr > 0 else base_multiplier
        else:
            if side == "LONG":
                stop = entry_price - atr * base_multiplier
            else:
                stop = entry_price + atr * base_multiplier
            eff_mult = base_multiplier

        sl = StopLevel(
            symbol=symbol,
            side=side,
            entry_price=entry_price,
            stop_price=round(stop, 2),
            entry_atr=atr,                  # freeze the ATR used for trailing
            target_price=round(custom_target_price, 2) if custom_target_price else None,
            atr_multiplier=eff_mult,
            highest_since_entry=entry_price,
            lowest_since_entry=entry_price,
        )
        self._stops[symbol] = sl
        logger.info("Stop set for %s %s: ₹%.2f (Target: %s)", side, symbol, stop, custom_target_price)
        return sl

    def update(self, symbol: str, current_price: float, atr: float) -> bool:
        """Update trailing stop. Returns True if stop or target is hit."""
        sl = self._stops.get(symbol)
        if not sl:
            return False

        if sl.side == "LONG":
            if sl.target_price and current_price >= sl.target_price:
                return True
            sl.highest_since_entry = max(sl.highest_since_entry, current_price)
            # Use entry_atr (frozen) for trailing — prevents stop collapse when
            # current ATR shrinks after entry (e.g. market calms after a spike)
            trail_atr = sl.entry_atr if sl.entry_atr > 0 else atr
            new_stop = sl.highest_since_entry - trail_atr * sl.atr_multiplier
            sl.stop_price = max(sl.stop_price, round(new_stop, 2))  # only trail up
            return current_price <= sl.stop_price
        else:
            if sl.target_price and current_price <= sl.target_price:
                return True
            sl.lowest_since_entry = min(sl.lowest_since_entry, current_price)
            trail_atr = sl.entry_atr if sl.entry_atr > 0 else atr
            new_stop = sl.lowest_since_entry + trail_atr * sl.atr_multiplier
            sl.stop_price = min(sl.stop_price, round(new_stop, 2))  # only trail down
            return current_price >= sl.stop_price

    def remove(self, symbol: str) -> None:
        self._stops.pop(symbol, None)

    def get_stop(self, symbol: str) -> float | None:
        sl = self._stops.get(symbol)
        return sl.stop_price if sl else None
