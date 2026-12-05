"""Experiment 1: extreme-negative funding -> long, 24h hold.

Variant A (our venue mechanic): Hyperliquid HOURLY funding signal + Binance 1h prices.
Variant B (paper fidelity)     : Binance 8h funding signal      + Binance 1h prices.
   (Memon et al. 2026: bottom-decile 180d funding -> +0.506% mean 24h return.)

Tests per variant/scope: conditional vs unconditional mean, Welch t vs middle state,
%positive/binomial, HAC(24) regression with prior-24h control, 3-phase split,
episode clustering (>=24h apart), top-5 exclusion, top-decile symmetry, cost netting.
"""
from __future__ import annotations

import json
from bisect import bisect_left, insort
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
import statsmodels.api as sm

DATA = Path("datasets/research/hyperliquid")
COINS = ["BTC", "ETH", "SOL"]
WINDOW_DAYS = 180
DECILE = 10.0

lines: list[str] = []
def out(s: str = "") -> None:
    print(s)
    lines.append(s)


def load_price(coin: str) -> pd.DataFrame:
    rows = json.loads((DATA / f"{coin}_binance_1h.json").read_text())
    df = pd.DataFrame(rows)
    df["dt"] = pd.to_datetime(df["t"], unit="ms", utc=True)
    return df.drop_duplicates("dt").sort_values("dt").reset_index(drop=True)


def load_funding(coin: str, variant: str) -> pd.DataFrame:
    fname = f"{coin}_funding.json" if variant == "A" else f"{coin}_binance_funding.json"
    rows = json.loads((DATA / fname).read_text())
    df = pd.DataFrame(rows)
    df["dt"] = pd.to_datetime(df["t"], unit="ms", utc=True)
    return df.drop_duplicates("dt").sort_values("dt").reset_index(drop=True)


def build(coin: str, variant: str, prices: pd.DataFrame, funding: pd.DataFrame) -> pd.DataFrame:
    close_map = prices.set_index("dt")["c"]
    df = funding.sort_values("dt").reset_index(drop=True)
    df["dt"] = df["dt"].dt.floor("1h")  # HL funding stamps carry ms offsets — snap to the hour
    df = df.drop_duplicates("dt")
    df["close"] = close_map.reindex(df["dt"]).values
    df["close_fwd24"] = close_map.reindex(df["dt"] + pd.Timedelta(hours=24)).values
    df = df.dropna(subset=["close", "close_fwd24"]).reset_index(drop=True)
    df["r24"] = df["close_fwd24"] / df["close"] - 1.0
    df["r24_prior"] = df["close"] / df["close"].shift(24) - 1.0
    return df


def trailing_rank(rates: np.ndarray, window_n: int) -> np.ndarray:
    """Ex-ante mid-rank percentile of each rate within the trailing window (current excluded)."""
    pct = np.full(len(rates), np.nan)
    window: list[float] = []
    lo = 0
    for i in range(len(rates)):
        cutoff = i - window_n
        while lo < min(i, cutoff + 1) and lo < i:
            old = rates[lo]
            pos = bisect_left(window, old)
            if pos < len(window) and window[pos] == old:
                window.pop(pos)
            lo += 1
        if len(window) >= window_n * 0.9:
            below = bisect_left(window, rates[i])
            equal = 0
            j = below
            while j < len(window) and window[j] == rates[i]:
                equal += 1
                j += 1
            pct[i] = (below + 0.5 * equal) / len(window) * 100.0
        insort(window, rates[i])
    return pct


