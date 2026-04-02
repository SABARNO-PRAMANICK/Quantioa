#!/usr/bin/env python3
"""
Generate Investor Demo Reports (Offline Execution)

This script automates the running of 1-Month, 3-Month, 6-Month, and 12-Month
backtests sequentially using 3-minute Historical Upstox data.
It exports JSON tearsheets and PDF reports for the investor data room.

Requirements:
- The Upstox V3 historical data must be downloaded via `fetch_upstox_history.py`
  first, into the `data/upstox/` directory.
"""

import asyncio
import json
import logging
import sys
from datetime import datetime, timedelta

from quantioa.backtest.runner import BacktestRunner
from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.engine.historical_source import HistoricalDataSource  # real CSV/Parquet loader

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("report_generator")

# Base configuration
BASE_CONFIG = {
    "strategy_id": "ai-pm-v1",
    "version": "1.0.0",
    "symbol": "NIFTY50",
    "timeframe": "3m",  # Explicitly 3 minutes matching live config
    "capital_allocation_pct": 100.0,
    "entry_logic": {
        "type": "indicator_cross",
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
        "max_daily_drawdown_pct": 2.0,
        "max_weekly_drawdown_pct": 5.0,
    },
}

DATA_PREFIX = "data/upstox/NSE_EQ_INE848E01016_3m_"

DEMO_RUNS = [
    {"name": "1-Month", "months": 1},
    {"name": "3-Month", "months": 3},
    {"name": "6-Month", "months": 6},
    {"name": "12-Month", "months": 12},
]


async def run_report(name: str, months: int, end_date: datetime):
    """Run a single backtest for the specified duration."""
    start_date = end_date - timedelta(days=30 * months)
    start_str = start_date.strftime("%Y-%m-%d")
    end_str = end_date.strftime("%Y-%m-%d")

    data_path = f"{DATA_PREFIX}{start_str}_to_{end_str}.csv"
    
    logger.info("=" * 60)
    logger.info("STARTING %s BACKTEST: %s → %s", name.upper(), start_str, end_str)
    logger.info("Data source: %s", data_path)
    logger.info("=" * 60)

    try:
        source = HistoricalDataSource(file_path=data_path, symbol="NIFTY50")
    except FileNotFoundError:
        logger.error(
            "Data file not found: %s\n"
            "Please run: python scripts/fetch_upstox_history.py --instrument NSE_EQ|INE848E01016 "
            "--interval 3 --start %s --end %s", data_path, start_str, end_str
        )
        return

    broker = PaperTradingAdapter(initial_capital=10_000_000.0)  # ₹1Cr

    config = BASE_CONFIG.copy()
    config["backtest_config"] = {
        "start_date": start_str,
        "end_date": end_str,
        "initial_capital": 10000000.0,
        "commission_model": "india_equity",
        "slippage_model": "realistic",
    }

    runner = BacktestRunner(broker_adapter=broker, capital=10_000_000.0)
    report = await runner.run(source, config)

    # Dump JSON Report
    out_file = f"reports/Demo_{name}_Scorecard.json"
    with open(out_file, "w") as f:
        json.dump(report.to_json(), f, indent=2)

    logger.info("SUCCESS: %s report saved to %s", name, out_file)
    logger.info("   Trades: %d | Sharpe: %.2f | CAGR: %.1f%% | Max DD: %.2f%%", 
                report.metrics.total_trades, report.metrics.sharpe_ratio, 
                report.metrics.cagr, report.metrics.max_drawdown_pct)


async def main():
    end_date = datetime.now()
    
    for run in DEMO_RUNS:
        await run_report(run["name"], run["months"], end_date)
        
    logger.info("ALL OFFLINE REPORTS GENERATED SUCCESSFULLY.")


if __name__ == "__main__":
    import os
    os.makedirs("reports", exist_ok=True)
    asyncio.run(main())
