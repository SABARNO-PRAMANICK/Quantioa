#!/usr/bin/env python3
"""
Multi-Scenario Backtest Runner — runs the Quantioa trading engine
against multiple market regimes and produces institutional-grade metrics.

Uses the SAME execution path as the Iran War test:
  BacktestRunner → TradingLoop → HistoricalDataSource

Produces per-scenario metrics (Sharpe, Sortino, Calmar, MDD, etc.) and
saves results to data/results/{scenario}/ for aggregation.

Usage:
    PYTHONPATH=src uv run python scripts/run_scenarios.py --scenario iran_war
    PYTHONPATH=src uv run python scripts/run_scenarios.py --scenario q4_2023_bull
    PYTHONPATH=src uv run python scripts/run_scenarios.py --all
    PYTHONPATH=src uv run python scripts/run_scenarios.py --all --output data/results/
"""

import asyncio
import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

# ANSI codes for demo output
GREEN = "\033[92m"
RED = "\033[91m"
BLUE = "\033[94m"
YELLOW = "\033[93m"
RESET = "\033[0m"
BOLD = "\033[1m"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("scenario_runner")


# ── Scenario Registry ──────────────────────────────────────────────────────────
# Each scenario maps to a data file, capital, date range, and expected character.
# The 'file_pattern' is used to locate the data file in data/upstox/.
# If the exact file isn't found, it will try a glob match.

