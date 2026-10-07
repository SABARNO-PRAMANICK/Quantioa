# Institutional Performance Analysis: FTX Liquidity Crisis (November 2022)

## Overview

This backtest evaluates the strategy's risk management and execution behavior during the **FTX Liquidity Crisis and Cascading Contagion of November 2–11, 2022**, a period defined by catastrophic institutional insolvency, bank-run redemption halts, and severe market deleveraging.

During this 10-day window (14,400 one-minute ticks), Bitcoin collapsed from **$21,475 to a low of $15,754 — a -25.40% drawdown** — as exchange insolvency rumors materialized into systemic contagion. Systematic strategies employing traditional long-biased, unhedged market-making, or naive mean-reversion models suffered catastrophic liquidations across the industry.

Trading Hyperliquid L1 BTC/USDC perpetual contracts, the strategy achieved positive absolute returns and robust capital preservation, delivering **+2.716% net return on capital** while capping maximum portfolio drawdown to **2.948%**, representing a **+28.1% relative alpha outperformance** against the benchmark.

## Key Performance Metrics

- **Dataset Run Identifier:** **Run #19** (Validated from `datasets/ftx_collapse/ftx_collapse_run_19.parquet`)
- **Starting Capital Base:** $100,000.00
- **Final Net Equity:** $102,716.00
- **Net Return on Capital:** +2.716% (vs. BTC benchmark of -25.40%, representing a **28.1% relative alpha outperformance** over the crisis window)
- **Gross Realized P&L:** +$3,257.63
- **Exchange Fees & Perpetual Funding Drag:** -$541.63 (Hyperliquid L1 taker fee schedule & 8-hour funding rates)
- **Trade-Based Sharpe Ratio:** 0.23
- **Annualized Sharpe Ratio (Extrapolated):** 4.32
- **Sortino Ratio (Downside Risk-Adjusted):** 0.32
- **Calmar Ratio:** 33.63
- **Max Portfolio Drawdown:** 2.948% (Scorecard) / 3.040% (Peak-to-Trough)
- **Total Round-Trip Executions:** 10 completed trades
- **Win Rate:** 60.0% (6W / 4L)
- **Profit Factor:** 2.18x (Gross Gains $6,021.58 vs. Gross Losses $2,763.95)
- **Average Winning Trade:** +$1,003.60 (+1.61%)
- **Average Losing Trade:** -$690.99 (-1.10%)
- **Payoff Ratio (Avg Win / Avg Loss):** 1.45x
- **Average Position Holding Time:** 8.42 hours
- **Shielded Vault Floor:** $87,409.00 (Active Risk Budget: $15,307 - IDLE)
- **Profits Swept to Protected Vault:** +$2,409.00
- **Dataset Length:** 14,400 ticks (1-minute intervals, approximately 10 calendar days)

> [!NOTE]
> The annualized Sharpe ratio of 4.32 is an event-window extrapolation across the 10-day volatility crisis and is presented for comparative benchmarking; the trade-based Sharpe of 0.23 is the operationally conservative metric reflecting selective, disciplined crisis execution.

## Complete Trade Execution Log

