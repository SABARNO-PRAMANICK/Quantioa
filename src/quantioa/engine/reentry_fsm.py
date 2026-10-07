"""
Symmetric Non-Blocking Re-Entry Finite State Machine (FSM).

Governs re-entry execution following a trailing stop exit during persistent macro trends.
Eliminates position starvation and execution deadlock symmetrically for LONG and SHORT.

Operational States:
1. IDLE: Neutral state, waiting for primary trend signal.
2. IN_POSITION: Currently holding a live trade.
3. PULLBACK_WAIT: Waiting for price to retrace by beta * ATR towards support/resistance.
4. TREND_CONTINUATION_SEARCH: Fail-safe search monitoring Donchian channel breakouts (N=20).
5. LOCKED_OUT_COOLDOWN: Cooldown state during regime reversal or post-loss pause.
"""

from __future__ import annotations

import collections
import enum
import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


class FSMState(str, enum.Enum):
    IDLE = "IDLE"
    IN_POSITION = "IN_POSITION"
    PULLBACK_WAIT = "PULLBACK_WAIT"
    TREND_CONTINUATION_SEARCH = "TREND_CONTINUATION_SEARCH"
    LOCKED_OUT_COOLDOWN = "LOCKED_OUT_COOLDOWN"


@dataclass
class ReEntryDecision:
    action: str  # "RE_ENTER", "WAIT", "NONE"
    direction: str  # "BUY", "SELL", ""
    reason: str = ""


def _norm_dir(d: str) -> str:
    if d in ("BUY", "LONG"):
        return "BUY"
    if d in ("SELL", "SHORT"):
        return "SELL"
    return d