SCENARIOS = {
    "iran_war": {
        "description": "US-Iran War Crisis (Mar-Apr 2026)",
        "file_patterns": [
            "NSE_INDEX_Nifty_50_3m_2026-03-01_to_*.csv",
            "NSE_FO_NIFTY_FUT_1m_20260301_to_20260411.csv",  # Fallback to existing
        ],
        "symbol": "NIFTY50",
        "capital": 10_000_000.0,
        "start_date": None,  # Use full file range
        "end_date": None,
        "expected_regime": "MARKDOWN / CRISIS",
        "market_direction": "CRISIS_DOWN",
        "sentiment": {
            "score": -0.70,
            "confidence": 0.90,
            "summary": (
                "Extreme bearish sentiment due to US-Iran military conflict. "
                "Global risk-off triggered aggressive FII selling across emerging "
                "markets. Brent crude spiked above $100, INR weakened sharply. "
                "NIFTY futures at steep discount. Institutional bias: SELL."
            ),
            "headlines": [
                "US launches strikes on Iranian military targets",
                "FII net sellers of ₹8,500 Cr in 3 sessions",
                "Brent crude surges past $100/bbl on supply fears",
                "RBI intervenes to defend INR at 87.50 level",
                "India VIX spikes to 28 — highest since COVID",
            ],
            "factors": {
                "domestic_macro": {"score": -0.3},
                "global_cues": {"score": -0.9},
                "sector_specific": {"score": -0.5},
                "institutional_flows": {"score": -0.8},
                "technical_context": {"score": -0.6},
            },
            "risks": [
                "Escalation to broader Middle East conflict",
                "Oil supply disruption via Strait of Hormuz",
                "Sustained FII outflows from India",
            ],
            "catalysts": [
                "Ceasefire negotiations or de-escalation signal",
                "RBI emergency rate action",
            ],
        },
    },
    "q4_2023_bull": {
        "description": "Q4 2023 AI/Tech Rally (Oct-Dec 2023)",
        "file_patterns": [
            "NSE_INDEX_Nifty_50_3m_2023-10-01_to_2023-12-31.csv",
        ],
        "symbol": "NIFTY50",
        "capital": 10_000_000.0,
        "start_date": "2023-10-01",
        "end_date": "2023-12-31",
        "expected_regime": "MARKUP / BULL",
        "market_direction": "BULL_UP",
        "sentiment": {
            "score": 0.50,
            "confidence": 0.80,
            "summary": (
                "Bullish momentum driven by AI/tech rally and strong Q2 earnings. "
                "FII flows turning positive after months of selling. RBI on hold. "
                "NIFTY approaching all-time highs with broad sectoral participation. "
                "Institutional bias: BUY on dips."
            ),
            "headlines": [
                "NIFTY50 breaks above 19,800, eyes 20,000 milestone",
                "FII net buyers of ₹12,000 Cr in October",
                "US Fed signals end of rate hike cycle",
                "IT sector rallies on strong Q2 margins and AI tailwinds",
                "India VIX at comfortable 12.5 — low fear regime",
            ],
            "factors": {
                "domestic_macro": {"score": 0.4},
                "global_cues": {"score": 0.5},
                "sector_specific": {"score": 0.6},
                "institutional_flows": {"score": 0.5},
                "technical_context": {"score": 0.5},
            },
            "risks": [
                "Geopolitical flare-up (Israel-Hamas escalation)",
                "US 10Y yield spike above 5%",
            ],
            "catalysts": [
                "Q3 earnings season — banking sector results",
                "Fed December meeting — dovish hold expected",
            ],
        },
    },
    "election_2024": {
        "description": "2024 Election Rally (Nov-Dec 2024)",
        "file_patterns": [
            "NSE_INDEX_Nifty_50_3m_2024-11-01_to_2024-12-31.csv",
        ],
        "symbol": "NIFTY50",
        "capital": 10_000_000.0,
        "start_date": "2024-11-01",
        "end_date": "2024-12-31",
        "expected_regime": "MARKUP / BULL",
        "market_direction": "BULL_UP",
        "sentiment": {
            "score": 0.45,
            "confidence": 0.75,
            "summary": (
                "Moderately bullish on post-election policy continuity and reform "
                "momentum. Markets pricing in stable governance and infrastructure "
                "spending. FII flows mixed but DII absorption strong. "
                "Institutional bias: cautiously BUY."
            ),
            "headlines": [
                "Post-election rally: NIFTY reclaims 24,000 support",
                "DII inflows hit ₹15,000 Cr monthly — record absorption",
                "Government announces ₹2L Cr infra pipeline acceleration",
                "RBI holds rates, signals easing bias for 2025",
                "Rupee stable at 83.5 — macro stability premium",
            ],
            "factors": {
                "domestic_macro": {"score": 0.5},
                "global_cues": {"score": 0.3},
                "sector_specific": {"score": 0.5},
                "institutional_flows": {"score": 0.4},
                "technical_context": {"score": 0.4},
            },
            "risks": [
                "Global rate uncertainty — Fed pushback on cuts",
                "Crude oil volatility from OPEC decisions",
            ],
            "catalysts": [
                "Budget 2025 pre-announcement hints",
                "Q3 GDP data release",
            ],
        },
    },
    "bear_2022": {
        "description": "2022 Rate Hike Bear Market (Jun 1-15 2022)",
        "file_patterns": [
            "NSE_INDEX_Nifty_50_3m_2022-06-01_to_2022-10-31.csv",
            "NSE_INDEX_Nifty_50_3m_2022-06-01_to_2022-06-30.csv",
        ],
        "symbol": "NIFTY50",
        "capital": 10_000_000.0,
        "start_date": "2022-06-01",
        "end_date": "2022-06-15",
        "expected_regime": "MARKDOWN / BEAR",
        "market_direction": "BEAR_DOWN",
        "sentiment": {
            "score": -0.40,
            "confidence": 0.85,
            "summary": (
                "Bearish sentiment on aggressive global rate hikes and inflation fears. "
                "US Fed raising 75bps per meeting. FII outflows sustained and heavy. "
                "DII providing floor but unable to reverse trend. "
                "Institutional bias: REDUCE, hedge downside."
            ),
            "headlines": [
                "Fed delivers 4th consecutive 75bps hike — terminal rate fears",
                "FII sold ₹1.5L Cr in CY2022 — worst outflow on record",
                "Inflation at 7.4% — above RBI comfort zone",
                "US 10Y yield breaches 4.25% — risk asset repricing",
                "NIFTY struggles below 200-DMA at 17,200",
            ],
            "factors": {
                "domestic_macro": {"score": -0.3},
                "global_cues": {"score": -0.6},
                "sector_specific": {"score": -0.2},
                "institutional_flows": {"score": -0.5},
                "technical_context": {"score": -0.4},
            },
            "risks": [
                "US recession risk — inverted yield curve",
                "Further RBI rate hikes hitting banking margins",
                "Energy crisis from Russia-Ukraine conflict",
            ],
            "catalysts": [
                "Fed pivot signal — any dovish language",
                "Q2 earnings — resilient domestic demand",
            ],
        },
    },
}


def _find_data_file(patterns: list[str], data_dir: str = "data/upstox") -> str | None:
    """Search for a data file matching any of the given patterns."""
    base = Path(data_dir)
    if not base.exists():
        return None
    for pattern in patterns:
        matches = sorted(base.glob(pattern))
        if matches:
            return str(matches[-1])
    return None



