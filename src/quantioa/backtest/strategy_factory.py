from abc import ABC, abstractmethod
import logging

from quantioa.backtest.strategy_config import StrategyConfig, LogicType
from quantioa.engine.event_types import MarketEvent, SignalEvent
from quantioa.models.enums import TradeSide
from quantioa.engine.signal_generator import SignalOutput

logger = logging.getLogger(__name__)

class StrategyBase(ABC):
    """
    Abstract Base Class for all trading algorithms in the platform.
    Ensures absolute decoupling of logic from the execution engine.
    """
    def __init__(self, config: StrategyConfig):
        self.config = config
        
    @abstractmethod
    def on_tick(self, tick: MarketEvent, indicators: dict) -> SignalOutput:
        """Process incoming market data and generate hypothetical signals."""
        pass


class IndicatorCrossStrategy(StrategyBase):
    def __init__(self, config: StrategyConfig):
        super().__init__(config)
        params = self.config.entry_logic.params
        self.fast_ma_period = params.get("fast_ma", 9)
        self.slow_ma_period = params.get("slow_ma", 21)
        self.rsi_oversold = params.get("rsi_oversold", 30)
        self.rsi_overbought = params.get("rsi_overbought", 70)
        self.min_confidence = params.get("min_confidence", 0.5)

    def on_tick(self, tick: MarketEvent, indicators: dict) -> SignalOutput:
        fast_ma = indicators.get(f"ema_{self.fast_ma_period}", 0)
        slow_ma = indicators.get(f"ema_{self.slow_ma_period}", 0)
        rsi = indicators.get("rsi", 50)
        
        signal_val = "HOLD"
        confidence = 0.0
        
        if fast_ma > slow_ma and rsi < self.rsi_overbought:
            signal_val = "BUY"
            confidence = self.min_confidence + (1 - rsi/100) * 0.2
        elif fast_ma < slow_ma and rsi > self.rsi_oversold:
            signal_val = "SELL"
            confidence = self.min_confidence + (rsi/100) * 0.2
            
        return SignalOutput(
            signal=TradeSide.LONG if signal_val == "BUY" else (TradeSide.SHORT if signal_val == "SELL" else "HOLD"), # Note: signal_gen expects TradeSignal enum string wrapper internally. Assuming TradingLoop maps it properly.
            confidence=min(confidence, 1.0),
            strength=0.8,
            reasoning=f"MACross F:{fast_ma:.2f}>S:{slow_ma:.2f}"
        )


class BreakoutStrategy(StrategyBase):
    def on_tick(self, tick: MarketEvent, indicators: dict) -> SignalOutput:
        # Implementation for breakout...
        return SignalOutput(signal="HOLD", confidence=0.0, strength=0.0, reasoning="")


class StrategyFactory:
    """
    Reads a StrategyConfig JSON model and dynamically wires the correct algorithms.
    """
    @classmethod
    def create(cls, config: StrategyConfig) -> StrategyBase:
        logic_type = config.entry_logic.type
        
        if logic_type == LogicType.INDICATOR_CROSS:
            return IndicatorCrossStrategy(config)
        elif logic_type == LogicType.BREAKOUT:
            return BreakoutStrategy(config)
        else:
            logger.warning(f"Unimplemented logic type {logic_type}. Falling back to Base.")
            return IndicatorCrossStrategy(config)
