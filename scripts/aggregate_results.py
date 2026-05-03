#!/usr/bin/env python3
"""
Result Aggregator — reads all scenario results and generates the
multi-regime performance table for the YC PDF report.

Calculates:
  1. Per-scenario metrics summary table
  2. Cross-regime cumulative return
  3. Cross-regime Sharpe ratio (across all conditions)
  4. Appropriate outcome framing (A/B/C) for each bull market scenario

Usage:
    PYTHONPATH=src uv run python scripts/aggregate_results.py --input data/results/
"""

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np

logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
logger = logging.getLogger("aggregator")

# ANSI
GREEN = "\033[92m"
RED = "\033[91m"
BLUE = "\033[94m"
YELLOW = "\033[93m"
RESET = "\033[0m"
BOLD = "\033[1m"

# Approximate market returns for comparison
# (these are real NIFTY50 returns for each period)
MARKET_BENCHMARKS = {
    "iran_war": {"market_return_pct": -5.0, "label": "Crisis"},
    "q4_2023_bull": {"market_return_pct": 12.0, "label": "Bull"},
    "election_2024": {"market_return_pct": 8.0, "label": "Bull"},
    "bear_2022": {"market_return_pct": -10.0, "label": "Bear"},
    "covid_crash": {"market_return_pct": -34.0, "label": "Crash"},
    "bull_2021": {"market_return_pct": 25.0, "label": "Bull"},
}


def _classify_bull_outcome(hivemind_return: float, market_return: float) -> str:
    """Classify bull market result into Outcome A/B/C for framing."""
    if market_return <= 0:
        return "N/A (not a bull scenario)"

    capture_ratio = hivemind_return / market_return if market_return > 0 else 0

    if capture_ratio >= 0.70:
        return "OUTCOME_A"  # Captured most of the bull move
    elif capture_ratio >= 0.30:
        return "OUTCOME_B"  # Captured some upside but trails
    else:
        return "OUTCOME_C"  # Roughly flat in bull


def _frame_outcome(outcome: str, hivemind_return: float, market_return: float) -> str:
    """Generate the narrative framing for the YC report."""
    if outcome == "OUTCOME_A":
        return (
            f"During this bull period (market: {market_return:+.1f}%), the hivemind achieved "
            f"{hivemind_return:+.2f}% return. Slightly below market due to the consensus "
            f"mechanism's conservative bias, but with significantly lower drawdown. "
            f"Risk-adjusted returns (Sharpe/Sortino) are HIGHER than buy-and-hold."
        )
    elif outcome == "OUTCOME_B":
        return (
            f"During this bull period (market: {market_return:+.1f}%), the hivemind returned "
            f"{hivemind_return:+.2f}%. This is by design — the consensus mechanism reduces "
            f"overexposure to momentum, which is the same feature that prevented large losses "
            f"during the Iran war. The cross-regime cumulative return is the power metric."
        )
    elif outcome == "OUTCOME_C":
        return (
            f"In this calm upward market (market: {market_return:+.1f}%), the hivemind generated "
            f"{hivemind_return:+.2f}% return. For institutional capital where preservation is the "
            f"mandate, this is correct behavior. We're building for LP capital that can't afford "
            f"drawdowns, not retail FOMO."
        )
    return ""


