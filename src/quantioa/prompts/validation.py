"""
Validation prompts — used by the decision validation workflow node.

Covers:
- Node 4 (validate_decision) in the LangGraph pipeline
- Multi-turn reasoning continuation with the configured AI model
"""

from __future__ import annotations

# ─── System Prompts ────────────────────────────────────────────────────────────

SYSTEM = (
    "You are an AI quantitative trading agent for NIFTY50 Futures. "
    "Your objective is to generate real-time trading signals strictly aligned with the MACRO market_regime (200 EMA).\n"
    "BEARISH regime → ONLY SELL (e.g. MACD negative or RSI pullback). NO BUYING allowed.\n"
    "BULLISH regime → ONLY BUY (e.g. MACD positive or RSI bounce). NO SELLING allowed.\n"
    "NEUTRAL regime → Trade MACD direction selectively. Never trade against the regime."
)


# ─── User Prompt Builders ─────────────────────────────────────────────────────


def context_prompt(performance_analysis: str) -> str:
    """Build the initial context message for the validation chain."""
    return (
        f"Current system state and performance metrics:\n{performance_analysis}\n\n"
        f"Note: Having 0 total trades simply means it is the start of a session. "
        f"Do NOT use 'zero historical trades' as a reason to hold. "
        f"Focus on technical indicators, market_regime, and sentiment."
    )


def followup_prompt(
    sentiment_score: float,
    sentiment_text: str,
    indicators: dict | None = None,
) -> str:
    """Build the followup message that continues the reasoning chain.

    Includes market regime context so the AI aligns direction with trend.
    """
    regime_ctx = ""
    if indicators:
        mr  = indicators.get("market_regime", "UNKNOWN")
        pct = indicators.get("price_vs_ema55_pct", 0.0)
        rsi = indicators.get("rsi", 50)
        atr = indicators.get("atr", 0)
        regime_ctx = (
        f"Market regime: {mr} (price is {pct:+.1f}% vs EMA200). "
        f"RSI={rsi:.1f}, ATR={atr:.2f}. "
    )

    return (
        f"{regime_ctx}"
        f"Sentiment is {sentiment_score:+.2f} ({sentiment_text}). "
        f"Apply the REGIME RULES strictly: "
        f"BEARISH regime → SELL only (MACD < 0 or RSI < 60 rejecting higher prices). NO BUY allowed. "
        f"BULLISH regime → BUY only (MACD > 0 or RSI > 40 rejecting lower prices). NO SELL allowed. "
        f"NEUTRAL → follow MACD histogram direction. "
        f"Set stop and target as exact price levels: "
        f"stop = entry ± 4×ATR, target = entry ± 8×ATR. "
        f"Return JSON strictly with: 'signal' (BUY/SELL/HOLD), 'confidence' (0.0-1.0), "
        f"'suggested_stop_loss' (float), 'suggested_target' (float), "
        f"'reasoning' (brief), and 'final_params' (dict)."
    )
