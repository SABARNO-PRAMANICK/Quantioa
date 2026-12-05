"""Experiment 6 — Short-horizon (3-10 min) feasibility on BTC/ETH/SOL perps.

Tests the question: is it better to bet such that P/L is realised within 3-10 min
("box" / bracket trading) instead of holding trend positions for hours/days?
Data: Binance 1m klines, last ~90 days. Costs: Hyperliquid 1.5 bps maker /
4.5 bps taker per side (round trip 3 / 9 bps).

Sections:
  1) Return autocorrelation at 1..60 min  (is there mean reversion to trade?)
  2) Move-size distribution vs cost      (how big is a 3-10 min move?)
  3) Bracketed entries (momentum / mean-reversion) with TP=SL=k*sigma, H=3/10 min
  4) Bollinger mean-reversion box (enter at band pierce, exit mid / time stop)
  5) Passive box market-making (bid at 30m low, ask at 30m high, exit mid)
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path("datasets/research/minute")
COINS = ["BTC", "ETH", "SOL"]
MAKER_RT = 3.0 / 10_000   # 1.5 bps x 2
TAKER_RT = 9.0 / 10_000   # 4.5 bps x 2

lines: list[str] = []
def out(s: str = "") -> None:
    print(s)
    lines.append(s)


def load(coin: str) -> pd.DataFrame:
    rows = json.loads((DATA / f"{coin}_1m.json").read_text())
    df = pd.DataFrame(rows)
    df["dt"] = pd.to_datetime(df["t"], unit="ms", utc=True)
    return df.drop_duplicates("dt").set_index("dt").sort_index()


out("=" * 86)
out("EXPERIMENT 6 — Short-horizon (3-10 min) feasibility | 1m bars | 90 days")
out("=" * 86)
out(f"costs: maker round trip {MAKER_RT*1e4:.0f} bps | taker round trip {TAKER_RT*1e4:.0f} bps")

# ── 1) autocorrelation ────────────────────────────────────────────────────────
out("\n1) RETURN AUTOCORRELATION (1m log returns)")
out(f"{'coin':>5} " + " ".join(f"lag{h}m".rjust(8) for h in (1, 3, 5, 10, 15, 30, 60)))
ac_by_coin = {}
for coin in COINS:
    df = load(coin)
    r = np.log(df["c"]).diff().dropna().to_numpy()
    r = r[np.isfinite(r)]
    acs = []
    for lag in (1, 3, 5, 10, 15, 30, 60):
        if len(r) > lag + 100:
            acs.append(float(np.corrcoef(r[:-lag], r[lag:])[0, 1]))
        else:
            acs.append(np.nan)
    ac_by_coin[coin] = acs
    out(f"{coin:>5} " + " ".join(f"{a:>+8.3f}" for a in acs))
out("   (negative = mean-reverting at that lag; |rho| < ~0.02 is economically tiny)")

# ── 2) move sizes vs cost ────────────────────────────────────────────────────
out("\n2) ABSOLUTE MOVE SIZE PER HORIZON (bps; median / p75 / p90) vs cost")
out(f"{'coin':>5} " + "  ".join(f"H={h}m".rjust(22) for h in (3, 5, 10, 30)))
for coin in COINS:
    df = load(coin)
    c = df["c"].to_numpy()
    row = []
    for h in (3, 5, 10, 30):
        moves = np.abs(np.log(c[h:] / c[:-h])) * 1e4
        moves = moves[np.isfinite(moves)]
        row.append(f"{np.median(moves):5.1f}/{np.percentile(moves,75):5.1f}/{np.percentile(moves,90):5.1f}")
    out(f"{coin:>5} " + "  ".join(x.rjust(22) for x in row))
out(f"   cost hurdle: maker {MAKER_RT*1e4:.0f} bps / taker {TAKER_RT*1e4:.0f} bps per round trip")

# ── 3) bracketed entries ─────────────────────────────────────────────────────
def bracket_test(df: pd.DataFrame, mode: str, k: float, horizon: int) -> dict:
    """TP = SL = k * sigma_h around entry; first touch wins (SL first if same bar)."""
    c = df["c"].to_numpy(); hi = df["h"].to_numpy(); lo = df["l"].to_numpy()
    r1 = np.diff(np.log(c), prepend=np.log(c[0]))
    sigma1 = pd.Series(r1).rolling(60).std().to_numpy()
    pnl_bps, wins, n = [], 0, 0
    for i in range(60, len(df) - horizon - 1, 5):  # enter every 5 minutes
        sig = sigma1[i] * np.sqrt(horizon)
        if not np.isfinite(sig) or sig <= 0:
            continue
        r5 = np.log(c[i] / c[i - 5])
        if mode == "momentum":
            direction = 1.0 if r5 >= 0 else -1.0
        elif mode == "reversion":
            direction = -1.0 if r5 >= 0 else 1.0
        else:
            continue
        entry = c[i]
        tp = entry * (1 + direction * k * sig)
        sl = entry * (1 - direction * k * sig)
        exit_px = None
        outcome = 0
        for j in range(i + 1, i + horizon + 1):
            hit_sl = (lo[j] <= sl) if direction > 0 else (hi[j] >= sl)
            hit_tp = (hi[j] >= tp) if direction > 0 else (lo[j] <= tp)
            if hit_sl:          # conservative: stop wins ambiguous bars
                exit_px = sl; outcome = -1
                break
            if hit_tp:
                exit_px = tp; outcome = 1
                break
        if exit_px is None:
            exit_px = c[i + horizon]
            outcome = 1 if (exit_px - entry) * direction > 0 else -1
        ret_bps = direction * (exit_px / entry - 1.0) * 1e4
        pnl_bps.append(ret_bps)
        wins += 1 if outcome > 0 else 0
        n += 1
    arr = np.array(pnl_bps)
    return {"n": n, "win_rate": 100 * wins / max(n, 1), "gross_bps": float(arr.mean()) if n else 0.0,
            "trades_per_day": n / (len(df) / 1440)}


out("\n3) BRACKETED 3/10-MIN ENTRIES (TP=SL=k*sigma, first touch; gross & net bps/trade)")
out(f"{'coin':>5} {'mode':>9} {'H':>3} {'k':>4} {'n':>7} {'win%':>6} {'gross':>7} {'net_maker':>9} {'net_taker':>9} {'trades/day':>10}")
for coin in COINS:
    df = load(coin)
    for mode in ("momentum", "reversion"):
        for horizon in (3, 10):
            for k in (1.0, 2.0):
                r = bracket_test(df, mode, k, horizon)
                out(f"{coin:>5} {mode:>9} {horizon:>3} {k:>4.1f} {r['n']:>7} {r['win_rate']:>5.1f}% "
                    f"{r['gross_bps']:>+7.2f} {r['gross_bps']-MAKER_RT*1e4:>+9.2f} "
                    f"{r['gross_bps']-TAKER_RT*1e4:>+9.2f} {r['trades_per_day']:>10.0f}")

# ── 4) Bollinger mean-reversion box ──────────────────────────────────────────
def bollinger_box(df: pd.DataFrame, exit_min: int = 10) -> dict:
    c = df["c"].to_numpy(); hi = df["h"].to_numpy(); lo = df["l"].to_numpy()
    sma = pd.Series(c).rolling(60).mean().to_numpy()
    sd = pd.Series(c).rolling(60).std().to_numpy()
    pnl, n = [], 0
    i = 60
    while i < len(df) - exit_min - 1:
        if not np.isfinite(sma[i]) or sd[i] <= 0:
            i += 1; continue
        upper, lower = sma[i] + 2 * sd[i], sma[i] - 2 * sd[i]
        direction = 0
        if c[i] > upper: direction = -1.0
        elif c[i] < lower: direction = 1.0
        if direction == 0:
            i += 1; continue
        entry = c[i]
        exit_px = c[i + exit_min]
        for j in range(i + 1, i + exit_min + 1):
            if direction > 0 and hi[j] >= sma[i]:
                exit_px = sma[i]; break
            if direction < 0 and lo[j] <= sma[i]:
                exit_px = sma[i]; break
        pnl.append(direction * (exit_px / entry - 1.0) * 1e4)
        n += 1
        i += exit_min  # no overlapping positions
    arr = np.array(pnl)
    return {"n": n, "gross_bps": float(arr.mean()) if n else 0.0,
            "trades_per_day": n / (len(df) / 1440)}


out("\n4) BOLLINGER BOX MEAN-REVERSION (60m, 2σ entry, exit mid-band or 10m)")
for coin in COINS:
    r = bollinger_box(load(coin))
    out(f"{coin:>5}: n={r['n']:>6} gross={r['gross_bps']:>+7.2f} bps  "
        f"net_maker={r['gross_bps']-MAKER_RT*1e4:>+7.2f}  net_taker={r['gross_bps']-TAKER_RT*1e4:>+7.2f}  "
        f"trades/day={r['trades_per_day']:.0f}")

# ── 5) passive box market-making ─────────────────────────────────────────────
def box_mm(df: pd.DataFrame, box_min: int = 30, timeout_min: int = 30) -> dict:
    """Bid at the prior-30m low, ask at the prior-30m high; assume passive fills on touch."""
    c = df["c"].to_numpy(); hi = df["h"].to_numpy(); lo = df["l"].to_numpy()
    box_hi = pd.Series(hi).rolling(box_min).max().shift(1).to_numpy()
    box_lo = pd.Series(lo).rolling(box_min).min().shift(1).to_numpy()
    mid = pd.Series(c).rolling(box_min).mean().shift(1).to_numpy()
    pnl, n = [], 0
    i = box_min + 1
    while i < len(df) - timeout_min - 1:
        if not np.isfinite(box_lo[i]) or not np.isfinite(box_hi[i]):
            i += 1; continue
        if lo[i] <= box_lo[i]:
            entry = box_lo[i]; direction = 1.0
        elif hi[i] >= box_hi[i]:
            entry = box_hi[i]; direction = -1.0
        else:
            i += 1; continue
        exit_px = c[i + timeout_min]
        for j in range(i + 1, i + timeout_min + 1):
            if direction > 0 and hi[j] >= mid[i]:
                exit_px = mid[i]; break
            if direction < 0 and lo[j] <= mid[i]:
                exit_px = mid[i]; break
        pnl.append(direction * (exit_px / entry - 1.0) * 1e4)
        n += 1
        i += 5  # cooldown
    arr = np.array(pnl)
    return {"n": n, "gross_bps": float(arr.mean()) if n else 0.0,
            "trades_per_day": n / (len(df) / 1440)}


out("\n5) PASSIVE BOX MARKET-MAKING (bid 30m-low / ask 30m-high, exit mid or 30m; OPTIMISTIC fills)")
for coin in COINS:
    r = box_mm(load(coin))
    out(f"{coin:>5}: n={r['n']:>6} gross={r['gross_bps']:>+7.2f} bps  "
        f"net_maker={r['gross_bps']-MAKER_RT*1e4:>+7.2f}  (taker crossing not modeled)  "
        f"trades/day={r['trades_per_day']:.0f}")

out("\nVERDICT")
out("- A 3-10 min strategy must clear the round-trip cost on EVERY trade; see the move-size")
out("  distribution above versus the 3 / 9 bps hurdle. Bracketed results show the realised edge.")
out("  Passive box MM is fill-optimistic (adverse selection not modelled) — treat as an upper bound.")

report_path = DATA / "exp6_short_horizon_report.md"
report_path.write_text("```\n" + "\n".join(lines) + "\n```\n")
print(f"\nSaved report -> {report_path}")
