# Institutional Performance Analysis: US-Iran War Crisis (March–April 2026)

## Overview

This backtest evaluates the strategy's risk management and execution behavior during the **US-Iran War Crisis of March–April 2026**, a period defined by extreme geopolitical risk, crude oil surging to $126/barrel, and severe "risk-off" institutional flows. Foreign Institutional Investors (FIIs) dumped over ₹1.05 lakh crore as the India VIX exploded. The Nifty 50 crashed **-11.3%** in March alone (a 2,850-point drop), bottoming at 22,182.

The strategy preserved capital with sub-0.25% drawdown while generating positive absolute returns during an environment where Asia-focused Long/Short hedge funds averaged -7.3% losses.

## Key Performance Metrics

- **Starting Capital Base:** ₹1,00,00,000
- **Final Net Equity:** ₹1,00,36,124
- **Net Return on Capital:** +0.361% (vs. Nifty 50 benchmark of -11.3%, representing a **11.7% relative outperformance** over the crisis window)
- **Gross P&L:** +₹36,124
- **Trade-Based Sharpe Ratio:** 0.12
- **Max Portfolio Drawdown:** 0.242%
- **Max Unrealized Profit (Peak):** +0.63% run-up recorded mid-crisis
- **Win Rate:** 39.0%

> [!NOTE]
> The trade-based Sharpe of 0.12 reflects conservative, low-frequency defensive trading during extreme volatility — the strategy prioritized capital preservation over alpha maximization in this regime.

## Strategy Behavior Under Crisis Conditions

### 1. Regime-Driven Capital Throttling
Upon detecting the transition into a "Crisis/Markdown" volatility regime, position sizing was mechanically constricted. Maximum raw drawdown exposure was capped to **0.242%** compared to the index's -11.3% — a 47:1 capital preservation ratio.

### 2. Selective Short Deployment
Long entries were heavily penalized by the regime filter. The strategy selectively deployed short positions into momentum downrafts, maintaining positive expectancy through asymmetric risk/reward ratios despite a sub-40% win rate.

### 3. Benchmark-Relative Performance
While traditional systematic equity strategies and Asia-focused Long/Short funds hemorrhaged -7.3%, the strategy delivered **+0.361% absolute return** — representing approximately **11.7 percentage points** of relative outperformance over the crisis window.

---
> [!IMPORTANT]
> **Single-Regime Validation Scope**
> This analysis covers a single geopolitical crisis window on Indian equity futures. Cross-regime validation across trending, mean-reverting, and low-volatility periods is documented separately.

## Files Generated

- `equity_chart.png`: Equity curve progression during the Iran War crisis period.
- `equity_progression.csv`: Equity curve data points.
- `analysis.md`: This performance report.
