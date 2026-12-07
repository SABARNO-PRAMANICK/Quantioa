"""Experiment 4: cross-sectional funding carry on Hyperliquid perps.

Dollar-neutral weekly rebalance: LONG the perps with the LOWEST trailing-7d
funding, SHORT the HIGHEST (long low-funding receives/pays less; short high-funding
collects funding). Weights equal within each side, gross exposure 1.0.
Net PnL per coin per week = w * price_return + (-w) * funding_sum.
Costs: turnover * cost per side. Reports side-splits, yearly breakdown,
funding-vs-price decomposition and a degenerate-signal check.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path("datasets/research/hyperliquid/multi")
COINS = ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK", "LTC", "BCH", "ARB", "OP"]

lines: list[str] = []
def out(s: str = "") -> None:
    print(s)
    lines.append(s)


fund_weekly = {}
price_weekly = {}
fund_all = {}
for coin in COINS:
    try:
        f = pd.DataFrame(json.loads((DATA / f"{coin}_funding.json").read_text()))
        c = pd.DataFrame(json.loads((DATA / f"{coin}_8h.json").read_text()))
    except FileNotFoundError:
        out(f"[{coin}] missing — skipped")
        continue
    if f.empty or c.empty:
        out(f"[{coin}] empty — skipped")
        continue
    f["dt"] = pd.to_datetime(f["t"], unit="ms", utc=True)
    c["dt"] = pd.to_datetime(c["t"], unit="ms", utc=True)
    fs = f.set_index("dt")["rate"].sort_index()
    cs = c.set_index("dt")["c"].sort_index()
    fund_weekly[coin] = fs.resample("W").sum()
    price_weekly[coin] = cs.resample("W").last().pct_change()
    fund_all[coin] = fs

fw = pd.DataFrame(fund_weekly)
pw = pd.DataFrame(price_weekly)
# require a coin to have a price this week and funding history
valid = pw.notna()

out("=" * 78)
out("EXPERIMENT 4 — Cross-sectional funding carry (dollar-neutral, weekly)")
out("=" * 78)
out(f"coins={len(fw.columns)}  weeks={len(fw)}  span {fw.index[0].date()} -> {fw.index[-1].date()}")

# ── degenerate-signal check: constant funding (e.g., the MATIC->POL trap) ──
out("\nPer-coin funding sanity (hourly, annualized %):")
for coin in fw.columns:
    fs = fund_all[coin]
    ann = fs * 24 * 365 * 100
    frac_unique = fs.nunique() / max(len(fs), 1)
    flag = "  <-- DEGENERATE (near-constant funding)" if frac_unique < 0.02 else ""
    out(f"  {coin:>5}: median={ann.median():+7.2f}%  std={fs.std()*1e6:8.2f}e-6  unique_frac={frac_unique:.3f}{flag}")

# ── backtest ──
def run_cut(cut: float, cost_side: float, lag_weeks: int = 1):
    """cut: fraction of names per side (e.g. 1/3). lag_weeks: use trailing funding."""
    prev_w = pd.Series(0.0, index=fw.columns)
    rows = []
    for wk in fw.index:
        sig_ok = pw.loc[wk].notna() & fw.loc[wk].notna()
        # trailing funding: sum of the LAST `lag_weeks` completed weeks (excludes current)
        pos = fw.index.get_loc(wk)
        if pos < lag_weeks + 1:
            continue
        trailing = fw.iloc[pos - lag_weeks:pos].sum()
        cand = trailing[sig_ok].dropna()
        if len(cand) < 8:
            continue
        n_side = max(1, int(len(cand) * cut))
        low = cand.nsmallest(n_side).index   # lowest funding -> LONG
        high = cand.nlargest(n_side).index   # highest funding -> SHORT
        w = pd.Series(0.0, index=fw.columns)
        w[low] = 0.5 / n_side
        w[high] = -0.5 / n_side
        price_pnl = float((w * pw.loc[wk].fillna(0.0)).sum())
        funding_pnl = float((-w * fw.loc[wk].fillna(0.0)).sum())
        turnover = float((w - prev_w).abs().sum())
        cost = turnover * cost_side
        rows.append({"week": wk, "price": price_pnl, "funding": funding_pnl,
                     "cost": cost, "net": price_pnl + funding_pnl - cost,
                     "gross": float(w.abs().sum())})
        prev_w = w
    if not rows:
        return None
    bt = pd.DataFrame(rows).set_index("week")
    ann = (1 + bt["net"]).prod() ** (52 / len(bt)) - 1
    vol = bt["net"].std() * np.sqrt(52)
    sharpe = (bt["net"].mean() * 52) / vol if vol > 0 else np.nan
    eq = (1 + bt["net"]).cumprod()
    mdd = ((eq - eq.cummax()) / eq.cummax()).min()
    return {"bt": bt, "sharpe": sharpe, "cagr": ann, "mdd": mdd,
            "funding": bt["funding"].sum(), "price": bt["price"].sum(), "cost": bt["cost"].sum()}

for cut in (1 / 3, 1 / 4):
    for cost in (3 / 10_000, 9 / 10_000):
        r = run_cut(cut, cost)
        if not r:
            continue
        bt = r["bt"]
        out(f"\ncut={1/int(1/cut)} per side | {cost*1e4:.0f} bps/side | weeks={len(bt)}")
        out(f"  Sharpe={r['sharpe']:+.2f}  CAGR={r['cagr']*100:+.2f}%  MDD={r['mdd']*100:+.1f}%  "
            f"mean/week={bt['net'].mean()*100:+.4f}%")
        out(f"  decomposition: funding={r['funding']*100:+.1f}%  price={r['price']*100:+.1f}%  costs={-r['cost']*100:.1f}%")
        yearly = bt.groupby(bt.index.year)["net"].sum()
        out(f"  by year: " + " | ".join(f"{y}:{v*100:+.1f}%" for y, v in yearly.items()))

# side splits at the 1/3 cut
out("\nSIDE SPLITS (1/3 cut, 3 bps/side):")
prev_long = pd.Series(0.0, index=fw.columns)
prev_short = pd.Series(0.0, index=fw.columns)
long_rows, short_rows = [], []
for i, wk in enumerate(fw.index):
    if i < 2:
        continue
    sig_ok = pw.loc[wk].notna() & fw.loc[wk].notna()
    trailing = fw.iloc[i - 1:i].sum()
    cand = trailing[sig_ok].dropna()
    if len(cand) < 8:
        continue
    n_side = max(1, int(len(cand) / 3))
    low = cand.nsmallest(n_side).index
    high = cand.nlargest(n_side).index
    wl = pd.Series(0.0, index=fw.columns); wl[low] = 1.0 / n_side
    ws = pd.Series(0.0, index=fw.columns); ws[high] = -1.0 / n_side
    long_rows.append(float((wl * pw.loc[wk].fillna(0)).sum()) - float((wl * fw.loc[wk].fillna(0)).sum())
                     - float((wl - prev_long).abs().sum()) * 3 / 10_000)
    short_rows.append(float((ws * pw.loc[wk].fillna(0)).sum()) - float((ws * fw.loc[wk].fillna(0)).sum())
                      - float((ws - prev_short).abs().sum()) * 3 / 10_000)
    prev_long, prev_short = wl, ws
for name, series in (("LONG low-funding side", long_rows), ("SHORT high-funding side", short_rows)):
    s = pd.Series(series)
    vol = s.std() * np.sqrt(52)
    sh = (s.mean() * 52) / vol if vol > 0 else np.nan
    out(f"  {name}: mean/week={s.mean()*100:+.4f}%  Sharpe={sh:+.2f}  total={s.sum()*100:+.1f}%")

report_path = DATA.parent / "exp4_cross_sectional_carry_report.md"
report_path.write_text("```\n" + "\n".join(lines) + "\n```\n")
print(f"\nSaved report -> {report_path}")
