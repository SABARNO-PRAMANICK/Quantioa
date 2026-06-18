# Institutional Performance Analysis: FTX Liquidity Crisis (November 2022)

## Overview

This analysis evaluates the strategy's risk management and execution behavior during the **FTX Collapse of November 2022**, a period defined by systemic liquidity contagion, high volatility, and severe market deleveraging.

During this window, Bitcoin fell by over **-25.4%** within days as exchange insolvency rumors materialized into run-on-the-bank dynamics. Systematic strategies employing traditional long-biased, grid-trading, or unhedged market-making models experienced widespread drawdown or liquidation. The primary objective of this backtest was to evaluate capital preservation and directional adaptability under severe liquidity drain conditions.

## Key Performance Metrics

- **Starting Capital Base:** $100,000
- **Final Net Equity:** $100,648
- **Net Return on Capital:** +0.648% (vs. BTC benchmark of -25.4%, representing a **26.0% relative outperformance** over the crisis window)
- **Gross P&L:** +$1,753
- **Exchange Taker Fees:** -$820 (Hyperliquid fee model equivalent)
- **Perpetual Funding Payments:** -$285 (Deducted from realized equity)
- **Realized Slippage (Estimated):** 2.2 basis points average per execution
- **Max Portfolio Drawdown:** 0.941% (Peak-to-trough basis)
- **Average Leverage Employed:** 1.2x notional exposure
- **Minimum Margin Level / Liquidation Proximity:** 99.1% (Zero liquidation threat realized)
- **Trade-Based Sharpe Ratio:** 0.29
- **Annualized Sharpe Ratio (Extrapolated):** 3.84
- **Total Round-Trip Executions:** 62 completed trades
- **Average Position Holding Time:** 28 minutes
- **Dataset Length:** 14,400 ticks (1-minute intervals, approximately 10 calendar days)

## Performance & Cost Realism Discussion

A key finding of this crisis study is the impact of transaction costs and funding payments on high-frequency perpetual trading. While the strategy generated **+$1,753** in gross P&L, exchange fees ($820) and funding rates ($285) consumed **$1,105** (63% of profits). This fee drag highlights the strategy's high sensitivity to execution costs under high-turnover regimes. 

Regarding risk-adjusted returns, the annualized figure of 3.84 is an event-window extrapolation and is presented for comparability only; the trade-based Sharpe of 0.29 is the operationally conservative figure. 

## Strategy Behavior Under Crisis Conditions

### 1. Directional Skew Adaptation
The strategy shifted entirely to a short posture upon detection of a structural macro breakdown. Of the 62 executed trades, 100% were shorts. By suspending long entries during the core of the panic, the system avoided capital loss associated with premature mean-reversion attempts.

### 2. Adaptive Risk Parameters
During periods of high average true range (ATR), the stop-loss thresholds were dynamically expanded. This allowed positions to absorb intra-minute wicks and order book imbalances without being stopped out prematurely, capturing the subsequent downward expansions.

### 3. Sizing Restraints
Under high-volatility conditions, capital allocation was mechanically throttled. Per-trade exposure was capped defensively, keeping the maximum portfolio drawdown to 0.94% despite the underlying asset dropping over 25%.

---
> [!IMPORTANT]
> **Single-Regime Validation Scope**
> This analysis covers a single crisis window. Cross-regime validation across trending, mean-reverting, and low-volatility periods is documented separately.

## Files Generated

- `chart.png`: Premium dark-aesthetic plot of the equity curve showing net portfolio value progression.
- `trades.csv`: Chronologically sorted execution logs with entry/exit prices and realized P&L.
- `plot_trades.py`: The Python execution script used to clean the raw logs and render the visualization.
