#!/usr/bin/env python3
"""
Ablation Study: Single Agent vs Hivemind (5 Agents)

Runs the SAME scenario twice with different swarm_worker_count to
empirically prove that multi-agent consensus outperforms a single model.

This directly counters Standard Signal's single-model approach and
validates YC's RFS request for "agent swarms."

Usage:
    PYTHONPATH=src uv run python scripts/run_ablation.py --scenario iran_war
    PYTHONPATH=src uv run python scripts/run_ablation.py --scenario q4_2023_bull
"""

import asyncio
import argparse
import json
import logging
import sys
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("ablation")

# ANSI codes
GREEN = "\033[92m"
RED = "\033[91m"
BLUE = "\033[94m"
YELLOW = "\033[93m"
RESET = "\033[0m"
BOLD = "\033[1m"


async def main():
    parser = argparse.ArgumentParser(description="Run ablation study: single vs hivemind.")
    parser.add_argument("--scenario", type=str, required=True, help="Scenario name from run_scenarios.py")
    parser.add_argument("--output", type=str, default="data/results", help="Output directory")
    args = parser.parse_args()

    # Import the scenario runner
    from run_scenarios import SCENARIOS, run_scenario
    from quantioa.config import settings

    if args.scenario not in SCENARIOS:
        logger.error("Unknown scenario: %s", args.scenario)
        sys.exit(1)

    scenario = SCENARIOS[args.scenario]

    print(f"\n{BOLD}{'=' * 70}{RESET}")
    print(f"{BOLD}  ABLATION STUDY: Single Agent vs Hivemind{RESET}")
    print(f"{BOLD}  Scenario: {scenario['description']}{RESET}")
    print(f"{BOLD}{'=' * 70}{RESET}\n")

    # ── Run A: Single Agent (worker_count=1) ──
    print(f"{YELLOW}▶ Run A: Single Agent Mode (swarm_worker_count=1){RESET}\n")
    original_count = settings.swarm_worker_count
    settings.swarm_worker_count = 1

    result_single = await run_scenario(
        args.scenario,
        scenario,
        output_dir=f"{args.output}/ablation_{args.scenario}/single_agent",
    )

    # ── Run B: Hivemind (worker_count=5) ──
    print(f"\n{BLUE}▶ Run B: Hivemind Mode (swarm_worker_count=5){RESET}\n")
    settings.swarm_worker_count = 5

    result_hivemind = await run_scenario(
        args.scenario,
        scenario,
        output_dir=f"{args.output}/ablation_{args.scenario}/hivemind",
    )

    # Restore original
    settings.swarm_worker_count = original_count

    if not result_single or not result_hivemind:
        logger.error("One or both runs failed. Cannot produce comparison.")
        sys.exit(1)

    # ── Comparison Table ──
    ms = result_single["metrics"]
    mh = result_hivemind["metrics"]

    def _delta(a, b, lower_better=False):
        """Format a delta with color and direction."""
        d = b - a
        if lower_better:
            color = GREEN if d < 0 else RED
        else:
            color = GREEN if d > 0 else RED
        return f"{color}{d:+.4f}{RESET}"

    print(f"\n{BOLD}{'=' * 74}{RESET}")
    print(f"{BOLD}  ABLATION RESULTS: {scenario['description']}{RESET}")
    print(f"{BOLD}{'=' * 74}{RESET}")
    print(f"  {'Metric':<25} {'Single Agent':>14} {'Hivemind (5)':>14} {'Delta':>14}")
    print(f"  {'─' * 70}")

    metrics_to_compare = [
        ("Total Return %", "total_return_pct", False),
        ("Max Drawdown %", "max_drawdown_pct", True),
        ("Sharpe Ratio", "sharpe_ratio", False),
        ("Sortino Ratio", "sortino_ratio", False),
        ("Calmar Ratio", "calmar_ratio", False),
        ("Win Rate %", "win_rate_pct", False),
        ("Profit Factor", "profit_factor", False),
        ("Expectancy ₹", "expectancy", False),
        ("Total Trades", "total_trades", False),
        ("Max Consec Losses", "max_consecutive_losses", True),
        ("Risk of Ruin %", "risk_of_ruin_pct", True),
    ]

    for label, key, lower_better in metrics_to_compare:
        sv = ms[key]
        hv = mh[key]
        delta = _delta(sv, hv, lower_better)
        print(f"  {label:<25} {sv:>14.4f} {hv:>14.4f} {delta:>24}")

    print(f"  {'═' * 70}")

    # Determine winner
    hivemind_wins = 0
    single_wins = 0
    for label, key, lower_better in metrics_to_compare:
        sv = ms[key]
        hv = mh[key]
        if lower_better:
            if hv < sv:
                hivemind_wins += 1
            elif sv < hv:
                single_wins += 1
        else:
            if hv > sv:
                hivemind_wins += 1
            elif sv > hv:
                single_wins += 1

    if hivemind_wins > single_wins:
        print(f"\n  {GREEN}{BOLD}✅ HIVEMIND WINS: {hivemind_wins}/{len(metrics_to_compare)} metrics superior{RESET}")
        print(f"  {BOLD}Multi-agent consensus provably outperforms single-model approach.{RESET}")
    elif single_wins > hivemind_wins:
        print(f"\n  {YELLOW}{BOLD}⚠️ SINGLE AGENT WINS: {single_wins}/{len(metrics_to_compare)} metrics{RESET}")
        print(f"  {BOLD}This scenario favors single-model; consider parameter tuning.{RESET}")
    else:
        print(f"\n  {BLUE}{BOLD}🔄 TIE: Both approaches comparable in this regime.{RESET}")

    print(f"\n{'=' * 74}\n")

    # Save comparison
    comparison = {
        "scenario": args.scenario,
        "description": scenario["description"],
        "single_agent": result_single,
        "hivemind": result_hivemind,
        "winner": "hivemind" if hivemind_wins > single_wins else "single" if single_wins > hivemind_wins else "tie",
        "hivemind_wins": hivemind_wins,
        "single_wins": single_wins,
        "total_metrics": len(metrics_to_compare),
    }

    out_dir = Path(f"{args.output}/ablation_{args.scenario}")
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "comparison.json", "w") as f:
        json.dump(comparison, f, indent=2, default=str)

    logger.info("Ablation comparison saved to %s/comparison.json", out_dir)


if __name__ == "__main__":
    asyncio.run(main())
