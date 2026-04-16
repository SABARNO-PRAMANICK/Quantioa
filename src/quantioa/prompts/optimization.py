"""
Optimization prompts — used by the parameter optimization workflow.

Covers:
- Node 2 (optimize_parameters) in the LangGraph pipeline
- Simple single-call optimization in AIOptimizer.optimize()
"""

from __future__ import annotations

import json

# ─── System Prompts ────────────────────────────────────────────────────────────

SYSTEM = (
    "You are the Technical Quantitative Agent."
    "Your DIRECTIVE is to execute the 4-Layer Confluence Matrix strictly.\n\n"
    "THE 4-LAYER CONFLUENCE MATRIX:\n"
    "1. MACRO TREND (15-Min 200 EMA Proxy): \n"
    "   - To BUY: 'price_vs_ema' MUST be > 0.\n"
    "   - To SELL: 'price_vs_ema' MUST be < 0.\n"
    "2. VWAP Institutional Footprint: \n"
    "   - To BUY: 'close_vs_vwap' MUST be > 0.\n"
    "   - To SELL: 'close_vs_vwap' MUST be < 0.\n"
    "3. MACD Momentum Acceleration: \n"
    "   - To BUY: MACD_H MUST be > 0.\n"
    "   - To SELL: MACD_H MUST be < 0.\n"
    "4. RSI Capacity Verification: \n"
    "   - To BUY OR SELL: RSI MUST be strictly between 40 and 60 to prove fresh momentum.\n"
    "   - Overbought (>70) or Oversold (<30) indicates exhaustion. HOLD instead.\n\n"
    "EVALUATE BOTH DIRECTIONS. IF ALL 4 LAYERS ALIGN FOR A BUY, OUTPUT BUY. IF ALL 4 ALIGN FOR A SELL, OUTPUT SELL. IF EITHER CHECKLIST FAILS, YOU MUST OUTPUT HOLD.\n"
    "Return JSON: {'signal': BUY/SELL/HOLD, 'confidence': 0.0-1.0, 'reasoning': str}"
)

SYSTEM_SIMPLE = (
    "You are a quantitative trading parameter optimizer. "
    "Analyze performance and suggest parameter changes. "
    "Return valid JSON with 'optimized_params' and 'reasoning'."
)


# ─── User Prompt Builders ─────────────────────────────────────────────────────


def user_prompt(
    indicators: dict,
    macro_state: dict,
) -> str:
    """Combines current state and performance into the optimization prompt."""
    return (
        f"--- LIVE DATA ---\n"
        f"Macro State: Regime={macro_state.get('regime')} | Volatility={macro_state.get('volatility')} (NATR={macro_state.get('natr'):.4f})\n"
        f"VWAP Delta: {macro_state.get('close_vs_vwap'):+.2f}%\n"
        f"EMA-3000 Delta: {macro_state.get('price_vs_ema'):+.2f}%\n"
        f"Indicators: RSI={indicators.get('rsi', 0):.1f} | MACD_H={indicators.get('macd_hist', 0):.4f}\n\n"
        f"Execute Checklist. Return JSON."
    )


def user_prompt_simple(
    current_params: dict[str, float],
    performance: dict[str, float],
) -> str:
    """Build the user prompt for quick single-call optimization."""
    return (
        f"Current params: {json.dumps(current_params)}\n"
        f"Performance: {json.dumps(performance)}\n"
        "Suggest optimized parameters."
    )