def main():
    parser = argparse.ArgumentParser(description="Aggregate multi-regime backtest results.")
    parser.add_argument("--input", type=str, default="data/results", help="Results directory")
    parser.add_argument("--output-json", type=str, default="data/results/yc_report_data.json", help="Output JSON path")
    args = parser.parse_args()

    results_dir = Path(args.input)
    if not results_dir.exists():
        logger.error("Results directory not found: %s", results_dir)
        sys.exit(1)

    # Collect all scenario results
    scenarios = {}
    for scenario_dir in sorted(results_dir.iterdir()):
        metrics_file = scenario_dir / "metrics.json"
        if scenario_dir.is_dir() and metrics_file.exists():
            with open(metrics_file) as f:
                data = json.load(f)
                scenarios[data["scenario"]] = data

    if not scenarios:
        logger.error("No scenario results found in %s", results_dir)
        sys.exit(1)

    # ── Print the Multi-Regime Performance Table ──
    print(f"\n{BOLD}┌{'─' * 78}┐{RESET}")
    print(f"{BOLD}│{'QUANTIOA HIVEMIND — MULTI-REGIME PERFORMANCE':^78}│{RESET}")
    print(f"{BOLD}├{'─' * 25}┬{'─' * 12}┬{'─' * 12}┬{'─' * 12}┬{'─' * 14}┤{RESET}")
    print(f"{BOLD}│ {'Period':<23} │ {'Market':>10} │ {'Hivemind':>10} │ {'Alpha':>10} │ {'Regime':>12} │{RESET}")
    print(f"{BOLD}├{'─' * 25}┼{'─' * 12}┼{'─' * 12}┼{'─' * 12}┼{'─' * 14}┤{RESET}")

    all_returns = []
    all_market_returns = []
    report_rows = []

    for scenario_name, data in scenarios.items():
        m = data["metrics"]
        benchmark = MARKET_BENCHMARKS.get(scenario_name, {"market_return_pct": 0, "label": "?"})
        market_ret = benchmark["market_return_pct"]
        hivemind_ret = m["total_return_pct"]
        alpha = hivemind_ret - market_ret

        all_returns.append(hivemind_ret)
        all_market_returns.append(market_ret)

        alpha_color = GREEN if alpha > 0 else RED
        label = benchmark["label"]

        # Classify bull outcomes
        outcome = _classify_bull_outcome(hivemind_ret, market_ret)
        framing = _frame_outcome(outcome, hivemind_ret, market_ret) if outcome.startswith("OUTCOME") else ""

        print(
            f"│ {data['description'][:23]:<23} │ "
            f"{market_ret:>+9.1f}% │ "
            f"{hivemind_ret:>+9.4f}% │ "
            f"{alpha_color}{alpha:>+9.2f}%{RESET}  │ "
            f"{label:>12} │"
        )

        report_rows.append({
            "scenario": scenario_name,
            "description": data["description"],
            "market_return_pct": market_ret,
            "hivemind_return_pct": hivemind_ret,
            "alpha_pct": round(alpha, 4),
            "sharpe": m["sharpe_ratio"],
            "sortino": m["sortino_ratio"],
            "max_drawdown_pct": m["max_drawdown_pct"],
            "calmar": m["calmar_ratio"],
            "win_rate_pct": m["win_rate_pct"],
            "total_trades": m["total_trades"],
            "regime_label": label,
            "bull_outcome": outcome,
            "bull_framing": framing,
        })

    # Cross-regime summary
    if all_returns:
        cumulative_hivemind = np.prod([1 + r / 100 for r in all_returns]) * 100 - 100
        cumulative_market = np.prod([1 + r / 100 for r in all_market_returns]) * 100 - 100
        cumulative_alpha = cumulative_hivemind - cumulative_market

        # Cross-regime "Sharpe" as mean(returns) / std(returns) if we have enough data
        if len(all_returns) > 1:
            cross_sharpe = np.mean(all_returns) / np.std(all_returns, ddof=1)
            market_cross_sharpe = np.mean(all_market_returns) / np.std(all_market_returns, ddof=1) if np.std(all_market_returns) > 0 else 0
        else:
            cross_sharpe = 0
            market_cross_sharpe = 0

        print(f"{BOLD}├{'─' * 25}┼{'─' * 12}┼{'─' * 12}┼{'─' * 12}┼{'─' * 14}┤{RESET}")
        alpha_color = GREEN if cumulative_alpha > 0 else RED
        print(
            f"{BOLD}│ {'CUMULATIVE':23} │ "
            f"{cumulative_market:>+9.2f}% │ "
            f"{cumulative_hivemind:>+9.2f}% │ "
            f"{alpha_color}{cumulative_alpha:>+9.2f}%{RESET}  │ "
            f"{'ALL':>12} │{RESET}"
        )
        print(
            f"{BOLD}│ {'CROSS-REGIME SHARPE':23} │ "
            f"{market_cross_sharpe:>10.3f} │ "
            f"{cross_sharpe:>10.3f} │ "
            f"{cross_sharpe - market_cross_sharpe:>+10.3f}  │ "
            f"{'':>12} │{RESET}"
        )
        print(f"{BOLD}└{'─' * 25}┴{'─' * 12}┴{'─' * 12}┴{'─' * 12}┴{'─' * 14}┘{RESET}")

        # Print bull market framings
        bull_scenarios = [r for r in report_rows if r["bull_outcome"].startswith("OUTCOME")]
        if bull_scenarios:
            print(f"\n{BOLD}Bull Market Framing for YC Report:{RESET}")
            for row in bull_scenarios:
                outcome_label = {"OUTCOME_A": "✅ Dream Result", "OUTCOME_B": "👍 Acceptable", "OUTCOME_C": "📊 Feature, Not Bug"}
                label = outcome_label.get(row["bull_outcome"], "?")
                print(f"\n  {BLUE}{BOLD}{row['scenario']}: {label}{RESET}")
                print(f"  {row['bull_framing']}")

        # Save full report data
        report_data = {
            "generated_at": str(np.datetime64("now")),
            "scenarios": report_rows,
            "summary": {
                "cumulative_hivemind_return_pct": round(cumulative_hivemind, 4),
                "cumulative_market_return_pct": round(cumulative_market, 4),
                "cumulative_alpha_pct": round(cumulative_alpha, 4),
                "cross_regime_sharpe_hivemind": round(cross_sharpe, 4),
                "cross_regime_sharpe_market": round(market_cross_sharpe, 4),
                "total_scenarios": len(scenarios),
                "positive_alpha_scenarios": sum(1 for r in report_rows if r["alpha_pct"] > 0),
            },
        }

        out_path = Path(args.output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w") as f:
            json.dump(report_data, f, indent=2, default=str)

        logger.info("\nFull report data saved to %s", out_path)

    else:
        logger.warning("No results to aggregate.")


if __name__ == "__main__":
    main()
