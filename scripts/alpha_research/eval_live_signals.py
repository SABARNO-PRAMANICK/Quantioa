"""Offline signal evaluator — IC/hit-rate/calibration for a saved live_paper run.

Usage: python eval_live_signals.py [path/to/live_paper_run_N.jsonl]

Reads trajectory records (now outcome-scoreable from any session using the
`register()`/`settle_trade` capture path) and reports, per signal class
(final decision | degradation route), the DIRECTIONAL forward returns
(SELL is sign-flipped so positive = signal was right), hit rates and
confidence-bucket calibration. Also reports data coverage — records saved
before the outcome-capture fix have null forward returns and are excluded.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

HORIZONS = ("t_1m_pct", "t_5m_pct", "t_15m_pct", "t_1h_pct")


def evaluate(path: Path) -> dict:
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def fwd(rec: dict, key: str):
        v = (rec.get("ex_post_outcomes") or {}).get("forward_returns", {}).get(key)
        if v is None:
            return None
        signal = (rec.get("multi_agent_deliberation") or {}).get("final_pm_decision")
        return (-1.0 if signal in ("SELL", "SHORT") else 1.0) * float(v)

    scoreable = [r for r in records if any(fwd(r, k) is not None for k in HORIZONS)]

    def stats(rows: list[dict]) -> dict:
        out: dict = {"n": len(rows)}
        for h in HORIZONS:
            vals = [v for v in (fwd(r, h) for r in rows) if v is not None]
            if vals:
                out[f"mean_{h}"] = round(sum(vals) / len(vals), 4)
                out[f"hit_{h}"] = round(100.0 * sum(1 for v in vals if v > 0) / len(vals), 1)
        mfes = [(r.get("ex_post_outcomes") or {}).get("max_favorable_excursion_pct") for r in rows]
        maes = [(r.get("ex_post_outcomes") or {}).get("max_adverse_excursion_pct") for r in rows]
        mfes = [float(v) for v in mfes if v is not None]
        maes = [float(v) for v in maes if v is not None]
        if mfes:
            out["mean_mfe_pct"] = round(sum(mfes) / len(mfes), 4)
            out["mean_mae_pct"] = round(sum(maes) / len(maes), 4)
        realized = [
            (r.get("ex_post_outcomes") or {}).get("realized_pnl_usd") for r in rows
        ]
        realized = [float(v) for v in realized if v is not None]
        if realized:
            out["closed_trades"] = len(realized)
            out["total_realized_usd"] = round(sum(realized), 2)
        return out

    groups: dict[str, list] = defaultdict(list)
    for r in scoreable:
        sig = (r.get("multi_agent_deliberation") or {}).get("final_pm_decision", "?")
        route = (r.get("llm_interaction") or {}).get("route_id", "?")
        groups[f"{sig}|{route}"].append(r)

    calibration = []
    for lo, hi in ((0.0, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 1.01)):
        rows = [
            r for r in scoreable
            if lo < float((r.get("multi_agent_deliberation") or {}).get("technical_confidence") or 0.0) <= hi
        ]
        if rows:
            calibration.append({"bucket": f"{lo:.2f}-{hi:.2f}", **stats(rows)})

    return {
        "file": str(path),
        "coverage": {"records": len(records), "scoreable": len(scoreable)},
        "by_signal": {k: stats(v) for k, v in sorted(groups.items())},
        "by_confidence": calibration,
    }


def main() -> None:
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        runs = sorted(Path("datasets/live_paper").glob("live_paper_run_*.jsonl"))
        if not runs:
            print("no runs found")
            return
        path = runs[-1]
    result = evaluate(path)
    print(json.dumps(result, indent=2))
    out_path = path.with_suffix(".eval.json")
    out_path.write_text(json.dumps(result, indent=2))
    print(f"\nSaved -> {out_path}")


if __name__ == "__main__":
    main()
