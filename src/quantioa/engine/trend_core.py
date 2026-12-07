"""Trend-8h core — the validated slow-trend ensemble from Experiment 2.

Ensemble of three fixed-parameter signals on 8h bars, vol-targeted:
  - Donchian 24/48/96h breakout (mean of the three regimes)
  - EMA 12/48h cross
  - ROC 24h sign
Vol target 35% annualized, leverage cap 2.0x (per-asset), sized per-symbol exposure
cap applied by the caller. Backtest (see research/alpha_findings.md):
8h net Sharpe +0.31/+0.29/+0.64 (BTC/ETH/SOL @3bps) with MDD ~-50/-49/-24% vs
buy&hold -77/-80/-96%. 1h/4h cadences are cost-destroyed — do not use them.
"""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

VOL_TARGET = float(os.environ.get("TREND_VOL_TARGET", "0.35"))
LEV_CAP = float(os.environ.get("TREND_LEV_CAP", "2.0"))
# Chop regime filter (Experiment 5): hold the trend only while ADX(14) on 8h bars
# is above this level. 15 measured best/robust (+0.09 Sharpe BTC, +0.06 ETH,
# unchanged SOL, ~11% fewer whipsaw flips); higher thresholds hurt ETH. 0 disables.
TREND_ADX_MIN = float(os.environ.get("TREND_ADX_MIN", "15"))
# Long-term trend overlay (~200-day EMA): trade only with the dominant trend.
# Measured on 2019-2026: portfolio Sharpe +0.55 -> +0.97, max DD -36.1% -> -18.3%,
# rolling 6-month windows 73% positive. Standard TSMOM overlay, not parameter-tuned.
TREND_LONG_FILTER = os.environ.get("TREND_LONG_FILTER", "true").strip().lower() in {
    "1", "true", "yes", "on"
}
LONG_TREND_SPAN_DAYS = 200
BAR_HOURS = 8


def _normalize(candles_1h: list[dict]) -> pd.DataFrame:
    """Accept both candle formats: research {t(ms),o,h,l,c,v} and live
    {time(s), open, high, low, close, volume}."""
    df = pd.DataFrame(candles_1h)
    if df.empty:
        return df
    if "time" in df.columns:
        df = df.rename(columns={"time": "t", "open": "o", "high": "h",
                                "low": "l", "close": "c", "volume": "v"})
        df["t"] = df["t"].astype("int64") * 1000  # seconds -> ms
    return df


def to_8h_bars(candles_1h: list[dict]) -> pd.DataFrame:
    """Resample 1h candles to 8h bars (UTC-aligned)."""
    if not candles_1h:
        return pd.DataFrame(columns=["o", "h", "l", "c", "v"])
    df = _normalize(candles_1h)
    df["dt"] = pd.to_datetime(df["t"], unit="ms", utc=True)
    df = df.drop_duplicates("dt").set_index("dt").sort_index()
    return df.resample(f"{BAR_HOURS}h").agg(
        {"o": "first", "h": "max", "l": "min", "c": "last", "v": "sum"}
    ).dropna()


