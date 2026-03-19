import numpy as np
from enum import Enum
from dataclasses import dataclass


class MarketCycle(str, Enum):
    ACCUMULATION = "ACCUMULATION"
    MARKUP = "MARKUP"
    DISTRIBUTION = "DISTRIBUTION"
    MARKDOWN = "MARKDOWN"


@dataclass
class RegimeState:
    cycle: MarketCycle
    sma_slope: float
    volatility_pct: float
    confidence: float


class RegimeDetector:
    """
    Historical Market Cycle Segmentation for Backtesting.
    Identifies Accumulation, Markup, Distribution, and Markdown phases
    based on SMA trends and volatility clustering.
    """
    
    def __init__(self, roc_period: int = 5):
        self.roc_period = roc_period
        self.sma_history: list[float] = []
        self.atr_history: list[float] = []
        self.close_history: list[float] = []

    def update(self, close: float, sma_50: float, atr: float) -> RegimeState:
        """Update histories and detect the current market cycle."""
        self.sma_history.append(sma_50)
        self.atr_history.append(atr)
        self.close_history.append(close)
        
        # Keep window small enough for responsiveness but large enough for ROC
        max_history = max(20, self.roc_period * 2)
        if len(self.sma_history) > max_history:
            self.sma_history.pop(0)
            self.atr_history.pop(0)
            self.close_history.pop(0)

        if len(self.sma_history) < self.roc_period:
            # Default state before enough data
            return RegimeState(MarketCycle.ACCUMULATION, 0.0, 0.0, 0.0)

        # Rate of Change of SMA (Trend Slope)
        current_sma = self.sma_history[-1]
        past_sma = self.sma_history[-self.roc_period]
        sma_slope = (current_sma - past_sma) / past_sma * 100 if past_sma > 0 else 0.0
        
        # Normalized Volatility (ATR / Close)
        volatility_pct = (atr / close * 100) if close > 0 else 0.0
        
        # Calculate moving average of volatility to detect spikes
        avg_vol = sum(self.atr_history) / len(self.atr_history)
        avg_vol_pct = (avg_vol / close * 100) if close > 0 else 0.0

        # Cycle Logic
        # Accumulation: Flat SMA, Low Volatility
        # Markup: Positive SMA Slope, Growing Volatility
        # Distribution: Flat/Topping SMA, High Volatility Spikes
        # Markdown: Negative SMA Slope, High Volatility
        
        slope_threshold = 0.5  # 0.5% move in SMA over period
        vol_spike_threshold = avg_vol_pct * 1.5

        if sma_slope > slope_threshold:
            cycle = MarketCycle.MARKUP
            confidence = min(sma_slope / (slope_threshold * 2), 1.0)
            
        elif sma_slope < -slope_threshold:
            cycle = MarketCycle.MARKDOWN
            confidence = min(abs(sma_slope) / (slope_threshold * 2), 1.0)
            
        else:
            # Sideways. Is it Accumulation (low vol) or Distribution (high vol)?
            if volatility_pct > vol_spike_threshold and close < current_sma:
                cycle = MarketCycle.DISTRIBUTION
                confidence = min(volatility_pct / vol_spike_threshold, 1.0)
            else:
                cycle = MarketCycle.ACCUMULATION
                confidence = 1.0 - min(abs(sma_slope)/slope_threshold, 1.0)
                
        # Bound confidence
        confidence = max(0.0, min(confidence, 1.0))
        
        return RegimeState(
            cycle=cycle,
            sma_slope=sma_slope,
            volatility_pct=volatility_pct,
            confidence=confidence
        )