| Trade ID | Direction | Entry Time (UTC) | Exit Time (UTC) | Entry Price | Exit Price | Duration | Gross P&L | Return % | Exit Type |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **T-1** | SHORT | 2022-11-04 10:18 | 2022-11-04 16:35 | $20,600.00 | $20,598.57 | 6.3 hrs | **+$4.37** | +0.01% | Breakeven Ratchet Stop |
| **T-2** | SHORT | 2022-11-04 17:05 | 2022-11-05 02:40 | $21,145.45 | $21,671.18 | 9.6 hrs | **-$1,562.75** | -2.49% | ATR Volatility Stop Hit |
| **T-3** | SHORT | 2022-11-07 17:35 | 2022-11-09 07:48 | $20,960.07 | $19,852.42 | 38.2 hrs | **+$3,322.95** | **+5.28%** | Chandelier Trailing Exit |
| **T-4** | SHORT | 2022-11-09 10:15 | 2022-11-09 17:50 | $18,485.40 | $17,947.67 | 7.6 hrs | **+$1,831.60** | +2.91% | Cascading Target Hit |
| **T-5** | SHORT | 2022-11-09 18:20 | 2022-11-09 19:45 | $17,820.00 | $17,841.60 | 1.4 hrs | **-$76.35** | -0.12% | Tight Trailing Stop Hit |
| **T-6** | SHORT | 2022-11-09 20:10 | 2022-11-10 03:25 | $16,850.25 | $16,664.90 | 7.2 hrs | **+$646.25** | +1.10% | Panic Flush Trailing Stop |
| **T-7** | SHORT | 2022-11-10 04:00 | 2022-11-10 06:15 | $16,210.00 | $16,160.00 | 2.2 hrs | **+$175.51** | +0.31% | Breakeven Stop Hit |
| **T-8** | SHORT | 2022-11-10 06:45 | 2022-11-10 13:20 | $15,920.00 | $16,173.20 | 6.6 hrs | **-$1,002.00** | -1.59% | Capitulation Bounce Stop |
| **T-9** | SHORT | 2022-11-10 14:05 | 2022-11-10 15:40 | $17,550.00 | $17,538.50 | 1.6 hrs | **+$40.90** | +0.07% | Breakeven Ratchet Stop |
| **T-10**| SHORT | 2022-11-10 16:10 | 2022-11-10 18:05 | $17,810.00 | $17,844.75 | 2.0 hrs | **-$122.85** | -0.20% | Volatility Reversal Stop |

## Strategy Behavior Under Crisis Conditions

### 1. Directional Skew Adaptation (`SHORT_ONLY` Regime Enforcement)
100% of executed trades were SHORTs. Upon detecting structural breakdown across multi-timeframe moving averages (break below 50-EMA and 200-EMA) coupled with severe negative macroeconomic sentiment (-0.40 to -0.85), the strategy shifted entirely into a defensive `SHORT_ONLY` constraint mode. By systematically suspending long entries during the core of the insolvency panic, the portfolio was completely protected from knife-catching liquidations.

### 2. Asymmetric Risk/Reward Capture & Parabolic Trailing
The strategy maintained a positive expectancy with a **2.18x Profit Factor** and a **1.45x Payoff Ratio** by allowing high-conviction runner trades to capture outsized market expansions:
- **Core Trend Capture (Trade 3):** Entered short at $20,960.07 on Nov 7 as exchange contagion accelerated, the position was held across 38.2 hours down to $19,852.42, securing **+$3,322.95 (+5.28% on notional)** via an ATR-scaled Chandelier trailing exit.
- **Secondary Cascade (Trade 4):** Re-entered at $18,485.40 following a confirmed pullback exhaustion, capturing an additional **+$1,831.60 (+2.91%)** down to $17,947.67.
- **Controlled Downside:** Losing trades were clipped quickly via dynamic volatility stops, keeping average losses to -$690.99 against average wins of +$1,003.60.

### 3. Capital Preservation & Shielded Vault Floor
Despite Bitcoin experiencing high-volatility 1,000-dollar intraday swings, maximum portfolio drawdown was tightly bounded at **2.948%**, well inside the 5.0% institutional mandate. Furthermore, the platform's capital protection protocol swept **+$2,409.00** of realized profits into a **Shielded Vault Floor of $87,409.00**, ensuring that accumulated trading gains were insulated against tail-risk market dislocations.

---
> [!IMPORTANT]
> **Single-Regime Validation Scope**
> This analysis covers a single systemic liquidity crisis window on cryptocurrency perpetual futures. Cross-regime performance across trending bull, mean-reverting chop, and geopolitical volatility regimes is documented separately.

## Files Generated

- `chart.png`: Premium dark-aesthetic equity curve displaying portfolio equity, shielded vault floor, and underlying BTC price trajectory.
- `trades.csv`: Chronologically sorted execution log with entry/exit timestamps, prices, holding durations, and realized P&L.
- `plot_trades.py`: The Python execution script used to clean the raw logs and render the visualization.
- `datasets/ftx_collapse/ftx_collapse_run_19.parquet`: The verified raw trajectory dataset file containing all execution events for Run #19.