class ReEntryStateMachine:
    """Non-blocking symmetric re-entry state machine."""

    def __init__(
        self,
        beta_pullback: float = 0.80,
        max_wait_ticks: int = 30,
        donchian_period: int = 20,
    ) -> None:
        self.beta = beta_pullback
        self.max_wait_ticks = max_wait_ticks
        self.donchian_period = donchian_period

        self.state = FSMState.IDLE
        self.trend_direction: str = ""  # "BUY" or "SELL"
        self.exit_price: float = 0.0
        self.trigger_price: float = 0.0
        self.wait_ticks: int = 0
        self.cooldown_ticks: int = 0

        self.donchian_highs: collections.deque[float] = collections.deque(maxlen=donchian_period)
        self.donchian_lows: collections.deque[float] = collections.deque(maxlen=donchian_period)

    def on_position_opened(self, direction: str) -> None:
        """Called when an order is executed."""
        self.state = FSMState.IN_POSITION
        self.trend_direction = _norm_dir(direction)
        self.wait_ticks = 0
        self.cooldown_ticks = 0

    def on_position_closed(
        self,
        exit_price: float,
        atr: float,
        direction: str,
        cooldown_ticks: int = 0,
    ) -> None:
        """Called when a position is closed."""
        self.exit_price = exit_price
        direction = _norm_dir(direction)
        self.trend_direction = direction
        self.wait_ticks = 0
        self.cooldown_ticks = cooldown_ticks

        eff_atr = max(atr, exit_price * 0.003)

        if direction == "BUY":
            self.trigger_price = exit_price - self.beta * eff_atr
        else:  # SELL / SHORT
            self.trigger_price = exit_price + self.beta * eff_atr

        if cooldown_ticks > 0:
            self.state = FSMState.LOCKED_OUT_COOLDOWN
        else:
            self.state = FSMState.PULLBACK_WAIT
            logger.info(
                "🔄 ReEntry FSM [PULLBACK_WAIT]: Exit=$%.2f, Direction=%s, Trigger=$%.2f (beta=%.2f, ATR=%.2f)",
                exit_price, direction, self.trigger_price, self.beta, eff_atr,
            )

    def update(
        self,
        current_price: float,
        high: float,
        low: float,
        vwap: float,
        macro_regime: str = "NEUTRAL",
    ) -> ReEntryDecision:
        """Process incoming tick and evaluate state transitions."""
        self.donchian_highs.append(high)
        self.donchian_lows.append(low)

        # ── State: LOCKED_OUT_COOLDOWN ──
        if self.state == FSMState.LOCKED_OUT_COOLDOWN:
            self.cooldown_ticks -= 1
            if self.cooldown_ticks <= 0:
                if self.trend_direction:
                    self.state = FSMState.PULLBACK_WAIT
                    self.wait_ticks = 0
                    logger.info("🔄 ReEntry FSM: Cooldown expired. Beginning PULLBACK_WAIT for %s @ $%.2f", self.trend_direction, self.trigger_price)
                    return ReEntryDecision("WAIT", "", f"Cooldown ended — scanning for {self.trend_direction} pullback re-entry")
                else:
                    self.state = FSMState.IDLE
            return ReEntryDecision("WAIT", "", f"Cooldown active ({self.cooldown_ticks} ticks remaining)")

        # ── State: IN_POSITION or IDLE ──
        if self.state in (FSMState.IN_POSITION, FSMState.IDLE):
            return ReEntryDecision("NONE", "")

        # Check for Regime Reversal (Cancels re-entry if macro trend flips opposite)
        if (self.trend_direction == "BUY" and macro_regime == "BEARISH") or (
            self.trend_direction == "SELL" and macro_regime == "BULLISH"
        ):
            logger.info("⚠️ ReEntry FSM: Macro regime inverted to %s. Canceling re-entry wait.", macro_regime)
            self.state = FSMState.IDLE
            self.trend_direction = ""
            return ReEntryDecision("NONE", "", "Macro regime inverted")

        # ── State: PULLBACK_WAIT ──
        if self.state == FSMState.PULLBACK_WAIT:
            self.wait_ticks += 1

            # Check Symmetric Pullback Hit Guard
            if self.trend_direction == "BUY":
                pullback_hit = current_price <= self.trigger_price and (vwap <= 0 or current_price > vwap * 0.995)
            else:  # SELL / SHORT
                pullback_hit = current_price >= self.trigger_price and (vwap <= 0 or current_price < vwap * 1.005)

            if pullback_hit:
                logger.info(
                    "🎯 ReEntry FSM: Pullback confirmed for %s @ $%.2f (Trigger=$%.2f, VWAP=$%.2f)",
                    self.trend_direction, current_price, self.trigger_price, vwap,
                )
                dir_to_exec = self.trend_direction
                self.state = FSMState.IDLE
                return ReEntryDecision("RE_ENTER", dir_to_exec, "Pullback target achieved")

            # Check Fail-Safe Timeout Transition to TREND_CONTINUATION_SEARCH
            if self.wait_ticks >= self.max_wait_ticks:
                logger.info(
                    "⏳ ReEntry FSM: Pullback timed out (%d ticks). Transitioning to TREND_CONTINUATION_SEARCH.",
                    self.wait_ticks,
                )
                self.state = FSMState.TREND_CONTINUATION_SEARCH

            return ReEntryDecision(
                "WAIT", "",
                f"Waiting for pullback to ${self.trigger_price:,.2f} ({self.wait_ticks}/{self.max_wait_ticks} ticks)"
            )

        # ── State: TREND_CONTINUATION_SEARCH ──
        if self.state == FSMState.TREND_CONTINUATION_SEARCH:
            if len(self.donchian_highs) >= min(5, self.donchian_period):
                # Donchian channel of prior bars
                prior_highs = list(self.donchian_highs)[:-1] if len(self.donchian_highs) > 1 else list(self.donchian_highs)
                prior_lows = list(self.donchian_lows)[:-1] if len(self.donchian_lows) > 1 else list(self.donchian_lows)
                
                if self.trend_direction == "BUY":
                    upper_bound = max(prior_highs)
                    if current_price >= upper_bound or high >= upper_bound:
                        logger.info(
                            "🚀 ReEntry FSM: Donchian breakout (Price $%.2f >= Upper $%.2f). Forcing trend re-entry!",
                            current_price, upper_bound,
                        )
                        dir_to_exec = self.trend_direction
                        self.state = FSMState.IDLE
                        return ReEntryDecision("RE_ENTER", dir_to_exec, "Donchian channel upside breakout")
                else:  # SELL / SHORT
                    lower_bound = min(prior_lows)
                    if current_price <= lower_bound or low <= lower_bound:
                        logger.info(
                            "🚀 ReEntry FSM: Donchian breakdown (Price $%.2f <= Lower $%.2f). Forcing trend re-entry!",
                            current_price, lower_bound,
                        )
                        dir_to_exec = self.trend_direction
                        self.state = FSMState.IDLE
                        return ReEntryDecision("RE_ENTER", dir_to_exec, "Donchian channel downside breakdown")

            return ReEntryDecision("WAIT", "", "Monitoring Donchian continuation breakout")

        return ReEntryDecision("NONE", "")

    def reset(self) -> None:
        """Reset state machine to IDLE."""
        self.state = FSMState.IDLE
        self.trend_direction = ""
        self.wait_ticks = 0
        self.cooldown_ticks = 0
