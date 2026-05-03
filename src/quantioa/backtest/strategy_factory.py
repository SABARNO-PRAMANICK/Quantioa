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
    async def on_tick(self, tick: MarketEvent, indicators: dict) -> SignalOutput:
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

    async def on_tick(self, tick: MarketEvent, indicators: dict) -> SignalOutput:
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
            signal=TradeSide.LONG if signal_val == "BUY" else (TradeSide.SHORT if signal_val == "SELL" else "HOLD"),
            confidence=min(confidence, 1.0),
            strength=0.8,
            reasoning=f"MACross F:{fast_ma:.2f}>S:{slow_ma:.2f}"
        )


class BreakoutStrategy(StrategyBase):
    """Keltner channel breakout strategy.
    
    Goes LONG when close breaks above upper Keltner band,
    SHORT when below lower Keltner band.
    """
    def __init__(self, config: StrategyConfig):
        super().__init__(config)
        params = self.config.entry_logic.params
        self.min_confidence = params.get("min_confidence", 0.6)

    async def on_tick(self, tick: MarketEvent, indicators: dict) -> SignalOutput:
        keltner_upper = indicators.get("keltner_upper", 0)
        keltner_lower = indicators.get("keltner_lower", 0)
        close = indicators.get("close", 0)
        rsi = indicators.get("rsi", 50)

        if close > keltner_upper and keltner_upper > 0:
            confidence = min(self.min_confidence + (close - keltner_upper) / keltner_upper * 10, 1.0)
            return SignalOutput(
                signal=TradeSide.LONG, confidence=confidence, strength=0.8,
                reasoning=f"Breakout above Keltner upper {keltner_upper:.2f}, RSI={rsi:.1f}"
            )
        elif close < keltner_lower and keltner_lower > 0:
            confidence = min(self.min_confidence + (keltner_lower - close) / keltner_lower * 10, 1.0)
            return SignalOutput(
                signal=TradeSide.SHORT, confidence=confidence, strength=0.8,
                reasoning=f"Breakdown below Keltner lower {keltner_lower:.2f}, RSI={rsi:.1f}"
            )

        return SignalOutput(signal="HOLD", confidence=0.0, strength=0.0, reasoning="No breakout detected")


class StrategyFactory:
    """
    Reads a StrategyConfig JSON model and dynamically wires the correct algorithms.
    """
    @classmethod
    def create(cls, config: StrategyConfig, **kwargs) -> StrategyBase:
        logic_type = config.entry_logic.type
        
        if logic_type == LogicType.INDICATOR_CROSS:
            return IndicatorCrossStrategy(config)
        elif logic_type == LogicType.BREAKOUT:
            return BreakoutStrategy(config)
        elif logic_type == LogicType.AI_SIGNAL:
            from quantioa.backtest.ai_strategy import AISignalStrategy
            return AISignalStrategy(config, **kwargs)
        elif logic_type == LogicType.CUSTOM:
            # Return None so the TradingLoop falls back to the native SignalGenerator
            # which contains OFI, Regime, and Sentiment components.
            return None
        else:
            logger.warning(f"Unimplemented logic type {logic_type}. Falling back to Base.")
            return IndicatorCrossStrategy(config)
