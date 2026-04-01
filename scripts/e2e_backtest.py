#!/usr/bin/env python3
"""
End-to-End Backtest — SyntheticDataSource → BacktestRunner → Report

Validates the full pipeline:
  1. SyntheticDataSource generates 500 GBM candles
  2. BacktestRunner feeds them through TradingLoop
  3. TradingLoop processes indicators, signals, risk, execution via PaperAdapter
  4. MetricsCalculator produces institutional-grade metrics
  5. BacktestReport is printed as JSON
"""

import asyncio
import json
import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("e2e_backtest")


async def main():
    from quantioa.engine.data_source import SyntheticDataSource
    from quantioa.broker.paper_adapter import PaperTradingAdapter
    from quantioa.backtest.runner import BacktestRunner

    # ── 1. Synthetic Data Source (1000 GBM candles, 5-minute, ~3.5 trading days) ──
    source = SyntheticDataSource({
        "symbol": "NIFTY50-SYN",
        "num_ticks": 1000,
        "initial_price": 22000.0,
        "volatility": 0.015,
        "drift": 0.00005,
        "start_time": "2024-01-02 09:15:00",
        "interval_seconds": 300,  # 5-minute candles
    })
    logger.info("SyntheticDataSource configured: 1000 ticks (5min), NIFTY50-SYN")

    # ── 2. Paper Broker ──
    broker = PaperTradingAdapter(initial_capital=100_000.0)
    logger.info("PaperTradingAdapter initialized with ₹100,000")

    # ── 3. Strategy Config ──
    strategy_config = {
        "strategy_id": "e2e-mean-rev",
        "version": "1.0.0",
        "symbol": "NIFTY50-SYN",
        "timeframe": "1m",
        "capital_allocation_pct": 100.0,
        "entry_logic": {
            "type": "mean_reversion",
            "params": {
                "rsi_oversold": 30,
                "rsi_overbought": 70,
                "min_confidence": 0.5,
            },
            "filters": {
                "volume_min_multiplier": 1.0,
                "regime_allowed": ["LOW", "NORMAL", "HIGH", "EXTREME"],
            },
        },
        "risk_management": {
            "risk_per_trade_pct": 1.0,
            "max_positions": 3,
            "position_sizing": "kelly",
            "stop_loss": {"type": "atr_multiple", "value": 2.0},
            "take_profit": {"type": "atr_multiple", "value": 3.0},
            "trailing_stop": {"enabled": True, "activation_pct": 1.5, "trail_pct": 1.0},
        },
        "global_exit_gates": {
            "max_daily_drawdown_pct": 5.0,
            "max_weekly_drawdown_pct": 10.0,
        },
        "backtest_config": {
            "start_date": "2024-01-02",
            "end_date": "2024-01-02",
            "initial_capital": 100000.0,
            "commission_model": "india_equity",
            "slippage_model": "realistic",
        },
    }

    # ── 4. Run Backtest ──
    runner = BacktestRunner(broker_adapter=broker, capital=100_000.0)
    logger.info("Starting BacktestRunner...")

    try:
        report = await runner.run(source, strategy_config)
    except Exception as e:
        logger.error("Backtest failed: %s", e, exc_info=True)
        sys.exit(1)

    # ── 5. Print Results ──
    print("\n" + "=" * 60)
    print("          E2E BACKTEST REPORT")
    print("=" * 60)

    report_json = report.to_json()
    print(json.dumps(report_json, indent=2))

    m = report.metrics
    print("\n" + "-" * 60)
    print("  QUANTITATIVE METRICS SCORECARD")
    print("-" * 60)
    print(f"  Run ID:           {report.run_id}")
    print(f"  Symbol:           {report.symbol}")
    print(f"  Period:           {report.start_time} → {report.end_time}")
    print(f"  Initial Capital:  ₹{report.initial_capital:,.0f}")
    print()
    print(f"  Total Return:     {m.total_return_pct:.2f}%")
    print(f"  CAGR:             {m.cagr:.2f}%")
    print(f"  Sharpe Ratio:     {m.sharpe_ratio:.3f}")
    print(f"  Sortino Ratio:    {m.sortino_ratio:.3f}")
    print(f"  Max Drawdown:     {m.max_drawdown_pct:.2f}%")
    print(f"  Calmar Ratio:     {m.calmar_ratio:.3f}")
    print()
    print(f"  Total Trades:     {m.total_trades}")
    print(f"  Win Rate:         {m.win_rate_pct:.1f}%")
    print(f"  Profit Factor:    {m.profit_factor:.2f}")
    print(f"  Expectancy:       ₹{m.expectancy:.2f}")
    print(f"  Max Consec Loss:  {m.max_consecutive_losses}")
    print(f"  Risk of Ruin:     {m.risk_of_ruin_pct:.2f}%")
    print()
    print(f"  Equity Points:    {len(report.equity_curve)}")
    print(f"  Trades Recorded:  {len(report.trades)}")
    print("=" * 60)

    if m.total_trades == 0:
        logger.warning("No trades were generated. The signal generator may need tuning for this GBM scenario.")
    else:
        logger.info("E2E backtest completed successfully with %d trades.", m.total_trades)

    return report


if __name__ == "__main__":
    asyncio.run(main())
