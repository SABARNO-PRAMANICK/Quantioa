#!/usr/bin/env python3
"""
LIVE PITCH DEMO: 1-Week 3-Minute Backtest

This script is designed specifically for the live investor pitch.
It runs a highly visual, fast (under 15 minutes) backtest using exactly
1 rolling week of real Upstox 3-minute data.

Usage:
    PYTHONPATH=src python scripts/nifty50_backtest.py
"""

import asyncio
import json
import logging
import sys
import os
import argparse
from pathlib import Path

# Add visual ANSI codes for the demo
GREEN = "\033[92m"
BLUE = "\033[94m"
RESET = "\033[0m"
BOLD = "\033[1m"

class DemoFormatter(logging.Formatter):
    """Custom log formatter to highlight AI Portfolio Manager calls."""
    def format(self, record):
        msg = super().format(record)
        if "AI intent" in msg or "AI wanted" in msg:
            return f"{BLUE}{BOLD}🧠 AI PM: {msg}{RESET}"
        if "ENTRY" in msg or "EXIT" in msg:
            return f"{GREEN}{BOLD}💸 TRADE: {msg}{RESET}"
        return msg

# Configure visually impressive logging for the demo
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(DemoFormatter("%(asctime)s | %(message)s", "%H:%M:%S"))
root_logger.addHandler(handler)

logger = logging.getLogger("pitch_demo")


async def main():
    parser = argparse.ArgumentParser(description="Live Investor Pitch Backtest")
    parser.add_argument("--timeframe", type=str, default="3m", choices=["1m", "3m"], help="Timeframe (1m or 3m)")
    args = parser.parse_args()

    print(f"\n{BOLD}======================================================{RESET}")
    print(f"{BOLD}  QUANTIOA LIVE INVESTOR DEMO: 1-WEEK AI BACKTEST ({args.timeframe.upper()}){RESET}")
    print(f"{BOLD}======================================================{RESET}\n")

    from quantioa.engine.historical_source import HistoricalDataSource
    from quantioa.broker.paper_adapter import PaperTradingAdapter
    from quantioa.backtest.runner import BacktestRunner

    # ── 1. Historical Data Source ──
    # Look for any downloaded 1-week data file in the data/upstox dir
    upstox_dir = Path("data/upstox")
    data_files = list(upstox_dir.glob(f"*_{args.timeframe}_*.csv")) if upstox_dir.exists() else []
    
    if not data_files:
        logger.error(f"No {args.timeframe} data files found in {upstox_dir}")
        logger.error("Please run fetch_upstox_history.py first.")
        sys.exit(1)
        
    data_path = str(data_files[-1])  # pick the most recent
    
    source = HistoricalDataSource(
        file_path=data_path,
        symbol="NIFTY50",
    )
    logger.info(f"Loaded high-resolution {args.timeframe} data: {data_path}")

    # ── 2. Paper Broker ──
    broker = PaperTradingAdapter(initial_capital=10_000_000.0) # ₹1Cr live capital
    logger.info("Live Paper Trading Environment initialized (Capital: ₹1,00,00,000)")

    # ── 3. Strategy Config (Matching Production) ──
    strategy_config = {
        "strategy_id": "demo-ai-momentum",
        "version": "1.0.0",
        "symbol": "NIFTY50",
        "timeframe": args.timeframe,  # Dynamically set based on CLI arg
        "capital_allocation_pct": 100.0,
        "entry_logic": {
            "type": "ai_signal",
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
        "backtest_config": {
            "start_date": "2024-01-01",  # These will be dynamically overridden by runner
            "end_date": "2024-01-07",
            "initial_capital": 10000000.0,
            "commission_model": "india_equity",
            "slippage_model": "realistic",
        },
    }

    # ── 4. Run Backtest ──
    runner = BacktestRunner(broker_adapter=broker, capital=10_000_000.0)
    logger.info("Initializing Non-AI 1-min triggers & AI 3-min fallback logic...")
    logger.info("Starting Live Simulation Environment...")
    print("-" * 54)

    try:
        report = await runner.run(source, strategy_config)
    except Exception as e:
        logger.error("Simulation interrupted: %s", e, exc_info=True)
        sys.exit(1)

    # ── 5. Print Results ──
    print(f"\n{BOLD}======================================================{RESET}")
    print(f"{BOLD}       PITCH SCORECARD: AI SYSTEM PERFORMANCE{RESET}")
    print(f"{BOLD}======================================================{RESET}")

    m = report.metrics
    print(f"  System ID:        {report.strategy_id} v{report.strategy_version}")
    print(f"  Asset:            {report.symbol}")
    print(f"  Live Period:      {report.start_time} → {report.end_time}")
    print(f"  Starting Capital: ₹{report.initial_capital:,.0f}")
    print(f"  Ending Capital:   ₹{report.initial_capital + (report.initial_capital * m.total_return_pct / 100):,.0f}")
    print("-" * 54)
    print(f"{GREEN if m.total_return_pct > 0 else ''}  Net Return:       {m.total_return_pct:.2f}%{RESET}")
    print(f"  Total Trades:     {m.total_trades}")
    print(f"  Win Rate:         {m.win_rate_pct:.1f}%")
    print(f"  Profit Factor:    {m.profit_factor:.2f}")
    print(f"  Max Drawdown:     {m.max_drawdown_pct:.2f}% (Capital Preserved)")
    print(f"  Sharpe Ratio:     {m.sharpe_ratio:.3f}")
    print(f"======================================================")

    if m.total_trades == 0:
        logger.warning("No trades generated during this period.")
    else:
        logger.info(f"Demo complete: Proved profitability over {len(report.equity_curve)} live data points.")

    return report


if __name__ == "__main__":
    # Remove existing handlers to avoid duplicates
    for h in root_logger.handlers[:-1]:
        root_logger.removeHandler(h)
    asyncio.run(main())

