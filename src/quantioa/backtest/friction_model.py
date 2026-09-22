"""
Crypto Perpetual Friction Model — transaction cost engine for perp trading.

Replaces the Indian equity commission structure (STT, SEBI charges, stamp duty)
with crypto-native fee components:
  - Maker/Taker fees (exchange-specific)
  - Funding rate cost (8-hour payments)
  - Almgren-Chriss market impact (adapted for crypto liquidity)
  - Baseline slippage (function of volatility + spread)
"""

import math
from dataclasses import dataclass
from enum import Enum

from quantioa.models.enums import TradeSide, ProductType


class CommissionModel(str, Enum):
    HYPERLIQUID = "hyperliquid"
    DYDX = "dydx"
    ZERO = "zero"
    CUSTOM = "custom"


@dataclass
class FrictionResult:
    """Friction cost breakdown for a simulated trade."""

    maker_fee: float = 0.0       # Exchange maker fee
    taker_fee: float = 0.0       # Exchange taker fee
    funding_cost: float = 0.0    # Estimated funding for hold duration
    slippage: float = 0.0
    market_impact: float = 0.0

    @property
    def total_cost(self) -> float:
        return (
            self.maker_fee + self.taker_fee +
            self.funding_cost + self.slippage + self.market_impact
        )

    @property
    def total_cost_bps(self) -> float:
        """Total cost in basis points (for comparison)."""
        # This is filled by FrictionModel based on notional
        return 0.0


class FrictionModel:
    """Crypto perpetual transaction cost engine.

    Calculates exchange-specific fee structures + Almgren-Chriss market impact
    adapted for crypto perpetual futures.

    Fee schedules (as of 2025):
    - Hyperliquid: 0.01% maker rebate, 0.035% taker fee
    - dYdX:        0.02% maker, 0.05% taker

    Usage::

        model = FrictionModel(CommissionModel.HYPERLIQUID)
        result = model.calculate(
            symbol="BTC/USDC:USDC",
            side=TradeSide.LONG,
            quantity=1,
            price=67000.0,
            daily_volatility_pct=2.5,
            adv=50000,  # Average daily volume in contracts
            is_maker=False,
            funding_rate=0.0001,
            hold_hours=8,
        )
        print(f"Total cost: ${result.total_cost:.2f}")
    """

    # Fee schedules by exchange
    _FEE_SCHEDULES: dict[CommissionModel, dict[str, float]] = {
        CommissionModel.HYPERLIQUID: {
            "maker": -0.0001,   # -0.01% (rebate)
            "taker": 0.00035,   # 0.035%
        },
        CommissionModel.DYDX: {
            "maker": 0.0002,    # 0.02%
            "taker": 0.0005,    # 0.05%
        },
        CommissionModel.ZERO: {
            "maker": 0.0,
            "taker": 0.0,
        },
    }

    def __init__(
        self,
        commission_model: CommissionModel = CommissionModel.HYPERLIQUID,
        custom_maker_rate: float = 0.0,
        custom_taker_rate: float = 0.0,
    ) -> None:
        self.commission_model = commission_model

        if commission_model == CommissionModel.CUSTOM:
            self._maker_rate = custom_maker_rate
            self._taker_rate = custom_taker_rate
        else:
            fees = self._FEE_SCHEDULES[commission_model]
            self._maker_rate = fees["maker"]
            self._taker_rate = fees["taker"]

        # Almgren-Chriss parameters (calibrated for crypto)
        self.eta = 0.15  # Higher than equity due to thinner order books

    def calculate(
        self,
        symbol: str,
        side: TradeSide,
        quantity: int,
        price: float,
        daily_volatility_pct: float,
        adv: int,
        is_maker: bool = False,
        funding_rate: float = 0.0,
        hold_hours: float = 8.0,
        leverage: int = 1,
    ) -> FrictionResult:
        """Calculate total friction (fees + funding + slippage + impact).

        Args:
            symbol: Trading pair.
            side: LONG or SHORT.
            quantity: Number of contracts/units.
            price: Current price per unit.
            daily_volatility_pct: Daily volatility as percentage (e.g., 2.5).
            adv: Average daily volume in contracts.
            is_maker: True if using limit order (maker rebate applies).
            funding_rate: Current 8-hour funding rate (decimal).
            hold_hours: Expected position hold duration in hours.
            leverage: Position leverage (affects funding on notional).

        Returns:
            FrictionResult with cost breakdown.
        """
        result = FrictionResult()
        notional = quantity * price * leverage  # Leveraged notional

        # 1. Exchange Fees (maker/taker)
        if is_maker:
            result.maker_fee = notional * self._maker_rate
            # Negative = rebate (Hyperliquid pays you for limit orders)
        else:
            result.taker_fee = notional * self._taker_rate

        # 2. Funding Rate Cost
        # Funding is paid every 8 hours. Estimate cost for hold duration.
        if funding_rate != 0 and hold_hours > 0:
            funding_periods = hold_hours / 8.0
            paying_funding = (side == TradeSide.LONG and funding_rate > 0) or \
                             (side == TradeSide.SHORT and funding_rate < 0)
            if paying_funding:
                result.funding_cost = abs(funding_rate) * notional * funding_periods
            else:
                # Receiving funding = negative cost (income)
                result.funding_cost = -abs(funding_rate) * notional * funding_periods

        # 3. Market Impact (Almgren-Chriss Square-Root Model)
        sigma = daily_volatility_pct / 100.0

        if adv > 0 and quantity > 0:
            participation_rate = quantity / adv
            participation_rate = min(participation_rate, 1.0)  # Cap at 100% ADV

            price_impact_pct = self.eta * sigma * math.sqrt(participation_rate)
            result.market_impact = notional * price_impact_pct
        else:
            result.market_impact = 0.0

        # 4. Baseline Slippage
        # Crypto typically has wider spreads than equity
        # Base 2bps + 5% of daily vol
        baseline_slip_pct = 0.0002 + (sigma * 0.05)
        result.slippage = notional * baseline_slip_pct

        return result
