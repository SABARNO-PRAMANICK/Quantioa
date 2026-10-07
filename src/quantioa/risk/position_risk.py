"""
Position-level risk management — Parabolic Chandelier Trailing Stops & Breakeven Ratchet.

Key design decisions:
  - Breakeven Ratchet: Snaps stop to entry + friction when MFE >= 1.5 * ATR.
  - Parabolic Chandelier Trailing: K(MFE) contracts from K_max (3.5) to K_min (1.2)
    as trend expands: K(MFE) = K_min + (K_max - K_min) * exp(-lambda * ATR / MFE).
  - Anti-Wick Filtering: Suppresses low-volume scam-wicks (< 1.8 * avg_volume)
    unless confirmed across consecutive ticks.
  - ATR Floor: Minimum stop distance of 0.3% of entry price to absorb microstructural noise.
"""

from __future__ import annotations

import collections
import logging
import math
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# Minimum stop distance as a fraction of entry price.
# 0.025 = 2.5% — prevents premature noise churn on crypto perp candles.
_MIN_STOP_DISTANCE_PCT = 0.025


@dataclass
class StopLevel:
    """Tracks stop-loss and chandelier exit for a single position."""

    symbol: str
    side: str  # "LONG" or "SHORT"
    entry_price: float
    stop_price: float
    entry_atr: float = 0.0          # ATR at the time of entry — used for trailing
    target_price: float | None = None
    atr_multiplier: float = 2.0
    highest_since_entry: float = 0.0
    lowest_since_entry: float = float("inf")
    min_stop_distance_pct: float = 0.025

    # ── Parabolic Chandelier & Breakeven Ratchet ──
    breakeven_triggered: bool = False
    theta_be: float = 3.0           # MFE >= 3.0 * ATR triggers breakeven stop
    friction_pct: float = 0.0012    # Round-trip friction (taker fee + spread + slippage)
    k_max: float = 3.5              # Initial wide ATR multiplier during early expansion
    k_min: float = 2.0              # Mature trend multiplier (gives breathing room for macro swings)
    decay_lambda: float = 0.35      # Exponential decay rate for dynamic multiplier
    lookback_n: int = 15            # Lookback window for Chandelier extreme prices
    recent_highs: collections.deque[float] = field(default_factory=lambda: collections.deque(maxlen=15))
    recent_lows: collections.deque[float] = field(default_factory=lambda: collections.deque(maxlen=15))
    breach_count: int = 0           # Consecutive ticks breaching stop (anti-scam-wick)


