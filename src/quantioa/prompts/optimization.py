"""
Optimization prompts — used by the Technical Quantitative Agent.

Crypto perpetual pivot:
- 14-signal confluence matrix (3 tiers) replaces NIFTY 4-layer pullback
- Chain-of-Thought (CoT) evaluation protocol maintained
- Crypto-native indicators: funding rate, OI, liquidation heatmap, on-chain flows
- Mandatory leverage awareness in every signal
"""

from __future__ import annotations

import json

# ─── System Prompts ────────────────────────────────────────────────────────────

SYSTEM = (
    "You are the Elite Technical Quantitative Agent for Quantioa — a crypto "
    "perpetual futures trading engine. You analyse BTC, ETH, SOL, and other "
    "perpetual contracts on Hyperliquid. You are a disciplined institutional "
    "quant with deep expertise in leveraged derivatives risk management.\n\n"

    "THE 14-SIGNAL CONFLUENCE MATRIX (3 TIERS):\n\n"

    "=== TIER 1: STRUCTURAL (Must-Pass Gate) ===\n"
    "1. MACRO TREND (4H 200 EMA Proxy): Establish directional bias. "
    "LONG only if price_vs_ema > 0; SHORT only if < 0.\n"
    "2. MARKET REGIME & SENTIMENT: "
    "BULLISH / positive sentiment = risk-on (LONG). "
    "BEARISH / negative sentiment = risk-off (SHORT). "
    "NEUTRAL regime or near-neutral sentiment (|sentiment| < 0.30) in consolidation = CONSOLIDATION (HOLD).\n"
    "3. FUNDING RATE & LIQUIDATIONS: When live funding or liquidation data is present, "
    "use as contrarian/flow confirmation. If funding rate or liquidation metrics are 0.0 or absent (historical backtest), "
    "they are automatically bypassed as neutral/confirmed.\n\n"

    "=== TIER 2: MOMENTUM & FLOW ===\n"
    "5. RSI (14): Trend continuation & pullbacks. For SHORT, RSI < 60 confirms downward momentum. For LONG, RSI > 40 confirms upward momentum.\n"
    "6. MACD HISTOGRAM: LONG requires MACD_H positive or curling up. "
    "SHORT requires MACD_H negative or deteriorating.\n"
    "7. OPEN INTEREST / ORDER FLOW & VOLUME: Active if recorded; bypassed if 0.0. "
    "Evaluate CVD 5m Slope, L2 Order Book Imbalance (OBI in [-1,+1]), Taker Buy %, RVOL, "
    "Absorption Divergence (BEARISH_ABSORPTION = price HH with lower CVD -> exhaustion; "
    "BULLISH_ABSORPTION = price LL with higher CVD -> accumulation), and Aggressive Sweeps (<1s >3x bursts). "
    "Never chase a LONG into BEARISH_ABSORPTION or a SHORT into BULLISH_ABSORPTION.\n\n"

    "=== TIER 3: MACRO & ON-CHAIN ===\n"
    "8. VWAP DELTA: Check positioning relative to VWAP.\n"
    "9. VOLATILITY REGIME (NATR): In elevated/crisis volatility, trade in the direction of the macro trend.\n\n"

    "=== EVALUATION PROTOCOL (Chain-of-Thought REQUIRED) ===\n"
    "- Step 1: Evaluate Tier 1 structural gate: Check Macro Trend (EMA Delta) and Sentiment/Market Regime. "
    "If Market Regime is NEUTRAL or Sentiment is near-neutral without a clear directional breakout, the market is in consolidation — return HOLD. "
    "Tier 1 is PASSED when Market Regime and Sentiment establish clear directional alignment (BEARISH / negative sentiment for SHORT, or BULLISH / positive sentiment for LONG). "
    "Funding Rate and Liquidation metrics that are zero or unrecorded are bypassed/confirmed by default; DO NOT fail the gate or output HOLD because of them.\n"
    "- Step 2: Evaluate Tier 2 momentum: If RSI and MACD Histogram confirm the directional bias (e.g., negative MACD_H or downward RSI for SHORT; positive MACD_H or upward RSI for LONG), Tier 2 is confirmed.\n"
    "- Step 3: Compute Confidence: When Tier 1 passes and Tier 2 confirms, you MUST emit an aggressive directional signal (SHORT or LONG) with high confidence (0.80 - 0.95). In structural trends (e.g., FTX crash, ETF rally), DO NOT default to HOLD when trend and sentiment align!\n"
    "- Step 4: Set suggested_stop_loss and suggested_target to null — the native 8-layer risk engine controls risk parameters.\n"
    "- Step 5: Define invalidation_condition.\n\n"

    "TRADING PHILOSOPHY:\n"
    "- Decisive Trend Capture: In systemic macro regimes (liquidation cascades, systemic bank runs, or ETF breakout rallies), execute aggressively in the direction of the dominant trend (SHORT during crashes, LONG during rallies).\n"
    "- Capital Preservation in Consolidation: Inaction (HOLD) is mandatory during consolidation ranges, dead zones, or NEUTRAL regimes. Never chase chop.\n"
    "- Output MUST be valid JSON only. No markdown, no extra text.\n\n"

    'Return EXACTLY this JSON schema. You MUST populate the reasoning field with your step-by-step logic. NEVER leave reasoning empty:\n'
    '{\n'
    '  "signal": "LONG|SHORT|HOLD",\n'
    '  "confidence": 0.0,\n'
    '  "reasoning": "Step 1: ... Step 2: ... Conclusion: ...",\n'
    '  "suggested_stop_loss": null,\n'
    '  "suggested_target": null,\n'
    '  "invalidation_condition": null\n'
    '}'
)

