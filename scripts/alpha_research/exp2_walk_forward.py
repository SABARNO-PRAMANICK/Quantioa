"""Walk-forward / rolling-window validation of the 8h trend core (fixed params).

Parameters are FIXED (no fitting) — so validation = stability of the net return
series across rolling 6-month windows (step 3 months). Reports per-asset window
Sharpe distribution at 3 bps/side taker cost, plus the stitched overall Sharpe.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path("datasets/research/hyperliquid")
COINS = ["BTC", "ETH", "SOL"]
VOL_TARGET = 0.35
LEV_CAP = 2.0
STOP_ALPHA = 2.5
COST_SIDE = 3.0 / 10_000

lines: list[str] = []
def out(s: str = "") -> None:
    print(s)
    lines.append(s)


def load_prices(coin: str) -> pd.DataFrame:
    rows = json.loads((DATA / f"{coin}_binance_1h.json").read_text())
    df = pd.DataFrame(rows)
    df["dt"] = pd.to_datetime(df["t"], unit="ms", utc=True)
    return df.drop_duplicates("dt").set_index("dt").sort_index()


def signals(df: pd.DataFrame, bph: float) -> pd.Series:
    sigs, dc = [], []
    for hours in (24, 48, 96):
        n = max(2, int(hours * bph))
        hi = df["h"].rolling(n).max().shift(1)
        lo = df["l"].rolling(n).min().shift(1)
        s = pd.Series(0.0, index=df.index)
        s[df["c"] > hi] = 1.0
        s[df["c"] < lo] = -1.0
        dc.append(s.ffill().fillna(0.0))
    sigs.append(sum(dc) / len(dc))
    fast = df["c"].ewm(span=max(2, int(12 * bph)), adjust=False).mean()
    slow = df["c"].ewm(span=max(3, int(48 * bph)), adjust=False).mean()
    sigs.append(np.sign(fast - slow))
    n = max(1, int(24 * bph))
    sigs.append(np.sign(df["c"] / df["c"].shift(n) - 1.0).fillna(0.0))
    return sum(sigs) / len(sigs)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev_c = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - prev_c).abs(), (df["l"] - prev_c).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def net_returns(df: pd.DataFrame, ens: pd.Series, atr14: pd.Series, vol_scale: pd.Series) -> pd.Series:
    pos, extreme = 0.0, None
    c = df["c"].to_numpy(); s = ens.to_numpy(); st = atr14.to_numpy(); vs = vol_scale.to_numpy()
    rets = np.zeros(len(df))
    for i in range(1, len(df)):
        target = float(np.clip(s[i - 1] * vs[i - 1], -LEV_CAP, LEV_CAP))
        if pos != 0.0:
            if pos > 0:
                extreme = max(extreme, c[i])
                if c[i] <= extreme - STOP_ALPHA * st[i - 1]:
                    target = 0.0
            else:
                extreme = min(extreme, c[i])
                if c[i] >= extreme + STOP_ALPHA * st[i - 1]:
                    target = 0.0
        if np.sign(target) != np.sign(pos):
            extreme = c[i]
        turnover = abs(target - pos)
        rets[i] = pos * (c[i] / c[i - 1] - 1.0) - turnover * COST_SIDE
        pos = target
    return pd.Series(rets, index=df.index)


out("=" * 78)
out("WALK-FORWARD VALIDATION — 8h trend core, rolling 6-month windows (step 3m), 3bps/side")
out("=" * 78)

bpy = 365 * 3  # 8h bars per year
all_stitched = {}
for coin in COINS:
    px = load_prices(coin).resample("8h").agg({"o": "first", "h": "max", "l": "min", "c": "last", "v": "sum"}).dropna()
    ens = signals(px, 0.125)
    a14 = atr(px)
    daily = px["c"].resample("1D").last().pct_change().dropna()
    rv = (daily.rolling(30).std() * np.sqrt(365)).reindex(px.index, method="ffill").fillna(daily.std() * np.sqrt(365))
    vs = (VOL_TARGET / rv).clip(upper=LEV_CAP)
    rets = net_returns(px, ens, a14, vs)
    all_stitched[coin] = rets

    windows = []
    start = px.index[0] + pd.Timedelta(days=120)  # after warmup
    end = px.index[-1]
    w0 = start
    sharpes = []
    while w0 + pd.Timedelta(days=183) <= end:
        win = rets[(rets.index >= w0) & (rets.index < w0 + pd.Timedelta(days=183))]
        if len(win) > 100:
            vol = win.std() * np.sqrt(bpy)
            sharpes.append((win.mean() * bpy) / vol if vol > 0 else np.nan)
        w0 += pd.Timedelta(days=91)
    sh = np.array(sharpes)
    overall_vol = rets.std() * np.sqrt(bpy)
    overall = (rets.mean() * bpy) / overall_vol if overall_vol > 0 else np.nan
    out(f"  {coin:>4}: windows={len(sh)}  %positive={100*np.mean(sh>0):.0f}%  "
        f"mean={sh.mean():+.2f}  min={sh.min():+.2f}  max={sh.max():+.2f}  overall={overall:+.2f}")

# portfolio view: equal-weight across assets, same window logic
port = sum(all_stitched.values()) / len(all_stitched)
sh_list = []
w0 = port.index[0] + pd.Timedelta(days=120)
while w0 + pd.Timedelta(days=183) <= port.index[-1]:
    win = port[(port.index >= w0) & (port.index < w0 + pd.Timedelta(days=183))]
    if len(win) > 100:
        vol = win.std() * np.sqrt(bpy)
        sh_list.append((win.mean() * bpy) / vol if vol > 0 else np.nan)
    w0 += pd.Timedelta(days=91)
sh = np.array(sh_list)
pvol = port.std() * np.sqrt(bpy)
out(f"\n  PORTFOLIO (EW): windows={len(sh)}  %positive={100*np.mean(sh>0):.0f}%  mean={sh.mean():+.2f}  "
    f"min={sh.min():+.2f}  overall Sharpe={(port.mean()*bpy)/pvol:+.2f}")

report_path = DATA / "exp2_walk_forward_report.md"
report_path.write_text("```\n" + "\n".join(lines) + "\n```\n")
print(f"\nSaved report -> {report_path}")
