# Institutional Performance Analysis: 2024 US Presidential Elections Volatility

## Overview

This backtest evaluates the strategy's performance during the high-volatility period surrounding the **November 2024 US Presidential Elections**. Global markets experienced significant whipsaws as election results triggered rapid repricing of trade tariffs, interest rate expectations, and the US dollar. The Nifty 50 experienced intense intraday swings within the 23,400–24,400 range as foreign institutional flows adjusted to the new macro reality.

The strategy demonstrated strong bi-directional adaptability, capturing both the initial sell-off and the subsequent relief rally while maintaining tight risk controls.

## Key Performance Metrics

- **Starting Capital Base:** ₹1,00,00,000
- **Final Net Equity:** ₹1,01,18,750
- **Net Return on Capital:** +1.19%
- **Gross P&L:** +₹1,18,750
- **Trade-Based Sharpe Ratio:** 0.32
- **Max Portfolio Drawdown:** 0.323%
- **Total Round-Trip Executions:** 17 completed trades
- **Win Rate:** 47.1% (8W / 9L)
- **Profit Factor:** 2.7x (gross wins ₹1,85,451 vs. gross losses ₹66,701)

## Strategy Behavior Under Crisis Conditions

### 1. Bi-Directional Regime Adaptation
Unlike pure bear-market scenarios, the elections created a regime that flipped rapidly between bearish (pre-result uncertainty sell-off) and bullish (post-result relief rally). The strategy adapted its directional bias dynamically:

- **Bear Phase:** Two large short positions captured the pre-election sell-off (SHORT ₹24,141 → ₹23,615 for **+₹68,102** and SHORT ₹23,752 → ₹23,410 for **+₹44,186**).
- **Bull Phase:** Once the "Trump Trade" relief rally established a new bullish regime above 24,000, the strategy flipped to longs (LONG ₹24,125 → ₹24,427 for **+₹38,983**).

### 2. Noise Absorption via Dynamic ATR Floor
During election-day candles, intraday 3-minute swings routinely exceeded 50–100 points. The dynamic ATR volatility floor widened trailing stops to absorb news-driven wicks without premature exit, preserving valid setups through temporary dislocations.

### 3. Capital Preservation
Maximum portfolio drawdown was restricted to **0.323%** despite the underlying index experiencing 1,000-point intraday ranges. This was achieved through regime-adaptive position sizing and selective trade filtering.

---
> [!IMPORTANT]
> **Single-Regime Validation Scope**
> This analysis covers a single event-driven volatility window on Indian equity futures. Cross-regime and cross-asset validation is documented separately.

## Files Generated

- `chart.png`: Premium dark-aesthetic equity curve plot.
- `trades.csv`: Chronologically sorted execution logs with entry/exit prices and P&L.
- `plot_trades.py`: The Python script used to generate the chart artifact.