async def run_scenario(
    scenario_name: str,
    scenario: dict,
    output_dir: str = "data/results",
) -> dict | None:
    """Run a single backtest scenario and return results."""
    from quantioa.engine.historical_source import HistoricalDataSource
    from quantioa.broker.paper_adapter import PaperTradingAdapter
    from quantioa.backtest.runner import BacktestRunner

    print(f"\n{BOLD}{'=' * 60}{RESET}")
    print(f"{BOLD}  SCENARIO: {scenario['description']}{RESET}")
    print(f"{BOLD}  Expected Regime: {scenario['expected_regime']}{RESET}")
    print(f"{BOLD}{'=' * 60}{RESET}\n")

    # Find data file
    data_path = _find_data_file(scenario["file_patterns"])
    if not data_path:
        logger.error(
            "No data file found for %s. Expected patterns: %s",
            scenario_name, scenario["file_patterns"],
        )
        logger.error(
            "Run: uv run python scripts/fetch_upstox_history.py --scenario %s",
            scenario_name,
        )
        return None

    logger.info("Using data file: %s", data_path)

    # Create data source
    source = HistoricalDataSource(
        file_path=data_path,
        symbol=scenario["symbol"],
        start_date=scenario.get("start_date"),
        end_date=scenario.get("end_date"),
    )

    # Create broker and runner
    capital = scenario["capital"]
    broker = PaperTradingAdapter(initial_capital=capital)
    runner = BacktestRunner(broker_adapter=broker, capital=capital)

    # Determine trade lot sizing just like the main API, 
    # to avoid the AI trading 1 singular share on a 1 crore account.
    trade_qty = 975 # Default for ~15% margin on NIFTY index
    
    # Strategy config — matches the Iran war test (nifty50_backtest.py)
    strategy_config = {
        "strategy_id": f"regime-{scenario_name}",
        "version": "1.0.0",
        "symbol": scenario["symbol"],
        "timeframe": "3m",
        "trade_qty": trade_qty,
        "capital_allocation_pct": 100.0,
        "entry_logic": {
            "type": "custom",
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
            "start_date": scenario.get("start_date") or "2000-01-01",
            "end_date": scenario.get("end_date") or "2100-01-01",
            "initial_capital": capital,
            "commission_model": "india_equity",
            "slippage_model": "realistic",
        },
    }

    # Execute
    logger.info("Starting BacktestRunner...")
    try:
        report = await runner.run(
            source,
            strategy_config,
            sentiment_preseed=scenario.get("sentiment"),
        )
    except Exception as e:
        logger.error("Scenario %s failed: %s", scenario_name, e, exc_info=True)
        return None

    m = report.metrics

    # Print scorecard
    color = GREEN if m.total_return_pct > 0 else RED
    print(f"\n{BOLD}{'─' * 60}{RESET}")
    print(f"{BOLD}  SCORECARD: {scenario['description']}{RESET}")
    print(f"{'─' * 60}")
    print(f"  Period:           {report.start_time} → {report.end_time}")
    print(f"  Starting Capital: ₹{capital:,.0f}")
    print(f"  Ending Capital:   ₹{capital + (capital * m.total_return_pct / 100):,.0f}")
    print(f"{'─' * 60}")
    print(f"  {color}Net Return:       {m.total_return_pct:+.4f}%{RESET}")
    print(f"  Total Trades:     {m.total_trades}")
    print(f"  Win Rate:         {m.win_rate_pct:.1f}%")
    print(f"  Profit Factor:    {m.profit_factor:.2f}")
    print(f"  Max Drawdown:     {m.max_drawdown_pct:.4f}%")
    print(f"  Sharpe Ratio:     {m.sharpe_ratio:.3f}")
    print(f"  Sortino Ratio:    {m.sortino_ratio:.3f}")
    print(f"  Calmar Ratio:     {m.calmar_ratio:.3f}")
    print(f"  Risk of Ruin:     {m.risk_of_ruin_pct:.2f}%")
    print(f"{'─' * 60}")
    print(f"  Expected Regime:  {scenario['expected_regime']}")
    print(f"{'=' * 60}\n")

    # Save results
    out_dir = Path(output_dir) / scenario_name
    out_dir.mkdir(parents=True, exist_ok=True)

    # Metrics JSON
    _sent = scenario.get("sentiment", {})
    metrics_data = {
        "scenario": scenario_name,
        "description": scenario["description"],
        "expected_regime": scenario["expected_regime"],
        "market_direction": scenario["market_direction"],
        "capital": capital,
        "start_time": str(report.start_time),
        "end_time": str(report.end_time),
        "sentiment_preseed": {
            "score": _sent.get("score", 0.0),
            "confidence": _sent.get("confidence", 0.0),
            "summary": _sent.get("summary", "No sentiment data"),
        },
        "metrics": {
            "total_return_pct": round(m.total_return_pct, 4),
            "cagr": round(m.cagr, 4),
            "sharpe_ratio": round(m.sharpe_ratio, 4),
            "sortino_ratio": round(m.sortino_ratio, 4),
            "max_drawdown_pct": round(m.max_drawdown_pct, 4),
            "calmar_ratio": round(m.calmar_ratio, 4),
            "win_rate_pct": round(m.win_rate_pct, 2),
            "profit_factor": round(m.profit_factor, 4),
            "expectancy": round(m.expectancy, 2),
            "total_trades": m.total_trades,
            "max_consecutive_losses": m.max_consecutive_losses,
            "risk_of_ruin_pct": round(m.risk_of_ruin_pct, 2),
        },
    }

    with open(out_dir / "metrics.json", "w") as f:
        json.dump(metrics_data, f, indent=2, default=str)

    # Equity curve CSV
    if report.equity_curve:
        import pandas as pd
        eq_df = pd.DataFrame([
            {"timestamp": k, "equity": v}
            for k, v in report.equity_curve.items()
        ])
        eq_df.to_csv(out_dir / "equity_curve.csv", index=False)

    logger.info("Results saved to %s/", out_dir)
    return metrics_data


