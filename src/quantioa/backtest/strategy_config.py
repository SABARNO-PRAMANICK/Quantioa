from enum import Enum
from datetime import time
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, conint, confloat


class LogicType(str, Enum):
    INDICATOR_CROSS = "indicator_cross"
    BREAKOUT = "breakout"
    MEAN_REVERSION = "mean_reversion"
    AI_SIGNAL = "ai_signal"
    CUSTOM = "custom"


class PositionSizingMethod(str, Enum):
    FIXED = "fixed"
    KELLY = "kelly"
    VOLATILITY_SCALED = "volatility_scaled"


class StopLossType(str, Enum):
    FIXED_PCT = "fixed_pct"
    ATR_MULTIPLE = "atr_multiple"
    SUPPORT_LEVEL = "support_level"
    NONE = "none"


class TakeProfitType(str, Enum):
    FIXED_PCT = "fixed_pct"
    ATR_MULTIPLE = "atr_multiple"
    RESISTANCE_LEVEL = "resistance_level"
    TRAILING = "trailing"
    NONE = "none"


class CommissionModelConfig(str, Enum):
    HYPERLIQUID = "hyperliquid"
    DYDX = "dydx"
    ZERO = "zero"
    CUSTOM = "custom"



class SlippageModelConfig(str, Enum):
    REALISTIC = "realistic"
    FIXED_BPS = "fixed_bps"
    ZERO = "zero"


# --- Sub-models ---

class TimeWindow(BaseModel):
    start: time
    end: time

class EntryFilters(BaseModel):
    volume_min_multiplier: float = 1.0
    regime_allowed: List[str] = Field(default_factory=lambda: ["LOW", "NORMAL", "HIGH", "EXTREME"])
    time_window: Optional[TimeWindow] = None

class EntryLogic(BaseModel):
    type: LogicType
    params: Dict[str, Any] = Field(default_factory=dict)
    filters: EntryFilters = Field(default_factory=EntryFilters)


class StopLossRule(BaseModel):
    type: StopLossType
    value: float = 0.0

class TakeProfitRule(BaseModel):
    type: TakeProfitType
    value: float = 0.0

class TrailingStopRule(BaseModel):
    enabled: bool = False
    activation_pct: float = 0.0
    trail_pct: float = 0.0


class RiskManagement(BaseModel):
    risk_per_trade_pct: float = Field(..., ge=0.1, le=5.0)
    max_positions: int = 6
    position_sizing: PositionSizingMethod = PositionSizingMethod.FIXED
    stop_loss: StopLossRule
    take_profit: TakeProfitRule
    trailing_stop: TrailingStopRule = Field(default_factory=TrailingStopRule)


class GlobalExitGates(BaseModel):
    max_daily_drawdown_pct: float = 5.0
    max_weekly_drawdown_pct: float = 10.0
    trailing_equity_stop_pct: Optional[float] = None
    time_based_exit: Optional[time] = None
    pre_event_exit_minutes: Optional[int] = None
    max_consecutive_losses: Optional[int] = None
    max_correlation_with_existing: Optional[float] = None


class BacktestConfig(BaseModel):
    start_date: str
    end_date: str
    initial_capital: float
    commission_model: CommissionModelConfig = CommissionModelConfig.HYPERLIQUID
    slippage_model: SlippageModelConfig = SlippageModelConfig.REALISTIC
    include_delisted: bool = True


# --- Main Model ---

class StrategyConfig(BaseModel):
    """
    JSON Schema-based configuration standard for Quantioa Strategies.
    Acts as the single source of truth for dynamic backtests and paper trading.
    """
    strategy_id: str
    version: str = "1.0.0"
    symbol: str
    timeframe: str = "1m"
    capital_allocation_pct: float = Field(..., ge=1.0, le=100.0)
    
    entry_logic: EntryLogic
    risk_management: RiskManagement
    global_exit_gates: GlobalExitGates = Field(default_factory=GlobalExitGates)
    backtest_config: BacktestConfig
    
    @classmethod
    def from_json(cls, json_str: str) -> "StrategyConfig":
        return cls.model_validate_json(json_str)

    def to_json(self) -> str:
        return self.model_dump_json(indent=2)
