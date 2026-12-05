"""Experiment 5: ADX regime filter on the 8h trend core.

The live whipsaw (short -> long after a rally) is the known cost of an always-on
trend signal. Classic remedy: only hold the trend when ADX says the market is
trending (otherwise stay flat). Test fixed thresholds; report Sharpe/MDD/CAGR,
turnover, and the number of direction flips (= whipsaw events) per year.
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
COST = 3.0 / 10_000
ADX_THRESHOLDS = [0, 15, 20, 25, 30]

lines: list[str] = []
def out(s: str = "") -> None:
    print(s)
    lines.append(s)


def load(coin: str) -> pd.DataFrame:
    rows = json.loads((DATA / f"{coin}_binance_1h.json").read_text())
    df = pd.DataFrame(rows)
    df["dt"] = pd.to_datetime(df["t"], unit="ms", utc=True)
    return df.drop_duplicates("dt").set_index("dt").sort_index()


def signals(df: pd.DataFrame) -> pd.Series:
    sigs, dc = [], []
    for hours in (24, 48, 96):
        n = max(2, int(hours * 0.125))
        hi = df["h"].rolling(n).max().shift(1)
        lo = df["l"].rolling(n).min().shift(1)
        s = pd.Series(0.0, index=df.index)
        s[df["c"] > hi] = 1.0
        s[df["c"] < lo] = -1.0
        dc.append(s.ffill().fillna(0.0))
    sigs.append(sum(dc) / len(dc))
    fast = df["c"].ewm(span=max(2, int(12 * 0.125)), adjust=False).mean()
    slow = df["c"].ewm(span=max(3, int(48 * 0.125)), adjust=False).mean()
    sigs.append(np.sign(fast - slow))
    n = max(1, int(24 * 0.125))
    sigs.append(np.sign(df["c"] / df["c"].shift(n) - 1.0).fillna(0.0))
    return sum(sigs) / len(sigs)


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev_c = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - prev_c).abs(), (df["l"] - prev_c).abs()], axis=1).max(axis=1)
    up = df["h"] - df["h"].shift(1)
    down = df["l"].shift(1) - df["l"]
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)
    atr = tr.ewm(alpha=1 / n, adjust=False).mean()
    pdi = 100 * plus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr.replace(0, np.nan)
    mdi = 100 * minus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr.replace(0, np.nan)
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev_c = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - prev_c).abs(), (df["l"] - prev_c).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def backtest(df, ens, adx_series, atr14, vol_scale, thresh: float):
    pos, extreme = 0.0, None
    c = df["c"].to_numpy(); s = ens.to_numpy(); a = adx_series.to_numpy()
    st = atr14.to_numpy(); vs = vol_scale.to_numpy()
    rets = np.zeros(len(df))
    flips = 0
    prev_sign = 0
    for i in range(1, len(df)):
        gate = (a[i - 1] >= thresh) if thresh > 0 and not np.isnan(a[i - 1]) else (True if thresh == 0 else False)
        target = float(np.clip(s[i - 1] * vs[i - 1], -LEV_CAP, LEV_CAP)) if gate else 0.0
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
        sign = int(np.sign(target))
        if sign != 0 and prev_sign != 0 and sign != prev_sign:
            flips += 1
        if sign != 0:
            prev_sign = sign
        turnover = abs(target - pos)
        rets[i] = pos * (c[i] / c[i - 1] - 1.0) - turnover * COST
        pos = target
    bpy = 365 * 3
    n_years = len(rets) / bpy
    eq = np.cumprod(1 + rets)
    vol = rets.std() * np.sqrt(bpy)
    sharpe = (rets.mean() * bpy) / vol if vol > 0 else np.nan
    mdd = ((eq - np.maximum.accumulate(eq)) / np.maximum.accumulate(eq)).min()
    cagr = eq[-1] ** (1 / max(n_years, 1e-9)) - 1 if eq[-1] > 0 else np.nan
    return {"sharpe": sharpe, "cagr": cagr, "mdd": mdd, "flips_per_year": flips / max(n_years, 1e-9), "rets": rets}


out("=" * 84)
out("EXPERIMENT 5 — ADX regime filter on the 8h trend core (3bps/side) ")
out("=" * 84)
out(f"{'asset':>5} {'ADX>=':>6} {'Sharpe':>8} {'CAGR':>8} {'MDD':>8} {'flips/yr':>9}")
port_by_thresh: dict[float, list] = {t: [] for t in ADX_THRESHOLDS}

for coin in COINS:
    px = load(coin).resample("8h").agg({"o": "first", "h": "max", "l": "min", "c": "last", "v": "sum"}).dropna()
    ens = signals(px)
    ax = adx(px)
    a14 = atr(px)
    daily = px["c"].resample("1D").last().pct_change().dropna()
    rv = (daily.rolling(30).std() * np.sqrt(365)).reindex(px.index, method="ffill").fillna(daily.std() * np.sqrt(365))
    vs = (VOL_TARGET / rv).clip(upper=LEV_CAP)
    for t in ADX_THRESHOLDS:
        r = backtest(px, ens, ax, a14, vs, t)
        port_by_thresh[t].append(r["rets"])
        out(f"{coin:>5} {t:>6} {r['sharpe']:>+8.2f} {r['cagr']*100:>+7.1f}% {r['mdd']*100:>+7.1f}% {r['flips_per_year']:>9.1f}")
    out("-" * 84)

out("\nEQUAL-WEIGHT PORTFOLIO:")
out(f"{'ADX>=':>6} {'Sharpe':>8} {'CAGR':>8} {'MDD':>8}")
for t in ADX_THRESHOLDS:
    n = min(len(x) for x in port_by_thresh[t])
    port = sum(x[-n:] for x in port_by_thresh[t]) / len(port_by_thresh[t])
    bpy = 365 * 3
    vol = port.std() * np.sqrt(bpy)
    sharpe = (port.mean() * bpy) / vol if vol > 0 else np.nan
    eq = np.cumprod(1 + port)
    mdd = ((eq - np.maximum.accumulate(eq)) / np.maximum.accumulate(eq)).min()
    cagr = eq[-1] ** (1 / (len(port) / bpy)) - 1 if eq[-1] > 0 else np.nan
    out(f"{t:>6} {sharpe:>+8.2f} {cagr*100:>+7.1f}% {mdd*100:>+7.1f}%")

report_path = DATA / "exp5_trend_adx_filter_report.md"
report_path.write_text("```\n" + "\n".join(lines) + "\n```\n")
print(f"\nSaved report -> {report_path}")