def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev_c = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - prev_c).abs(), (df["l"] - prev_c).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def _adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Wilder ADX on the bar frame (regime filter)."""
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


def ensemble_signal(df8: pd.DataFrame) -> float:
    """Ensemble signal in [-1, +1] evaluated on the LAST CLOSED 8h bar."""
    bars_per_hour = 1.0 / BAR_HOURS
    sigs = []
    donchian = []
    for hours in (24, 48, 96):
        n = max(2, int(hours * bars_per_hour))
        hi = df8["h"].rolling(n).max().shift(1)
        lo = df8["l"].rolling(n).min().shift(1)
        s = pd.Series(0.0, index=df8.index)
        s[df8["c"] > hi] = 1.0
        s[df8["c"] < lo] = -1.0
        donchian.append(float(s.ffill().fillna(0.0).iloc[-1]))
    sigs.append(sum(donchian) / len(donchian))
    fast = df8["c"].ewm(span=max(2, int(12 * bars_per_hour)), adjust=False).mean()
    slow = df8["c"].ewm(span=max(3, int(48 * bars_per_hour)), adjust=False).mean()
    sigs.append(float(np.sign(fast.iloc[-1] - slow.iloc[-1])))
    n_roc = max(1, int(24 * bars_per_hour))
    if len(df8) > n_roc:
        sigs.append(float(np.sign(df8["c"].iloc[-1] / df8["c"].iloc[-1 - n_roc] - 1.0)))
    else:
        sigs.append(0.0)
    return float(sum(sigs) / len(sigs))


def realized_vol_ann(candles_1h: list[dict]) -> float:
    """30-day realized volatility (annualized) from 1h closes."""
    if len(candles_1h) < 240:
        return VOL_TARGET
    df = _normalize(candles_1h)
    s = pd.Series(
        [float(v) for v in df["c"]],
        index=pd.to_datetime([int(v) for v in df["t"]], unit="ms", utc=True),
    )
    daily = s.resample("1D").last().pct_change().dropna()
    if len(daily) < 10:
        return VOL_TARGET
    return float(daily.tail(30).std() * np.sqrt(365))


def long_trend_ok(candles_1d: list[dict], span: int = LONG_TREND_SPAN_DAYS) -> bool | None:
    """True when the last daily close is above its long EMA (uptrend regime).

    Returns None when there is not enough daily history to decide (filter skipped).
    """
    if not candles_1d or len(candles_1d) < span * 0.8:
        return None
    df = _normalize(candles_1d)
    if len(df) < span * 0.8:
        return None
    closes = df["c"].astype(float)
    ema = closes.ewm(span=span, adjust=False).mean()
    return bool(closes.iloc[-1] >= ema.iloc[-1])


def compute_target(
    symbol: str,
    candles_1h: list[dict],
    equity: float,
    price: float,
    max_exposure_pct: float,
    candles_1d: list[dict] | None = None,
) -> dict:
    """Target signed notional for a symbol from the 8h ensemble + vol targeting."""
    bars8 = to_8h_bars(candles_1h)
    # drop the currently-forming bar: signals use CLOSED bars only
    if len(bars8):
        now = pd.Timestamp.now(tz="UTC")
        if bars8.index[-1] + pd.Timedelta(hours=BAR_HOURS) > now:
            bars8 = bars8.iloc[:-1]
    if len(bars8) < 16 or price <= 0 or equity <= 0:
        return {"symbol": symbol, "signal": 0.0, "vol_scale": 0.0, "realized_vol": 0.0,
                "target": 0.0, "bars": len(bars8), "adx": 0.0, "long_trend": None}
    sig = ensemble_signal(bars8)
    adx_val = float(_adx(bars8).iloc[-1]) if len(bars8) else 0.0
    if np.isnan(adx_val):
        adx_val = 0.0
    if TREND_ADX_MIN > 0 and adx_val < TREND_ADX_MIN:
        sig = 0.0  # chop regime: stand aside (reduces whipsaw flips; Experiment 5)
    long_trend = None
    if TREND_LONG_FILTER and candles_1d:
        long_trend = long_trend_ok(candles_1d)
        if long_trend is True:
            sig = max(sig, 0.0)   # uptrend: no counter-trend shorts
        elif long_trend is False:
            sig = min(sig, 0.0)   # downtrend: no knife-catching longs
    rv = realized_vol_ann(candles_1h)
    vol_scale = min(LEV_CAP, VOL_TARGET / rv) if rv > 0 else 0.0
    raw = sig * vol_scale * equity
    cap = abs(equity) * max(0.0, max_exposure_pct)
    target = float(np.clip(raw, -cap, cap))
    return {"symbol": symbol, "signal": sig, "vol_scale": vol_scale, "realized_vol": rv,
            "target": target, "bars": len(bars8), "adx": round(adx_val, 1),
            "long_trend": long_trend}