class PositionRiskManager:
    """Manages Parabolic Chandelier Trailing Stops & Breakeven Ratchet.

    Features:
    1. Breakeven Ratchet:
       When MFE >= theta_be * ATR, locks in entry price adjusted for round-trip friction.
    2. Dynamic Parabolic Chandelier Trailing:
       ATR multiplier contracts dynamically from K_max (3.5) to K_min (2.0) as MFE expands:
       K(MFE) = K_min + (K_max - K_min) * exp(-lambda * (MFE / ATR)).
    3. Anti-Wick Filtering:
       Suppresses low-volume single-tick scam wicks unless confirmed over consecutive ticks.
    4. Minimum Stop Distance:
       Protects trades from premature stop-outs by ensuring stop distance is at least
       min_stop_distance_pct (e.g. 2.5%) of entry price.
    """

    def __init__(self, atr_multiplier: float = 2.5) -> None:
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
        is_extreme_bull: bool = False,
        min_stop_distance_pct: float | None = None,
    ) -> StopLevel:
        """Register a new position and set initial parabolic chandelier stop."""
        min_pct = min_stop_distance_pct if min_stop_distance_pct is not None else _MIN_STOP_DISTANCE_PCT
        min_distance = entry_price * min_pct

        # Baseline volatility mapping for initial K_max
        if natr > 0.20:
            k_max = 4.0
        elif natr > 0.15:
            k_max = 3.5
        else:
            k_max = 3.0

        if is_extreme_bull and side == "LONG":
            k_max = max(k_max, 4.0)

        if custom_stop_price is not None:
            if side == "LONG":
                stop = min(custom_stop_price, entry_price - min_distance)
            else:
                stop = max(custom_stop_price, entry_price + min_distance)
            eff_mult = (abs(entry_price - stop) / atr) if atr > 0 else k_max
        else:
            stop_dist = max(atr * k_max, min_distance)
            if side == "LONG":
                stop = entry_price - stop_dist
            else:
                stop = entry_price + stop_dist
            eff_mult = k_max

        sl = StopLevel(
            symbol=symbol,
            side=side,
            entry_price=entry_price,
            stop_price=round(stop, 2),
            entry_atr=atr,
            target_price=round(custom_target_price, 2) if custom_target_price else None,
            atr_multiplier=eff_mult,
            highest_since_entry=entry_price,
            lowest_since_entry=entry_price,
            min_stop_distance_pct=min_pct,
            k_max=k_max,
        )
        sl.recent_highs.append(entry_price)
        sl.recent_lows.append(entry_price)
        self._stops[symbol] = sl

        stop_dist = abs(entry_price - stop)
        stop_pct = stop_dist / entry_price * 100 if entry_price > 0 else 0
        logger.info(
            "🛡️ Parabolic Stop set for %s %s: $%.2f (dist=%.2f / %.2f%%) | K_max=%.1f",
            side, symbol, stop, stop_dist, stop_pct, k_max,
        )
        return sl

    def update(
        self,
        symbol: str,
        current_price: float,
        atr: float,
        high: float | None = None,
        low: float | None = None,
        volume: float = 0.0,
        avg_volume: float = 0.0,
    ) -> bool:
        """Update trailing stop using dynamic parabolic chandelier and breakeven ratchet.

        Returns True if stop or target is hit.
        """
        sl = self._stops.get(symbol)
        if not sl:
            return False

        h_val = high if high is not None else current_price
        l_val = low if low is not None else current_price
        sl.recent_highs.append(h_val)
        sl.recent_lows.append(l_val)

        effective_atr = max(sl.entry_atr, atr) if sl.entry_atr > 0 else atr
        min_dist = sl.entry_price * sl.min_stop_distance_pct

        if sl.side == "LONG":
            if sl.target_price and current_price >= sl.target_price:
                return True

            sl.highest_since_entry = max(sl.highest_since_entry, h_val)
            mfe = max(0.0, sl.highest_since_entry - sl.entry_price)

            # ── 1. Breakeven Ratchet ──
            # Requires MFE >= min_dist * 0.8 (~2.0% profit) and market price >= be_stop + 0.5 * min_dist.
            # This guarantees the position has achieved true structural expansion and has ample breathing room,
            # eliminating micro-scalp stop outs on 1-minute candle noise.
            min_be_profit = max(sl.theta_be * effective_atr, min_dist * 0.8)
            be_stop = sl.entry_price * (1.0 + sl.friction_pct)
            if (
                mfe >= min_be_profit
                and not sl.breakeven_triggered
                and current_price >= be_stop + 0.5 * min_dist
            ):
                sl.breakeven_triggered = True
                sl.stop_price = max(sl.stop_price, round(be_stop, 2))
                logger.info(
                    "🔒 Breakeven Ratchet activated for LONG %s @ $%.2f (MFE=$%.2f >= $%.2f, Price=$%.2f)",
                    symbol, sl.stop_price, mfe, min_be_profit, current_price,
                )

            # ── 2. Parabolic Chandelier Trailing Multiplier (Activates only when in profit) ──
            if mfe >= 1.5 * effective_atr and effective_atr > 0:
                k_mfe = sl.k_min + (sl.k_max - sl.k_min) * math.exp(-sl.decay_lambda * (mfe / effective_atr))
                chandelier_high = max(sl.recent_highs) if sl.recent_highs else sl.highest_since_entry
                trail_dist = max(effective_atr * k_mfe, min_dist)
                new_stop = chandelier_high - trail_dist
                sl.stop_price = max(sl.stop_price, round(new_stop, 2))

            # ── 3. Stop Breach & Anti-Wick Filtering ──
            if current_price <= sl.stop_price:
                is_scam_wick = (
                    (avg_volume > 0 and volume < 1.8 * avg_volume)
                    or (sl.stop_price - current_price) < 0.25 * effective_atr
                )
                if is_scam_wick and sl.breach_count < 2:
                    sl.breach_count += 1
                    logger.debug("🛡️ Scam wick absorbed on %s (breach %d/2, vol=%.1f)", symbol, sl.breach_count, volume)
                    return False
                return True
            else:
                sl.breach_count = 0
                return False

        else:  # SHORT
            if sl.target_price and current_price <= sl.target_price:
                return True

            sl.lowest_since_entry = min(sl.lowest_since_entry, l_val)
            mfe = max(0.0, sl.entry_price - sl.lowest_since_entry)

            # ── 1. Breakeven Ratchet ──
            # Symmetrical for SHORT: requires MFE >= min_dist * 0.8 and price <= be_stop - 0.5 * min_dist.
            min_be_profit = max(sl.theta_be * effective_atr, min_dist * 0.8)
            be_stop = sl.entry_price * (1.0 - sl.friction_pct)
            if (
                mfe >= min_be_profit
                and not sl.breakeven_triggered
                and current_price <= be_stop - 0.5 * min_dist
            ):
                sl.breakeven_triggered = True
                sl.stop_price = min(sl.stop_price, round(be_stop, 2))
                logger.info(
                    "🔒 Breakeven Ratchet activated for SHORT %s @ $%.2f (MFE=$%.2f >= $%.2f, Price=$%.2f)",
                    symbol, sl.stop_price, mfe, min_be_profit, current_price,
                )

            # ── 2. Parabolic Chandelier Trailing Multiplier (Activates only when in profit) ──
            if mfe >= 1.5 * effective_atr and effective_atr > 0:
                k_mfe = sl.k_min + (sl.k_max - sl.k_min) * math.exp(-sl.decay_lambda * (mfe / effective_atr))
                chandelier_low = min(sl.recent_lows) if sl.recent_lows else sl.lowest_since_entry
                trail_dist = max(effective_atr * k_mfe, min_dist)
                new_stop = chandelier_low + trail_dist
                sl.stop_price = min(sl.stop_price, round(new_stop, 2))

            # ── 3. Stop Breach & Anti-Wick Filtering ──
            if current_price >= sl.stop_price:
                is_scam_wick = (
                    (avg_volume > 0 and volume < 1.8 * avg_volume)
                    or (current_price - sl.stop_price) < 0.25 * effective_atr
                )
                if is_scam_wick and sl.breach_count < 2:
                    sl.breach_count += 1
                    logger.debug("🛡️ Scam wick absorbed on %s (breach %d/2, vol=%.1f)", symbol, sl.breach_count, volume)
                    return False
                return True
            else:
                sl.breach_count = 0
                return False

    def remove(self, symbol: str) -> None:
        self._stops.pop(symbol, None)

    def get_stop(self, symbol: str) -> float | None:
        sl = self._stops.get(symbol)
        return sl.stop_price if sl else None
