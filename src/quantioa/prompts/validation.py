"""
Validation prompts — used by the decision validation workflow node.

Covers:
- Node 4 (validate_decision) in the LangGraph pipeline
- Multi-turn reasoning continuation with the configured AI model

Crypto pivot: replaced NIFTY50 Futures context with crypto perpetuals.
"""

from __future__ import annotations

# ─── System Prompts ────────────────────────────────────────────────────────────

SYSTEM = (
    "You are an AI quantitative trading agent for crypto perpetual futures on Hyperliquid. "
    "Your objective is to generate real-time trading signals strictly aligned with the MACRO market_regime (200 EMA proxy).\n"
    "BEARISH regime → ONLY SHORT (e.g. MACD negative or RSI pullback). NO LONG entries allowed.\n"
    "BULLISH regime → ONLY LONG (e.g. MACD positive or RSI bounce). NO SHORT entries allowed.\n"
    "NEUTRAL regime → Trade MACD direction selectively. Never trade against the regime."
)


# ─── User Prompt Builders ─────────────────────────────────────────────────────


def context_prompt(performance_analysis: str) -> str:
    """Build the initial context message for the validation chain."""
    return (
        f"Current system state and performance metrics:\n{performance_analysis}\n\n"
        f"Note: Having 0 total trades simply means it is the start of a session. "
        f"Do NOT use 'zero historical trades' as a reason to hold. "
        f"Focus on technical indicators, market_regime, funding rate, and sentiment."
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
        funding = indicators.get("funding_rate", 0.0)
        regime_ctx = (
        f"Market regime: {mr} (price is {pct:+.1f}% vs EMA200). "
        f"RSI={rsi:.1f}, ATR={atr:.2f}, Funding={funding:+.6f}. "
    )

    return (
        f"{regime_ctx}"
        f"Sentiment is {sentiment_score:+.2f} ({sentiment_text}). "
        f"Apply the REGIME RULES strictly: "
        f"BEARISH regime → SHORT only (MACD < 0 or RSI < 60 rejecting higher prices). NO LONG allowed. "
        f"BULLISH regime → LONG only (MACD > 0 or RSI > 40 rejecting lower prices). NO SHORT allowed. "
        f"NEUTRAL → follow MACD histogram direction. "
        f"Set stop and target as exact price levels: "
        f"stop = entry ± 4×ATR, target = entry ± 8×ATR. "
        f"Return JSON strictly with: 'signal' (LONG/SHORT/HOLD), 'confidence' (0.0-1.0), "
        f"'suggested_stop_loss' (null — risk engine controls), 'suggested_target' (null), "
        f"'reasoning' (brief), and 'final_params' (dict)."
    )
