#!/usr/bin/env python3
"""
LIVE PITCH DEMO: Extreme Bull Scenario 2
Weekly Momentum Surge (November 1, 2023 – January 15, 2024)

Usage:
    PYTHONPATH=src python scripts/run_bull_scenario_2.py
"""

import asyncio
import logging
import sys
from pathlib import Path

GREEN = "\033[92m"
BLUE = "\033[94m"
RESET = "\033[0m"
BOLD = "\033[1m"

class DemoFormatter(logging.Formatter):
    def format(self, record):
        msg = super().format(record)
        if "AI intent" in msg or "AI wanted" in msg:
            return f"{BLUE}{BOLD}🧠 AI PM: {msg}{RESET}"
        if "ENTRY" in msg or "EXIT" in msg:
            return f"{GREEN}{BOLD}💸 TRADE: {msg}{RESET}"
        return msg

root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(DemoFormatter("%(asctime)s | %(message)s", "%H:%M:%S"))
root_logger.addHandler(handler)

logger = logging.getLogger("bull_demo_2")

async def main():
    print(f"\n{BOLD}======================================================{RESET}")
    print(f"{BOLD}  QUANTIOA DEMO: BULL SCENARIO 2 (Nov '23 - Jan '24){RESET}")
    print(f"{BOLD}======================================================{RESET}\n")

    from quantioa.engine.historical_source import HistoricalDataSource
    from quantioa.broker.paper_adapter import PaperTradingAdapter
    from quantioa.backtest.runner import BacktestRunner

    # Try to find a suitable data file
    upstox_dir = Path("data/upstox")
    data_files = list(upstox_dir.glob("*_3m_*.csv")) if upstox_dir.exists() else []
    
    if not data_files:
        # Fallback to nifty50 folder
        nifty_dir = Path("data/nifty50")
        data_files = list(nifty_dir.glob("*.csv")) if nifty_dir.exists() else []

    if not data_files:
        logger.error("No data files found in data/upstox or data/nifty50.")
        sys.exit(1)
        
    data_path = str(data_files[-1])
    
    # Isolate the requested dates
    source = HistoricalDataSource(
        file_path=data_path,
        symbol="NIFTY50",
        start_date="2023-11-01",
        end_date="2024-01-15"
    )
    logger.info(f"Loaded high-resolution 3m data: {data_path} for 2023-11-01 to 2024-01-15")

    broker = PaperTradingAdapter(initial_capital=10_000_000.0) # ₹1Cr live capital

    strategy_config = {
        "strategy_id": "demo-ai-bull-run",
        "version": "1.0.0",
        "symbol": "NIFTY50",
        "timeframe": "3m",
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
            "stop_loss": {"type": "atr_multiple", "value": 3.0}, # Wide stop for bull run
            "take_profit": {"type": "none"}, # Disabled TP for runners
            "trailing_stop": {"enabled": True, "activation_pct": 1.0, "trail_pct": 1.0},
        },
        "global_exit_gates": {
            "max_daily_drawdown_pct": 2.0,
            "max_weekly_drawdown_pct": 5.0,
        },
        "backtest_config": {
            "start_date": "2023-11-01",
            "end_date": "2024-01-15",
            "initial_capital": 10000000.0,
            "commission_model": "india_equity",
            "slippage_model": "realistic",
        },
    }

    runner = BacktestRunner(broker_adapter=broker, capital=10_000_000.0)
    
    try:
        report = await runner.run(source, strategy_config)
    except Exception as e:
        logger.error("Simulation interrupted: %s", e, exc_info=True)
        sys.exit(1)

    print(f"\n{BOLD}======================================================{RESET}")
    print(f"{BOLD}       BULL SCENARIO 2: SYSTEM PERFORMANCE{RESET}")
    print(f"{BOLD}======================================================{RESET}")

    m = report.metrics
    print(f"  Live Period:      2023-11-01 → 2024-01-15")
    print(f"  Starting Capital: ₹{report.initial_capital:,.0f}")
    ending = report.initial_capital + (report.initial_capital * m.total_return_pct / 100)
    print(f"  Ending Capital:   ₹{ending:,.0f}")
    print("-" * 54)
    print(f"{GREEN if m.total_return_pct > 0 else ''}  Net Return:       {m.total_return_pct:.2f}%{RESET}")
    print(f"  Total Trades:     {m.total_trades}")
    print(f"  Win Rate:         {m.win_rate_pct:.1f}%")
    print(f"  Profit Factor:    {m.profit_factor:.2f}")
    print(f"  Max Drawdown:     {m.max_drawdown_pct:.2f}%")
    print(f"======================================================")

    return report

if __name__ == "__main__":
    for h in root_logger.handlers[:-1]:
        root_logger.removeHandler(h)
    asyncio.run(main())
