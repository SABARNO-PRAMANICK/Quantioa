"""
Unified Risk Framework — combines all risk layers into a single check.

Layers:
1. Position-level trailing stops (ATR-based)
2. Daily P&L limits
"""

from __future__ import annotations

import logging

from quantioa.risk.daily_limits import DailyLimitTracker
from quantioa.risk.position_risk import PositionRiskManager
from quantioa.backtest.strategy_config import GlobalExitGates
import datetime

logger = logging.getLogger(__name__)


class RiskFramework:
    """Orchestrates all risk layers.

    Usage:
        risk = RiskFramework(capital=100_000)
        risk.register_position("NIFTY50", "LONG", 22000, atr=150)

        # Each tick:
        stop_hit = risk.check_position("NIFTY50", current_price, atr)
        if stop_hit:
            # close position
            risk.record_trade_pnl(pnl)

        if not risk.is_trading_allowed():
            # halt new entries
    """

    def __init__(
        self,
        capital: float = 100_000.0,
        daily_loss_pct: float = 2.0,
        atr_multiplier: float = 2.0,
        global_exit_gates: GlobalExitGates | None = None,
    ) -> None:
        self.initial_capital = capital
        self.current_equity = capital
        self.peak_equity = capital
        # atr_multiplier=3.5 → stop is 3.5× entry-ATR from entry price.
        # On 3m NIFTY futures (ATR ~15-25 pts), this gives 52-87 pts breathing room
        # before stopping out — enough to survive normal bar-to-bar noise.
        self.positions = PositionRiskManager(atr_multiplier=atr_multiplier if atr_multiplier != 2.0 else 3.5)
        self.daily = DailyLimitTracker(max_loss_pct=daily_loss_pct, capital=capital)
        self.global_gates = global_exit_gates
        
        # State for exit gates
        self.circuit_breaker_active = False
        self.consecutive_losses = 0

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
    ) -> None:
        self.positions.register_position(symbol, side, entry_price, atr, custom_stop_price, custom_target_price, natr, is_extreme_bull)

    def check_position(
        self,
        symbol: str,
        current_price: float,
        atr: float,
        current_time: datetime.datetime | None = None
    ) -> bool:
        """Returns True if stop is hit OR global gates trigger."""
        position_stop_hit = self.positions.update(symbol, current_price, atr)
        if position_stop_hit:
            return True
            
        if self.global_gates:
            return self.check_global_gates(current_time)
            
        return False

    def check_global_gates(self, current_time: datetime.datetime | None = None) -> bool:
        """Evaluate platform-level circuit breakers defined in JSON Config."""
        if not self.global_gates:
            return False
            
        # 1. Trailing Equity Stop
        if self.global_gates.trailing_equity_stop_pct:
            dd_pct = (self.peak_equity - self.current_equity) / self.peak_equity * 100
            if dd_pct >= self.global_gates.trailing_equity_stop_pct:
                logger.warning(f"CIRCUIT BREAKER: Trailing Equity Stop Hit ({dd_pct:.2f}%)")
                self.circuit_breaker_active = True
                return True
                
        # 2. Time-Based Exit
        if current_time and self.global_gates.time_based_exit:
            if current_time.time() >= self.global_gates.time_based_exit:
                return True
                
        # 3. Max Consecutive Losses
        if self.global_gates.max_consecutive_losses:
            if self.consecutive_losses >= self.global_gates.max_consecutive_losses:
                logger.warning(f"CIRCUIT BREAKER: Max Consecutive Losses ({self.consecutive_losses})")
                self.circuit_breaker_active = True
                return True
                
        return False

    def record_trade_pnl(self, pnl: float) -> None:
        self.daily.record_pnl(pnl)
        self.current_equity += pnl
        if self.current_equity > self.peak_equity:
            self.peak_equity = self.current_equity
            
        if pnl < 0:
            self.consecutive_losses += 1
        else:
            self.consecutive_losses = 0

    def close_position(self, symbol: str) -> None:
        self.positions.remove(symbol)

    def is_trading_allowed(self) -> bool:
        if self.circuit_breaker_active:
            return False
        return self.daily.is_trading_allowed()

    @property
    def daily_pnl(self) -> float:
        return self.daily.daily_pnl

