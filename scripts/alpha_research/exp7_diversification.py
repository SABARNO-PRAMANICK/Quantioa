"""Experiment 7 — does a 12-asset perp portfolio beat the 3-asset portfolio?

Same validated 8h trend engine per asset (ensemble + ADX>=15 + vol targeting +
ATR stop), same costs (3 bps/side), same window (2023-06 -> now, where all 12
coins have data). Portfolio = equal-weight average of per-asset strategy returns.
Reports Sharpe / Sortino / CAGR / MaxDD / vol for 3-asset vs 12-asset and
per-asset contribution, plus phase stability.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path("datasets/research/hyperliquid")
ALT = BASE / "alt"
COINS = ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK", "LTC", "BCH", "ARB", "OP"]
VOL_TARGET, LEV_CAP, STOP_ALPHA, COST_SIDE, ADX_MIN = 0.35, 2.0, 2.5, 3.0 / 10_000, 15
BPY = 365 * 3
WIN_START = pd.Timestamp("2023-06-01", tz="UTC")

lines: list[str] = []
def out(s: str = "") -> None:
    print(s); lines.append(s)


def load(coin: str) -> pd.DataFrame:
    path = BASE / f"{coin}_binance_1h.json"
    if not path.exists():
        path = ALT / f"{coin}_1h.json"
    df = pd.DataFrame(json.loads(path.read_text()))
    df["dt"] = pd.to_datetime(df["t"], unit="ms", utc=True)
    return df.drop_duplicates("dt").set_index("dt").sort_index()


def signals(df: pd.DataFrame) -> pd.Series:
    sigs, dc = [], []
    for h in (24, 48, 96):
        n = max(2, int(h * 0.125))
        hi = df["h"].rolling(n).max().shift(1); lo = df["l"].rolling(n).min().shift(1)
        s = pd.Series(0.0, index=df.index); s[df["c"] > hi] = 1.0; s[df["c"] < lo] = -1.0
        dc.append(s.ffill().fillna(0.0))
    sigs.append(sum(dc) / 3)
    f = df["c"].ewm(span=2, adjust=False).mean(); sl = df["c"].ewm(span=6, adjust=False).mean()
    sigs.append(np.sign(f - sl))
    sigs.append(np.sign(df["c"] / df["c"].shift(3) - 1).fillna(0.0))
    return sum(sigs) / 3


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - pc).abs(), (df["l"] - pc).abs()], axis=1).max(axis=1)
    up = df["h"] - df["h"].shift(1); dn = df["l"].shift(1) - df["l"]
    p = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    m = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    a = tr.ewm(alpha=1 / n, adjust=False).mean()
    pdi = 100 * p.ewm(alpha=1 / n, adjust=False).mean() / a.replace(0, np.nan)
    mdi = 100 * m.ewm(alpha=1 / n, adjust=False).mean() / a.replace(0, np.nan)
    return (100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)).ewm(alpha=1 / n, adjust=False).mean()


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - pc).abs(), (df["l"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def strat(coin: str) -> pd.Series:
    px = load(coin).resample("8h").agg({"o": "first", "h": "max", "l": "min", "c": "last", "v": "sum"}).dropna()
    px = px[px.index >= WIN_START]
    ens, ax, a14 = signals(px), adx(px), atr(px)
    daily = px["c"].resample("1D").last().pct_change().dropna()
    rv = (daily.rolling(30).std() * np.sqrt(365)).reindex(px.index, method="ffill").fillna(daily.std() * np.sqrt(365))
    v = (VOL_TARGET / rv).clip(upper=LEV_CAP)
    pos, ex = 0.0, None
    r = np.zeros(len(px))
    p, s, a, st, vv = px["c"].to_numpy(), ens.to_numpy(), ax.to_numpy(), a14.to_numpy(), v.to_numpy()
    for i in range(1, len(px)):
        gate = (not np.isnan(a[i - 1])) and a[i - 1] >= ADX_MIN
        t = float(np.clip(s[i - 1] * vv[i - 1], -LEV_CAP, LEV_CAP)) if gate else 0.0
        if pos != 0:
            if pos > 0:
                ex = max(ex, p[i]) if ex is not None else p[i]
                if p[i] <= ex - STOP_ALPHA * st[i - 1]: t = 0.0
            else:
                ex = min(ex, p[i]) if ex is not None else p[i]
                if p[i] >= ex + STOP_ALPHA * st[i - 1]: t = 0.0
        if np.sign(t) != np.sign(pos): ex = p[i]
        r[i] = pos * (p[i] / p[i - 1] - 1) - abs(t - pos) * COST_SIDE
        pos = t
    return pd.Series(r, index=px.index)


def stats(r: pd.Series) -> dict:
    mu = r.mean() * BPY; vol = r.std() * np.sqrt(BPY); sh = mu / vol
    down = r[r < 0].std() * np.sqrt(BPY); so = mu / down if down > 0 else np.nan
    eq = np.cumprod(1 + r.to_numpy()); cagr = eq[-1] ** (1 / (len(r) / BPY)) - 1 if eq[-1] > 0 else np.nan
    mdd = ((eq - np.maximum.accumulate(eq)) / np.maximum.accumulate(eq)).min()
    return {"sharpe": sh, "sortino": so, "cagr": cagr, "mdd": mdd, "vol": vol}


out("=" * 84)
out("EXPERIMENT 7 — 12-asset vs 3-asset trend portfolio (2023-06 -> now, 3 bps/side)")
out("=" * 84)

per_asset = {}
for c in COINS:
    try:
        per_asset[c] = strat(c)
    except FileNotFoundError:
        out(f"[{c}] missing data — excluded")
per_asset = {k: v for k, v in per_asset.items() if len(v) > 100}

df = pd.DataFrame(per_asset).dropna()
out(f"aligned 8h bars: {len(df)}  window: {df.index[0].date()} -> {df.index[-1].date()}")
out(f"\n{'asset':>5} {'Sharpe':>8} {'Sortino':>8} {'CAGR':>8} {'MaxDD':>8}")
for c in df.columns:
    m = stats(df[c])
    out(f"{c:>5} {m['sharpe']:>+8.2f} {m['sortino']:>+8.2f} {m['cagr']*100:>+7.1f}% {m['mdd']*100:>+7.1f}%")

for label, cols in (
    ("3-asset (BTC/ETH/SOL)", ["BTC", "ETH", "SOL"]),
    ("12-asset equal-weight", list(df.columns)),
    ("6-asset (BTC/ETH/SOL/XRP/DOGE/LINK)", ["BTC", "ETH", "SOL", "XRP", "DOGE", "LINK"]),
):
    cols = [c for c in cols if c in df.columns]
    port = df[cols].mean(axis=1)
    m = stats(port)
    out(f"\n{label}: Sharpe {m['sharpe']:+.2f} | Sortino {m['sortino']:+.2f} | "
        f"CAGR {m['cagr']*100:+.1f}% | MaxDD {m['mdd']*100:+.1f}% | Vol {m['vol']*100:.1f}%")
    thirds = np.array_split(port.to_numpy(), 3)
    ph = []
    for part in thirds:
        v = part.std() * np.sqrt(BPY)
        ph.append((part.mean() * BPY) / v if v > 0 else np.nan)
    out(f"   phase Sharpe: {ph[0]:+.2f} / {ph[1]:+.2f} / {ph[2]:+.2f}")

report = BASE / "exp7_diversification_report.md"
report.write_text("```\n" + "\n".join(lines) + "\n```\n")
print(f"\nSaved report -> {report}")
