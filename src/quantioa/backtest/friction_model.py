import math
from dataclasses import dataclass
from enum import Enum

from quantioa.models.enums import TradeSide, ProductType


class CommissionModel(str, Enum):
    INDIA_EQUITY = "india_equity"
    INDIA_FO = "india_fo"
    ZERO = "zero"
    CUSTOM = "custom"


@dataclass
class FrictionResult:
    """Friction cost breakdown for a simulated trade."""
    
    commission: float = 0.0
    stt: float = 0.0          # Securities Transaction Tax
    txn_charges: float = 0.0  # Exchange Transaction Charges
    gst: float = 0.0          # Goods and Services Tax
    sebi_charges: float = 0.0
    stamp_duty: float = 0.0
    
    slippage: float = 0.0
    market_impact: float = 0.0
    
    @property
    def total_cost(self) -> float:
        return (
            self.commission + self.stt + self.txn_charges + 
            self.gst + self.sebi_charges + self.stamp_duty + 
            self.slippage + self.market_impact
        )


class FrictionModel:
    """
    Non-linear transaction cost engine.
    Calculates Indian market commission structures + Almgren-Chriss market impact.
    """
    
    def __init__(self, commission_model: CommissionModel = CommissionModel.INDIA_EQUITY):
        self.commission_model = commission_model
        
        # Almgren-Chriss parameters
        self.eta = 0.1  # Temporary impact coefficient (calibrated per market)
        
    def calculate(
        self,
        symbol: str,
        side: TradeSide,
        quantity: int,
        price: float,
        daily_volatility_pct: float,
        adv: int,  # Average Daily Volume
        product: ProductType = ProductType.INTRADAY,
    ) -> FrictionResult:
        """Calculate total friction (fees + slippage + market impact)."""
        
        result = FrictionResult()
        notional = quantity * price
        
        # 1. Commission & Statutory Fees (Upstox/Zerodha Indian Market Structure)
        if self.commission_model == CommissionModel.INDIA_EQUITY:
            if product == ProductType.INTRADAY:
                # Intraday Equity
                result.commission = min(20.0, notional * 0.0005) # Lower of 20 or 0.05%
                if side == TradeSide.SHORT:
                    result.stt = notional * 0.00025 # 0.025% on sell side
                result.txn_charges = notional * 0.0000345 # 0.00345%
                result.gst = (result.commission + result.txn_charges) * 0.18 # 18% GST
                result.sebi_charges = notional * 0.000001 # 10 Rs per Crore
                if side == TradeSide.LONG:
                    result.stamp_duty = notional * 0.00003 # 0.003% on buy side
            else:
                # Delivery Equity
                result.commission = 0.0 # Zero brokerage delivery
                result.stt = notional * 0.001 # 0.1% on both sides
                result.txn_charges = notional * 0.0000345
                result.gst = (result.commission + result.txn_charges) * 0.18
                result.sebi_charges = notional * 0.000001
                if side == TradeSide.LONG:
                    result.stamp_duty = notional * 0.00015 # 0.015% on buy side

        elif self.commission_model == CommissionModel.INDIA_FO:
            # F&O Options (simplified)
            result.commission = 20.0 # Flat 20 Rs per order
            if side == TradeSide.SHORT:
                result.stt = notional * 0.000625 # 0.0625% on sell side premium
            result.txn_charges = notional * 0.0005 # 0.05%
            result.gst = (result.commission + result.txn_charges) * 0.18
            result.sebi_charges = notional * 0.000001
            if side == TradeSide.LONG:
                result.stamp_duty = notional * 0.00003 # 0.003%

        # 2. Market Impact Model (Almgren-Chriss Square-Root Model)
        # Impact = eta * sigma * sqrt(Q / ADV)
        # Convert daily vol % to absolute float (e.g., 1.5% -> 0.015)
        sigma = daily_volatility_pct / 100.0
        
        if adv > 0 and quantity > 0:
            participation_rate = quantity / adv
            # If order is larger than ADV, cap it to prevent math blowing up in bad data scenarios
            participation_rate = min(participation_rate, 1.0)
            
            price_impact_pct = self.eta * sigma * math.sqrt(participation_rate)
            result.market_impact = notional * price_impact_pct
        else:
            result.market_impact = 0.0
            
        # 3. Baseline Slippage (function of volatility)
        # Assume minimum 1 tick (0.05 Rs) + vol dependent slippage
        min_tick = 0.05
        baseline_slip_pct = 0.0001 + (sigma * 0.05) # Base 1bps + 5% of daily vol
        result.slippage = (notional * baseline_slip_pct) + (quantity * min_tick)

        return result