def run_scope(scope: str, sub: pd.DataFrame, window_n: int, cost_rt: float, hours_per_day: int) -> None:
    out("\n" + "-" * 78)
    out(f"SCOPE: {scope}   n={len(sub):,}")
    base = sub.dropna(subset=["rank_pct"])
    if len(base) < 500:
        out("  insufficient warm-window data — skipped")
        return

    uncond = base["r24"].mean()
    bottom = base[base["rank_pct"] <= DECILE]
    middle = base[(base["rank_pct"] > 40) & (base["rank_pct"] < 60)]
    top = base[base["rank_pct"] >= 100 - DECILE]
    ann = bottom["rate"] * hours_per_day * 365 * 100

    out(f"  unconditional mean 24h return      : {uncond*100:+.4f}%  (n={len(base):,})")
    out(f"  bottom-decile mean 24h return      : {bottom['r24'].mean()*100:+.4f}%  (n={len(bottom):,})")
    out(f"  bottom-decile median annual funding: {ann.median():+.2f}%  (sanity: should be clearly negative)")
    out(f"  middle (40-60) mean 24h return     : {middle['r24'].mean()*100:+.4f}%  (n={len(middle):,})")
    out(f"  top-decile mean 24h return         : {top['r24'].mean()*100:+.4f}%  (n={len(top):,})")
    out(f"  bottom vs middle difference        : {(bottom['r24'].mean()-middle['r24'].mean())*100:+.4f}%")
    if len(bottom) > 10 and len(middle) > 10:
        t, p = stats.ttest_ind(bottom["r24"], middle["r24"], equal_var=False)
        out(f"  Welch t-test (bottom vs middle)    : t={t:+.2f}  p={p:.2e}")
    pos = (bottom["r24"] > 0).sum()
    if len(bottom) > 10:
        pz = stats.binomtest(int(pos), len(bottom), 0.5).pvalue
        out(f"  %positive in bottom decile         : {pos/len(bottom)*100:.1f}%  (binom p={pz:.2e})")

    reg = base.dropna(subset=["r24_prior"]).copy()
    reg["D"] = (reg["rank_pct"] <= DECILE).astype(float)
    X = sm.add_constant(reg[["D", "r24_prior"]])
    m = sm.OLS(reg["r24"], X).fit(cov_type="HAC", cov_kwds={"maxlags": 24})
    out(f"  HAC(24) r24 ~ D_bottom + r24_prior : coef_D={m.params['D']*100:+.4f}%  "
        f"t={m.tvalues['D']:+.2f}  p={m.pvalues['D']:.2e}   (prior-24h coef="
        f"{m.params['r24_prior']*100:+.2f}%, t={m.tvalues['r24_prior']:+.2f})")

    base2 = base.sort_values("dt").reset_index(drop=True)
    third = len(base2) // 3
    ph_means = []
    for ph in (base2.iloc[:third], base2.iloc[third:2*third], base2.iloc[2*third:]):
        b = ph[ph["rank_pct"] <= DECILE]
        ph_means.append(b["r24"].mean() * 100 if len(b) else float("nan"))
    out(f"  phase split (3 thirds) bottom mean : {ph_means[0]:+.4f}% / {ph_means[1]:+.4f}% / {ph_means[2]:+.4f}%")

    ev = bottom.sort_values("dt").reset_index(drop=True)
    ep_ids, episodes, last_t = [], 0, None
    for t in ev["dt"]:
        if last_t is None or (t - last_t) > pd.Timedelta(hours=24):
            episodes += 1
        ep_ids.append(episodes)
        last_t = t
    ev = ev.assign(episode=ep_ids)
    ep = ev.groupby("episode").first()
    out(f"  events -> episodes (>=24h apart)   : {len(ev)} events -> {len(ep)} independent episodes")
    if len(ep) > 5:
        out(f"  episode-starts mean 24h return     : {ep['r24'].mean()*100:+.4f}%  "
            f"(%positive={ (ep['r24']>0).mean()*100:.1f}%)")
        best5 = ep["r24"].nlargest(5)
        out(f"  episode mean excl. top-5 days      : {(ep['r24'].sum()-best5.sum())*100/(len(ep)-5):+.4f}%")
    if len(ev) > 10:
        out(f"  gross edge/event                   : {ev['r24'].mean()*100:+.4f}%   "
            f"net @ {cost_rt*1e4:.0f} bps RT: {(ev['r24'].mean()-cost_rt)*100:+.4f}%")


for variant, title, hours_per_day, cost_rt in [
    ("A", "VARIANT A — Hyperliquid HOURLY funding (2023-06+) + Binance prices", 24, 9.0 / 10_000),
    ("B", "VARIANT B — Binance 8h funding (2023-01+) + Binance prices [paper-aligned]", 3, 10.0 / 10_000),
]:
    out("=" * 78)
    out(title)
    out("=" * 78)
    all_frames = []
    for coin in COINS:
        try:
            prices = load_price(coin)
            funding = load_funding(coin, variant)
        except FileNotFoundError:
            out(f"[{coin}] data missing — skipped")
            continue
        if funding.empty or prices.empty:
            out(f"[{coin}] empty data — skipped")
            continue
        df = build(coin, variant, prices, funding)
        window_n = WINDOW_DAYS * hours_per_day
        df["rank_pct"] = trailing_rank(df["rate"].to_numpy(), window_n)
        df["coin"] = coin
        all_frames.append(df)
        ann = df["rate"] * hours_per_day * 365 * 100
        out(f"\n[{coin}] {len(df):,} obs  {df['dt'].iloc[0].date()} -> {df['dt'].iloc[-1].date()}  "
            f"funding ann%: median={ann.median():+.2f} mean={ann.mean():+.2f}")
    if all_frames:
        pooled = pd.concat(all_frames, ignore_index=True)
        run_scope("POOLED", pooled, WINDOW_DAYS * hours_per_day, cost_rt, hours_per_day)
        for coin in COINS:
            sub = pooled[pooled["coin"] == coin]
            if len(sub):
                run_scope(coin, sub, WINDOW_DAYS * hours_per_day, cost_rt, hours_per_day)

report_path = DATA / "exp1_funding_reversal_report.md"
report_path.write_text("```\n" + "\n".join(lines) + "\n```\n")
print(f"\nSaved report -> {report_path}")