async def main():
    parser = argparse.ArgumentParser(
        description="Run multi-regime backtests for YC report.",
    )
    parser.add_argument("--scenario", type=str, help="Scenario name or comma-separated list")
    parser.add_argument("--all", action="store_true", help="Run all scenarios")
    parser.add_argument("--output", type=str, default="data/results", help="Output directory")

    args = parser.parse_args()

    if args.all:
        scenarios_to_run = list(SCENARIOS.items())
    elif args.scenario:
        names = [s.strip() for s in args.scenario.split(",")]
        scenarios_to_run = []
        for name in names:
            if name in SCENARIOS:
                scenarios_to_run.append((name, SCENARIOS[name]))
            else:
                logger.error("Unknown scenario: %s. Available: %s", name, ", ".join(SCENARIOS.keys()))
                sys.exit(1)
    else:
        parser.print_help()
        print(f"\n{YELLOW}Available scenarios:{RESET}")
        for name, s in SCENARIOS.items():
            print(f"  {BOLD}{name:20s}{RESET} — {s['description']}")
        sys.exit(1)

    # Run all requested scenarios
    results = {}
    for name, scenario in scenarios_to_run:
        result = await run_scenario(name, scenario, args.output)
        if result:
            results[name] = result

    # Print combined summary
    if len(results) > 1:
        print(f"\n{BOLD}{'=' * 80}{RESET}")
        print(f"{BOLD}  COMBINED MULTI-REGIME PERFORMANCE SUMMARY{RESET}")
        print(f"{BOLD}{'=' * 80}{RESET}")
        print(f"{'Scenario':<25} {'Return':>10} {'Max DD':>10} {'Sharpe':>10} {'Trades':>8} {'Win%':>8}")
        print(f"{'─' * 80}")

        for name, r in results.items():
            m = r["metrics"]
            ret = m["total_return_pct"]
            color = GREEN if ret > 0 else RED
            print(
                f"  {name:<23} {color}{ret:>+9.4f}%{RESET} "
                f"{m['max_drawdown_pct']:>9.4f}% "
                f"{m['sharpe_ratio']:>9.3f} "
                f"{m['total_trades']:>7d} "
                f"{m['win_rate_pct']:>7.1f}%"
            )

        print(f"{'=' * 80}\n")

        # Save combined results
        combined_path = Path(args.output) / "combined_results.json"
        with open(combined_path, "w") as f:
            json.dump(results, f, indent=2, default=str)
        logger.info("Combined results saved to %s", combined_path)


if __name__ == "__main__":
    asyncio.run(main())
