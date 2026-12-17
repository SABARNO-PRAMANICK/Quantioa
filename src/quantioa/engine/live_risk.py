"""
Live Position Exit State Machine & Per-Currency Volatility-Adjusted Leverage.

Solves static SL/TP bleeding by combining:
1. Per-currency volatility-adjusted leverage caps & Quarter-Kelly ATR sizing.
2. Fee-adjusted breakeven lock (+0.25% MFE -> locks stop at Entry +/- 0.12%).
3. Monotonic Chandelier / ATR trailing stop (only tightens, never widens).
4. Sideways stagnation time-stop (20 min without +0.35% progress -> exit).
5. Order flow & forecast contradiction exit (absorption + OBI + pathway flip).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


# Per-currency max notional leverage caps (relative to total equity)
ASSET_LEVERAGE_CAPS: dict[str, float] = {
    "BTC/USDC:USDC": 3.0,
    "ETH/USDC:USDC": 2.0,
    "PAXG/USDC:USDC": 2.0,
    "SOL/USDC:USDC": 1.5,
}
DEFAULT_ALT_LEVERAGE_CAP = 1.25
PORTFOLIO_MAX_GROSS_LEVERAGE = 2.0


def get_asset_leverage_cap(symbol: str) -> float:
    """Return max per-symbol leverage cap based on asset liquidity & beta."""
    return ASSET_LEVERAGE_CAPS.get(symbol, DEFAULT_ALT_LEVERAGE_CAP)


def compute_volatility_sized_notional(
    symbol: str,
    equity: float,
    price: float,
    atr: float,
    current_gross_notional: float = 0.0,
    risk_per_trade_pct: float = 0.006,
    min_stop_pct: float = 0.0045,
) -> float:
    """Compute Quarter-Kelly ATR volatility-adjusted notional capped by asset & portfolio leverage."""
    if equity <= 0 or price <= 0:
        return 0.0

    atr_pct = (atr / price) if atr > 0 else 0.005
    stop_distance_pct = max(1.5 * atr_pct, min_stop_pct)
    target_risk_usd = equity * risk_per_trade_pct
    atr_notional = target_risk_usd / stop_distance_pct

    asset_cap = equity * get_asset_leverage_cap(symbol)
    remaining_gross_cap = max(0.0, equity * PORTFOLIO_MAX_GROSS_LEVERAGE - current_gross_notional)
    return round(max(0.0, min(atr_notional, asset_cap, remaining_gross_cap)), 2)


@dataclass
class TrackedPositionRisk:
    """Monotonic exit & trailing state for a single open position."""

    symbol: str
    side: str  # "LONG" | "SHORT"
    entry_price: float
    entered_at: float = field(default_factory=time.time)
    entry_atr: float = 0.0
    mfe_price: float = 0.0
    mfe_pct: float = 0.0
    breakeven_locked: bool = False
    trailing_stop_price: float | None = None

    def __post_init__(self) -> None:
        self.side = "LONG" if self.side.upper() in ("LONG", "BUY") else "SHORT"
        if self.mfe_price <= 0:
            self.mfe_price = self.entry_price


class LivePositionTracker:
    """Evaluates 4-stage exits (SL, Fee-BE, Chandelier Trail, Time-Stop, Orderflow Flip)."""

    def __init__(
        self,
        default_stop_pct: float = 0.0075,
        default_tp_pct: float = 0.025,
        be_trigger_pct: float = 0.0025,   # +0.25% MFE triggers fee-cleared breakeven
        be_lock_pct: float = 0.0012,      # locks +0.12% above/below entry (> round-trip fees)
        trail_activate_pct: float = 0.004,  # +0.40% MFE activates Chandelier trail
        stagnation_seconds: float = 1200.0,  # 20 minutes sideways timeout
        stagnation_min_move_pct: float = 0.0035,
    ) -> None:
        self.default_stop_pct = default_stop_pct
        self.default_tp_pct = default_tp_pct
        self.be_trigger_pct = be_trigger_pct
        self.be_lock_pct = be_lock_pct
        self.trail_activate_pct = trail_activate_pct
        self.stagnation_seconds = stagnation_seconds
        self.stagnation_min_move_pct = stagnation_min_move_pct
        self._positions: dict[str, TrackedPositionRisk] = {}

    def sync_position(
        self,
        symbol: str,
        side: str,
        entry_price: float,
        atr: float = 0.0,
        now: float | None = None,
    ) -> TrackedPositionRisk:
        """Register or refresh an open position; resets if side or entry flipped."""
        norm_side = "LONG" if side.upper() in ("LONG", "BUY") else "SHORT"
        existing = self._positions.get(symbol)
        if (
            existing is not None
            and existing.side == norm_side
            and abs(existing.entry_price - entry_price) / max(entry_price, 1e-9) < 1e-4
        ):
            if atr > 0 and existing.entry_atr <= 0:
                existing.entry_atr = atr
            return existing

        pos = TrackedPositionRisk(
            symbol=symbol,
            side=norm_side,
            entry_price=entry_price,
            entered_at=now if now is not None else time.time(),
            entry_atr=atr if atr > 0 else entry_price * 0.004,
            mfe_price=entry_price,
        )
        self._positions[symbol] = pos
        return pos

    def clear(self, symbol: str) -> None:
        self._positions.pop(symbol, None)

    def get_state(self, symbol: str) -> dict[str, Any] | None:
        pos = self._positions.get(symbol)
        if pos is None:
            return None
        return {
            "symbol": pos.symbol,
            "side": pos.side,
            "entry_price": pos.entry_price,
            "mfe_price": round(pos.mfe_price, 4),
            "mfe_pct": round(pos.mfe_pct * 100, 3),
            "breakeven_locked": pos.breakeven_locked,
            "trailing_stop_price": round(pos.trailing_stop_price, 4) if pos.trailing_stop_price is not None else None,
            "hold_minutes": round((time.time() - pos.entered_at) / 60.0, 1),
        }

    def evaluate(
        self,
        symbol: str,
        side: str,
        entry_price: float,
        current_price: float,
        atr: float = 0.0,
        orderflow: dict[str, Any] | None = None,
        forecast_direction: str | None = None,
        forecast_probs: dict[str, float] | None = None,
        stop_pct_override: float | None = None,
        tp_pct_override: float | None = None,
        now: float | None = None,
    ) -> str | None:
        """Evaluate exit rules on current tick; returns exit reason string or None."""
        if current_price <= 0 or entry_price <= 0:
            return None

        now_ts = now if now is not None else time.time()
        pos = self.sync_position(symbol, side, entry_price, atr=atr, now=now_ts)
        is_long = pos.side == "LONG"
        sign = 1.0 if is_long else -1.0
        move_pct = sign * (current_price - pos.entry_price) / pos.entry_price

        # Update MFE (Maximum Favorable Excursion)
        if is_long and current_price > pos.mfe_price:
            pos.mfe_price = current_price
        elif not is_long and current_price < pos.mfe_price:
            pos.mfe_price = current_price
        pos.mfe_pct = max(pos.mfe_pct, sign * (pos.mfe_price - pos.entry_price) / pos.entry_price)

        # 1. Hard Stop-Loss & Take-Profit
        stop_pct = stop_pct_override if stop_pct_override is not None else self.default_stop_pct
        tp_pct = tp_pct_override if tp_pct_override is not None else self.default_tp_pct
        if stop_pct > 0 and move_pct <= -stop_pct:
            return "STOP_LOSS"
        if tp_pct > 0 and move_pct >= tp_pct:
            return "TAKE_PROFIT"

        # 2. Fee-Adjusted Breakeven Lock
        if not pos.breakeven_locked and pos.mfe_pct >= self.be_trigger_pct:
            be_price = (
                pos.entry_price * (1.0 + self.be_lock_pct)
                if is_long
                else pos.entry_price * (1.0 - self.be_lock_pct)
            )
            pos.breakeven_locked = True
            if pos.trailing_stop_price is None:
                pos.trailing_stop_price = be_price
            elif is_long:
                pos.trailing_stop_price = max(pos.trailing_stop_price, be_price)
            else:
                pos.trailing_stop_price = min(pos.trailing_stop_price, be_price)

        # 3. Monotonic Chandelier / ATR Trailing Stop
        eff_atr = atr if atr > 0 else pos.entry_atr
        if eff_atr > 0 and pos.mfe_pct >= self.trail_activate_pct:
            mult = 0.8 if pos.mfe_pct >= 0.010 else 1.2
            trail_cand = (
                pos.mfe_price - mult * eff_atr
                if is_long
                else pos.mfe_price + mult * eff_atr
            )
            if pos.trailing_stop_price is None:
                pos.trailing_stop_price = trail_cand
            elif is_long:
                pos.trailing_stop_price = max(pos.trailing_stop_price, trail_cand)
            else:
                pos.trailing_stop_price = min(pos.trailing_stop_price, trail_cand)

        if pos.trailing_stop_price is not None:
            if (is_long and current_price <= pos.trailing_stop_price) or (
                not is_long and current_price >= pos.trailing_stop_price
            ):
                return "TRAILING_STOP" if pos.mfe_pct >= self.trail_activate_pct else "BREAKEVEN_LOCK"

        # 4. Sideways Stagnation Time-Stop
        held_sec = now_ts - pos.entered_at
        if (
            held_sec >= self.stagnation_seconds
            and abs(move_pct) < self.stagnation_min_move_pct
            and pos.mfe_pct < 0.005
        ):
            return "TIME_STOP_STAGNATION"

        # 5. Order Flow & Pathway Contradiction Exit
        if orderflow and forecast_direction:
            obi = float(orderflow.get("obi") or 0.0)
            div = orderflow.get("divergence")
            sweeps = orderflow.get("recent_sweeps") or []
            recent_bull_sweep = any(
                s.get("side") == "BULLISH_SWEEP" and (now_ts - float(s.get("ts") or 0.0)) <= 90.0
                for s in sweeps
            )
            recent_bear_sweep = any(
                s.get("side") == "BEARISH_SWEEP" and (now_ts - float(s.get("ts") or 0.0)) <= 90.0
                for s in sweeps
            )
            probs = forecast_probs or {}

            if not is_long and forecast_direction == "LONG" and float(probs.get("up", 0.0)) >= 0.48:
                if (div == "BULLISH_ABSORPTION" or recent_bull_sweep) and obi >= 0.25:
                    return "ORDERFLOW_FLIP"
            elif is_long and forecast_direction == "SHORT" and float(probs.get("down", 0.0)) >= 0.48:
                if (div == "BEARISH_ABSORPTION" or recent_bear_sweep) and obi <= -0.25:
                    return "ORDERFLOW_FLIP"

        return None
