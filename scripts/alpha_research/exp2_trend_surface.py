"""Experiment 2: vol-targeted slow trend on BTC/ETH/SOL perps (fixed parameters).

Evidence base (research/perp_edge_research.md): TSMOM H4-H8 plateau, ATR stop
alpha 2.0-3.5, but half the headline Sharpe came from per-asset grid search.
So: FIXED parameters, no tuning, cost ladder, buy&hold comparison, report MDD
as the primary deliverable (trend's reliable win is drawdown control).

Signals (each -1/0/+1, evaluated on bar close, applied next bar):
  - Donchian 24/48/96h  (mean of three breakout regimes)
  - EMA 12/48h cross
  - ROC 24h sign
Ensemble = mean of the three. Vol target 35% ann, leverage cap 2.0, 30d vol window.
Trailing ATR(14) stop at alpha x ATR from running extreme.
Costs: per-side {1.5, 3.0, 4.5} bps applied to |position change|.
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
COST_BPS = [1.5, 3.0, 4.5]

lines: list[str] = []
def out(s: str = "") -> None:
    print(s)
    lines.append(s)


def load_prices(coin: str) -> pd.DataFrame:
    rows = json.loads((DATA / f"{coin}_binance_1h.json").read_text())
    df = pd.DataFrame(rows)
    df["dt"] = pd.to_datetime(df["t"], unit="ms", utc=True)
    return df.drop_duplicates("dt").set_index("dt").sort_index()


def resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    r = df.resample(rule).agg({"o": "first", "h": "max", "l": "min", "c": "last", "v": "sum"}).dropna()
    return r


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev_c = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - prev_c).abs(), (df["l"] - prev_c).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def signals(df: pd.DataFrame, bars_per_hour: float) -> pd.Series:
    sigs = []
    # Donchian 24/48/96h
    dc = []
    for hours in (24, 48, 96):
        n = max(2, int(hours * bars_per_hour))
        hi = df["h"].rolling(n).max().shift(1)
        lo = df["l"].rolling(n).min().shift(1)
        s = pd.Series(0.0, index=df.index)
        s[df["c"] > hi] = 1.0
        s[df["c"] < lo] = -1.0
        dc.append(s.ffill().fillna(0.0))
    sigs.append(sum(dc) / len(dc))
    # EMA 12/48h
    fast = df["c"].ewm(span=max(2, int(12 * bars_per_hour)), adjust=False).mean()
    slow = df["c"].ewm(span=max(3, int(48 * bars_per_hour)), adjust=False).mean()
    sigs.append(np.sign(fast - slow))
    # ROC 24h
    n = max(1, int(24 * bars_per_hour))
    sigs.append(np.sign(df["c"] / df["c"].shift(n) - 1.0).fillna(0.0))
    return sum(sigs) / len(sigs)


def backtest(df: pd.DataFrame, ens: pd.Series, stops: pd.Series, vol_scale: pd.Series,
             cost_side: float, bars_per_year: float) -> dict:
    """Sequential loop implementing trailing ATR stops + costs on turnover."""
    pos = 0.0
    extreme = None
    rets = []
    turnovers = []
    c = df["c"].to_numpy()
    s = ens.to_numpy()
    st = stops.to_numpy()
    vs = vol_scale.to_numpy()
    for i in range(1, len(df)):
        raw = s[i - 1] * vs[i - 1]
        target = float(np.clip(raw, -LEV_CAP, LEV_CAP))
        # trailing stop check on realized path
        if pos != 0.0:
            if pos > 0:
                extreme = max(extreme, c[i])
                if c[i] <= extreme - STOPS_ALPHA_REF * st[i - 1]:
                    target = 0.0
            else:
                extreme = min(extreme, c[i])
                if c[i] >= extreme + STOPS_ALPHA_REF * st[i - 1]:
                    target = 0.0
        if np.sign(target) != np.sign(pos):
            extreme = c[i]  # reset extreme on flip/new entry
        turnover = abs(target - pos)
        r = c[i] / c[i - 1] - 1.0
        rets.append(pos * r - turnover * cost_side)
        turnovers.append(turnover)
        pos = target
    rets = np.array(rets)
    eq = np.cumprod(1.0 + rets)
    n_years = len(rets) / bars_per_year
    cagr = eq[-1] ** (1 / n_years) - 1 if n_years > 0 and eq[-1] > 0 else float("nan")
    vol = rets.std() * np.sqrt(bars_per_year)
    sharpe = (rets.mean() * bars_per_year) / vol if vol > 0 else float("nan")
    peak = np.maximum.accumulate(eq)
    mdd = ((eq - peak) / peak).min()
    return {"sharpe": sharpe, "cagr": cagr, "mdd": mdd, "vol": vol,
            "turnover_per_year": float(np.mean(turnovers) * bars_per_year),
            "rets": rets, "bpy": bars_per_year}


STOPS_ALPHA_REF = STOP_ALPHA  # module-level so the nested function can read it

out("=" * 78)
out("EXPERIMENT 2 — Vol-targeted slow trend, FIXED parameters, cost ladder")
out("=" * 78)
out("Params: ensemble(Donchian 24/48/96h, EMA12/48h, ROC24h) | vol target 35% cap 2.0x")
out(f"        trailing stop {STOP_ALPHA}xATR(14) | costs per side 1.5/3.0/4.5 bps")

for timeframe, rule, bph in [("1h", "1h", 1.0), ("4h", "4h", 0.25), ("8h", "8h", 0.125)]:
    out("\n" + "-" * 78)
    out(f"TIMEFRAME {timeframe}")
    port_rets = {}
    for coin in COINS:
        px = resample(load_prices(coin), rule)
        if len(px) < 500:
            continue
        bpy = (365 * 24) / (1 / bph) if bph != 1.0 else 365 * 24
        bpy = len(px) / (len(px) / (365 * 24 * bph)) if False else 365 * 24 * bph  # bars per year
        ens = signals(px, bph)
        atr14 = atr(px)
        daily = px["c"].resample("1D").last().pct_change().dropna()
        realized_vol = daily.rolling(30).std() * np.sqrt(365)
        rv = realized_vol.reindex(px.index, method="ffill").fillna(realized_vol.median())
        vol_scale = (VOL_TARGET / rv).clip(upper=LEV_CAP)
        # buy & hold (same vol-target frame for fairness: report both)
        bh = px["c"].pct_change().fillna(0.0)
        bh_eq = (1 + bh).cumprod()
        bh_peak = bh_eq.cummax()
        bh_mdd = ((bh_eq - bh_peak) / bh_peak).min()
        bh_vol = bh.std() * np.sqrt(bpy)
        bh_sharpe = (bh.mean() * bpy) / bh_vol if bh_vol > 0 else float("nan")
        row = []
        for cb in COST_BPS:
            m = backtest(px, ens, atr14, vol_scale, cb / 10_000, bpy)
            row.append(m)
        out(f"  {coin:>4} n={len(px):,}  B&H: Sharpe={bh_sharpe:+.2f} MDD={bh_mdd*100:+.1f}% | "
            + " | ".join(f"{cb}bps→S={m['sharpe']:+.2f} MDD={m['mdd']*100:+.1f}% CAGR={m['cagr']*100:+.1f}%"
                         for cb, m in zip(COST_BPS, row)))
        if timeframe == "8h":
            # phase stability at taker-side cost 3.0 bps — the make-or-break check
            rr = row[1]["rets"]
            bpy_ = row[1]["bpy"]
            thirds = np.array_split(rr, 3)
            ph = []
            for part in thirds:
                vol_ = part.std() * np.sqrt(bpy_)
                ph.append((part.mean() * bpy_) / vol_ if vol_ > 0 else float("nan"))
            out(f"        phase stability (3bps): Sharpe {ph[0]:+.2f} / {ph[1]:+.2f} / {ph[2]:+.2f}")

# portfolio version at 4h (equal-weight of assets, same params)
out("\n" + "-" * 78)
out("PORTFOLIO (equal-weight BTC+ETH+SOL, 4h)")
asset_rets = {}
for coin in COINS:
    px = resample(load_prices(coin), "4h")
    bph = 6.0  # 6 bars/day
    bpy = 365 * 6
    ens = signals(px, 0.25)
    atr14 = atr(px)
    daily = px["c"].resample("1D").last().pct_change().dropna()
    realized_vol = daily.rolling(30).std() * np.sqrt(365)
    rv = realized_vol.reindex(px.index, method="ffill").fillna(realized_vol.median())
    vol_scale = (VOL_TARGET / rv).clip(upper=LEV_CAP)
    for cb in COST_BPS:
        m = backtest(px, ens, atr14, vol_scale, cb / 10_000, bpy)
        asset_rets.setdefault(cb, []).append(m)
bh_port = None
for coin in COINS:
    px = resample(load_prices(coin), "4h")
    bh = px["c"].pct_change().fillna(0.0)
    bh_port = bh if bh_port is None else bh_port.add(bh, fill_value=0)
bh_port = bh_port / 3
eq = (1 + bh_port).cumprod()
peak = eq.cummax()
out(f"  B&H equal-weight portfolio: Sharpe={ (bh_port.mean()*365*6)/(bh_port.std()*np.sqrt(365*6)):+.2f} "
    f"MDD={((eq-peak)/peak).min()*100:+.1f}%")
for cb, ms in asset_rets.items():
    port_sharpe = np.mean([m["sharpe"] for m in ms])
    port_mdd = np.min([m["mdd"] for m in ms])  # rough: worst single-asset MDD (conservative note)
    port_cagr = np.mean([m["cagr"] for m in ms])
    out(f"  strategy @ {cb}bps/side: mean-asset Sharpe={port_sharpe:+.2f}  mean CAGR={port_cagr*100:+.1f}%  "
        f"(worst-asset MDD={port_mdd*100:+.1f}%)")

report_path = DATA / "exp2_trend_surface_report.md"
report_path.write_text("```\n" + "\n".join(lines) + "\n```\n")
print(f"\nSaved report -> {report_path}")