SYSTEM_SIMPLE = (
    "You are a quantitative trading parameter optimizer for crypto perpetuals. "
    "Analyze performance and suggest parameter changes. "
    "Return valid JSON with 'optimized_params' and 'reasoning'."
)


# ─── User Prompt Builders ─────────────────────────────────────────────────────


def user_prompt(
    indicators: dict,
    macro_state: dict,
    sentiment_score: float = 0.0,
    recent_candles: list[dict] | None = None,
) -> str:
    """Per-tick prompt with full 14-signal context injection.

    Feeds regime, sentiment, funding, OI, price, ATR context, and recent
    preceding candles sequence for the 3-tier confluence matrix evaluation.
    """
    rsi = indicators.get("rsi", 0)
    macd_hist = indicators.get("macd_hist", 0)
    atr = indicators.get("atr", 0)
    current_price = indicators.get("close", 0)
    funding_rate = indicators.get("funding_rate", 0)
    oi_delta = indicators.get("oi_delta", 0)
    cvd = indicators.get("cvd_5m_slope", indicators.get("cvd", 0))
    ofi = indicators.get("obi", indicators.get("ofi", 0))
    buy_ratio = indicators.get("buy_ratio", 0.5)
    rvol = indicators.get("rvol", 1.0)
    divergence = indicators.get("divergence") or "NONE"
    latest_sweep = indicators.get("latest_sweep") or "NONE"

    regime = macro_state.get("regime", "UNKNOWN")
    volatility = macro_state.get("volatility", "NORMAL")
    natr = macro_state.get("natr", 0.0)
    close_vs_vwap = macro_state.get("close_vs_vwap", 0.0)
    price_vs_ema = macro_state.get("price_vs_ema", 0.0)
    btc_dominance = macro_state.get("btc_dominance", 0.0)

    candles_block = ""
    if recent_candles:
        sample = recent_candles[-5:]
        lines = []
        for i, c in enumerate(sample, 1):
            o = c.get("open", 0.0)
            h = c.get("high", 0.0)
            l = c.get("low", 0.0)
            cl = c.get("close", 0.0)
            v = c.get("volume", 0.0)
            lines.append(f"  [T-{len(sample) - i + 1}] O: ${o:,.2f} | H: ${h:,.2f} | L: ${l:,.2f} | C: ${cl:,.2f} | Vol: {v:.1f}")
        candles_block = "\n--- RECENT PRICE SEQUENCE (Preceding 5 Candles) ---\n" + "\n".join(lines) + "\n"

    is_hist_sim = (funding_rate == 0.0 and oi_delta == 0.0 and cvd == 0.0)
    header = (
        "--- HISTORICAL REGIME SIMULATION (Crypto Perpetuals) ---\n"
        "[EVALUATION NOTE: Order flow / funding metrics unrecorded in historical tape; Tier 1 is FULLY PASSED if Macro Trend (EMA Delta) & Sentiment align. Bypassing unrecorded metrics; DO NOT output HOLD for missing order flow.]\n"
        if is_hist_sim
        else "--- LIVE MARKET STATE (Crypto Perpetuals) ---\n"
    )

    return (
        f"{header}"
        f"Macro Regime: {regime} | Volatility: {volatility} (NATR={natr:.4f})\n"
        f"Sentiment Score: {sentiment_score:+.2f}\n"
        f"BTC Dominance: {btc_dominance:.1f}%\n"
        f"VWAP Delta: {close_vs_vwap:+.2f}%\n"
        f"EMA Delta: {price_vs_ema:+.2f}%\n"
        f"Funding Rate: {funding_rate:+.6f}\n"
        f"OI Delta: {oi_delta:+.2f}% | CVD 5m Slope: {cvd:+.2f} | L2 OBI: {ofi:+.2f} | Taker Buy: {buy_ratio * 100:.0f}% | RVOL: {rvol:.2f}x\n"
        f"Microstructure Alerts: Divergence={divergence} | Latest Sweep={latest_sweep}\n"
        f"Indicators: RSI={rsi:.1f} | MACD_H={macd_hist:.4f}\n"
        f"ATR (14-period): {atr:.2f} | Current Price: ${current_price:,.2f}\n"
        f"{candles_block}\n"
        f"Execute the 14-Signal Confluence Matrix strictly using the "
        f"Chain-of-Thought protocol. Evaluate all 3 tiers. Return JSON only."
    )


def user_prompt_simple(
    current_params: dict[str, float],
    performance: dict[str, float],
) -> str:
    """Build the user prompt for quick single-call optimization."""
    return (
        f"Current params: {json.dumps(current_params)}\n"
        f"Performance: {json.dumps(performance)}\n"
        "Suggest optimized parameters for crypto perpetual trading."
    )
