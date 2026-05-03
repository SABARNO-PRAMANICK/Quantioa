"""
Signal Generator — combines all indicators and increments into a final signal.

Weights:
- Technical indicators (40%): RSI, MACD, EMA crossovers
- Order flow / OFI (20%): Microstructure from Increment 1
- Volatility regime (15%): Regime multiplier from Increment 2
- Multi-timeframe agreement (15%): MTF score from Increment 3
- Kelly position suggestion (10%): Size suggestion from Increment 4
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from quantioa.increments.kalman_filter import KalmanFilter1D
from quantioa.models.enums import TradeSignal, VolatilityRegime

logger = logging.getLogger(__name__)


@dataclass
class SignalOutput:
    """Result of the signal generation pipeline."""

    signal: TradeSignal  # BUY / SELL / HOLD
    strength: float  # 0.0 to 1.0
    confidence: float  # 0.0 to 1.0
    technical_score: float = 0.0
    ofi_score: float = 0.0
    regime: VolatilityRegime = VolatilityRegime.NORMAL
    regime_multiplier: float = 1.0
    mtf_agreement: float = 0.0
    kelly_fraction: float = 0.0
    reasoning: str = ""
    recommended_stop_atr_mult: float = 2.0
    sentiment_score: float = 0.0
    sentiment_influence: float = 1.0
    sentiment_stale: bool = True


class SignalGenerator:
    """Aggregates all signal sources into a final trading decision.

    Usage:
        gen = SignalGenerator()
        signal = gen.generate(indicators, ofi, regime_info, mtf, kelly)
    """

    # Weight allocation
    W_TECHNICAL  = 0.35
    W_OFI        = 0.18
    W_REGIME     = 0.12
    W_MTF        = 0.12
    W_KELLY      = 0.08
    W_SENTIMENT  = 0.15

    def __init__(self) -> None:
        # Kalman filter for OFI smoothing (Phase 8)
        # Reduces high-frequency noise in the order flow signal before weighting.
        self._ofi_kalman: KalmanFilter1D = KalmanFilter1D(
            process_noise=1e-4, measurement_noise=1e-2
        )

    def generate(
        self,
        indicators: dict,
        ofi_result: dict | None = None,
        regime_result: dict | None = None,
        mtf_result: dict | None = None,
        kelly_result: dict | None = None,
        sentiment_result: dict | None = None,
    ) -> SignalOutput:
        """Generate a combined trading signal.

        Args:
            indicators: Dict from StreamingIndicatorSuite (RSI, MACD, EMA, etc.)
            ofi_result: Output from OrderFlowAnalyzer (signal_strength, direction)
            regime_result: Output from VolatilityRegimeDetector (regime, multiplier)
            mtf_result: Output from MultiTimeframeAnalyzer (agreement, direction)
            kelly_result: Output from KellyCriterionSizer (fraction, size)
            sentiment_result: Output from SentimentReader + SentimentWeighter
        """
        ofi_result = ofi_result or {}
        regime_result = regime_result or {}
        mtf_result = mtf_result or {}
        kelly_result = kelly_result or {}
        sentiment_result = sentiment_result or {}

        # 1. Technical score from indicators
        tech_score = self._compute_technical_score(indicators)

        # 2. OFI score — smoothed via Kalman filter (Phase 8)
        raw_ofi_score = ofi_result.get("signal_strength", 0.0)
        ofi_score = self._ofi_kalman.update(raw_ofi_score)  # Adaptive smoothing, O(1)
        ofi_direction = ofi_result.get("direction", 0)  # +1 or -1

        # 3. Regime
        regime_str = regime_result.get("regime", "NORMAL")
        try:
            regime = VolatilityRegime(regime_str)
        except ValueError:
            regime = VolatilityRegime.NORMAL
        regime_mult = regime_result.get("position_multiplier", 1.0)

        # 4. MTF agreement
        mtf_agreement = mtf_result.get("agreement_score", 0.0)
        mtf_direction = mtf_result.get("direction", 0)

        # 5. Kelly
        kelly_fraction = kelly_result.get("kelly_fraction", 0.0)

        # 6. Sentiment
        sent_base_score = sentiment_result.get("weighted_score", 0.0)
        sent_influence = sentiment_result.get("influence_multiplier", 1.0)
        sent_stale = sentiment_result.get("stale", True)
        sent_score = sent_base_score * sent_influence
        if sent_stale:
            sent_score *= 0.5  # Halve stale sentiment contribution

        # ─── Combined Score ────────────────────────────────────────────
        # Directional score: positive = BUY, negative = SELL
        tech_direction = 1.0 if tech_score > 0.5 else (-1.0 if tech_score < -0.5 else 0.0)

        combined = (
            self.W_TECHNICAL * tech_score
            + self.W_OFI * ofi_score * ofi_direction
            + self.W_MTF * mtf_agreement * mtf_direction
            + self.W_KELLY * min(kelly_fraction, 0.25)  # cap Kelly influence
            + self.W_SENTIMENT * sent_score
        )

        # Regime adjustment
        combined *= regime_mult

        # ─── Signal Decision ───────────────────────────────────────────
        strength = abs(combined)
        confidence = min(strength * 1.5, 1.0)  # scale up for confidence

        if combined > 0.15:
            signal = TradeSignal.BUY
        elif combined < -0.15:
            signal = TradeSignal.SELL
        else:
            signal = TradeSignal.HOLD

        # MTF disagreement reduces confidence
        if mtf_agreement < 0.3 and signal != TradeSignal.HOLD:
            confidence *= 0.7

        reasoning = (
            f"Tech={tech_score:+.2f} OFI={ofi_score*ofi_direction:+.2f} "
            f"MTF={mtf_agreement:.1%} Regime={regime.value} "
            f"Kelly={kelly_fraction:.2f} Sent={sent_score:+.2f} → {signal.value} "
            f"(str={strength:.2f}, conf={confidence:.2f})"
        )

        return SignalOutput(
            signal=signal,
            strength=round(strength, 4),
            confidence=round(confidence, 4),
            technical_score=round(tech_score, 4),
            ofi_score=round(ofi_score, 4),
            regime=regime,
            regime_multiplier=regime_mult,
            mtf_agreement=round(mtf_agreement, 4),
            kelly_fraction=round(kelly_fraction, 4),
            reasoning=reasoning,
            sentiment_score=round(sent_base_score, 4),
            sentiment_influence=round(sent_influence, 4),
            sentiment_stale=sent_stale,
        )

    def _compute_technical_score(self, ind: dict) -> float:
        """Score from -1 to +1 based on indicator values."""
        score = 0.0
        n = 0

        # RSI (Trend-following momentum model)
        rsi = ind.get("rsi", 50)
        # Institutional trend-following treats RSI>70 as strong momentum, not reflex reversal
        score += max(-1.0, min((rsi - 50) / 20.0, 1.0))
        n += 1

        # MACD histogram
        macd_hist = ind.get("macd_hist", 0)
        if macd_hist > 0:
            score += min(macd_hist / 5.0, 1.0)
        else:
            score += max(macd_hist / 5.0, -1.0)
        n += 1

        # EMA crossover (Scale up percentage difference so 0.1% spread is meaningful)
        ema_9 = ind.get("ema_9", 0)
        ema_21 = ind.get("ema_21", 0)
        if ema_9 and ema_21:
            cross_pct = (ema_9 - ema_21) / ema_21 * 100
            # Multiply by 10 so a 0.1% spread equals max 1.0 score
            score += max(min(cross_pct * 10.0, 1.0), -1.0)
            n += 1

        # Price vs VWAP (Scale up percentage difference)
        close = ind.get("close", 0)
        vwap = ind.get("vwap", 0)
        if close and vwap:
            vwap_pct = (close - vwap) / vwap * 100
            score += max(min(vwap_pct * 10.0, 1.0), -1.0)
            n += 1

        return score / max(n, 1)
