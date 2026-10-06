"""
Unified Risk Framework — combines all risk layers into a single check.

Layers:
1. 8-layer perpetual margin risk engine (perp_margin_risk.py)
2. Portfolio-level daily P&L limits
3. Position-level trailing stops (ATR-based, adapted for crypto volatility)
4. Global exit gates (circuit breakers)
"""

from __future__ import annotations

import logging
from typing import Any

from quantioa.risk.daily_limits import DailyLimitTracker
from quantioa.risk.perp_margin_risk import PerpMarginRisk, RiskCheckResult
from quantioa.risk.position_risk import PositionRiskManager
from quantioa.risk.vault_engine import TradeOutcome, TwoTierVaultEngine
from quantioa.config import settings

logger = logging.getLogger(__name__)


class RiskFramework:
    """Orchestrates all risk layers for crypto perpetual trading.

    Usage:
        risk = RiskFramework(capital=50_000)

        # Before any trade — run 8-layer check:
        results = risk.evaluate_entry(
            symbol="BTC/USDC:USDC", side="LONG", size_usd=5000,
            leverage=5, mark_price=67000, liquidation_price=54000,
            funding_rate=0.0001,
        )
        if not risk.is_entry_approved(results):
            return  # rejected by risk engine

        # After entry — register position stop:
        risk.register_position("BTC/USDC:USDC", "LONG", 67000, atr=500)

        # Each tick — check trailing stop:
        stop_hit = risk.check_position("BTC/USDC:USDC", current_price, atr)
        if stop_hit:
            risk.record_trade_pnl(pnl)
            risk.close_position("BTC/USDC:USDC")

        # Portfolio-level halt check:
        if not risk.is_trading_allowed():
            # halt new entries
    """

    def __init__(
        self,
        capital: float = 50_000.0,
        daily_loss_pct: float | None = None,
        atr_multiplier: float = 3.5,
        floor_ratio: float = 0.85,
        sweep_fraction: float = 0.40,
    ) -> None:
        self.initial_capital = capital
        self.current_equity = capital
        self.peak_equity = capital

        # 8-layer perp risk engine (Layers 1-8)
        self.perp_risk = PerpMarginRisk(capital=capital)

        # Position-level trailing stops
        self.positions = PositionRiskManager(atr_multiplier=atr_multiplier)

        # Daily P&L limits
        loss_pct = daily_loss_pct or settings.max_daily_loss_pct
        self.daily = DailyLimitTracker(max_loss_pct=loss_pct, capital=capital)

        # Two-Tier HWM Vault Engine (Core Protected Treasury & Active Risk Capital)
        self.vault = TwoTierVaultEngine(
            initial_capital=capital,
            floor_ratio=floor_ratio,
            sweep_fraction=sweep_fraction,
        )

        # State
        self.consecutive_losses = 0

    # ─── Entry Evaluation (8-layer) ───────────────────────────────────────

    def evaluate_entry(
        self,
        symbol: str,
        side: str,
        size_usd: float,
        leverage: int,
        mark_price: float,
        last_traded_price: float | None = None,
        liquidation_price: float | None = None,
        funding_rate: float = 0.0,
        available_margin: float = 0.0,
        required_margin: float = 0.0,
        current_positions: list[dict] | None = None,
        oi_change_pct: float = 0.0,
        price_velocity: float = 0.0,
        adl_quartile: int = 0,
    ) -> list[RiskCheckResult]:
        """Run all 8 perp risk layers on a proposed trade."""
        return self.perp_risk.evaluate_entry(
            symbol=symbol,
            side=side,
            size_usd=size_usd,
            leverage=leverage,
            mark_price=mark_price,
            last_traded_price=last_traded_price,
            liquidation_price=liquidation_price,
            funding_rate=funding_rate,
            available_margin=available_margin,
            required_margin=required_margin,
            current_positions=current_positions,
            oi_change_pct=oi_change_pct,
            price_velocity=price_velocity,
            adl_quartile=adl_quartile,
        )

    @staticmethod
    def is_entry_approved(results: list[RiskCheckResult]) -> bool:
        """Check if all 8 risk layers passed."""
        return PerpMarginRisk.all_passed(results)

    # ─── Position Stops ───────────────────────────────────────────────────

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
    ) -> None:
        """Register a position with ATR trailing stop."""
        self.positions.register_position(
            symbol, side, entry_price, atr,
            custom_stop_price, custom_target_price, natr, is_extreme_bull,
            min_stop_distance_pct=min_stop_distance_pct,
        )

    def check_position(
        self,
        symbol: str,
        current_price: float,
        atr: float,
        high: float | None = None,
        low: float | None = None,
        volume: float = 0.0,
        avg_volume: float = 0.0,
    ) -> bool:
        """Returns True if trailing stop or target is hit."""
        return self.positions.update(
            symbol, current_price, atr,
            high=high, low=low, volume=volume, avg_volume=avg_volume,
        )

    # ─── P&L Tracking ────────────────────────────────────────────────────

    def record_trade_pnl(
        self,
        pnl: float,
        fee: float = 0.0,
        slippage: float = 0.0,
        trade_id: str = "",
    ) -> None:
        """Record a closed trade's P&L across all tracking layers including the Vault."""
        self.daily.record_pnl(pnl)
        self.current_equity += pnl
        self.perp_risk.update_equity(self.current_equity)

        # Update Vault State & HWM profit ratchet
        outcome = TradeOutcome(
            trade_id=trade_id,
            realized_pnl=pnl,
            execution_fee=fee,
            slippage_cost=slippage,
        )
        self.vault.process_trade_close(outcome)

        if self.current_equity > self.peak_equity:
            self.peak_equity = self.current_equity

        if pnl < 0:
            self.consecutive_losses += 1
        else:
            self.consecutive_losses = 0

    def record_funding_payment(self, symbol: str, amount: float) -> None:
        """Record a funding payment for a symbol."""
        self.perp_risk.record_funding_payment(symbol, amount)

    def close_position(self, symbol: str) -> None:
        """Remove position from trailing stop tracker."""
        self.positions.remove(symbol)

    # ─── Trading Permission ──────────────────────────────────────────────

    def is_trading_allowed(self) -> bool:
        """Check if trading is allowed (daily limit + perp halt + drawdown)."""
        if self.perp_risk.is_halted:
            return False
        return self.daily.is_trading_allowed()

    @property
    def daily_pnl(self) -> float:
        return self.daily.daily_pnl

    def get_status(self) -> dict[str, Any]:
        """Combined risk status for monitoring dashboard."""
        return {
            "framework": {
                "equity": self.current_equity,
                "peak_equity": self.peak_equity,
                "consecutive_losses": self.consecutive_losses,
                "daily_pnl": self.daily_pnl,
                "trading_allowed": self.is_trading_allowed(),
            },
            "perp_risk": self.perp_risk.get_status(),
            "daily_limits": {
                "remaining_budget": self.daily.remaining_loss_budget,
                "halted": not self.daily.is_trading_allowed(),
            },
        }
