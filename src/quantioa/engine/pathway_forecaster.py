"""
Volume-Adaptive 3-Scenario Pathway Forecaster for Live Chart Predictions.

Generates 15-45 realistic, empirical-return-bootstrapped price pathways across
an 8-10 candle horizon, split across three scenarios:
  - UP (bullish breakout / continuation)
  - SIDEWAYS (range-bound equilibrium / chop)
  - DOWN (bearish breakdown / continuation)

Each pathway is a true multi-step stochastic trajectory sampled from the
asset's actual historical return distribution with volatility clustering and
EMA/support-resistance mean-reversion—producing organic zig-zags, pullbacks,
and retests rather than straight geometric rays.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from typing import Any


DEFAULT_REFRESH_SECONDS = 720  # 12 minutes (within 10-15 min refresh window)
DEFAULT_HORIZON_BARS = 10    # 10-candle forward projection (within 5-10 candles)


@dataclass
class PriceZone:
    """Price band rendered on the live chart."""

    low: float
    high: float
    label: str
    target: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "low": round(self.low, 4),
            "high": round(self.high, 4),
            "label": self.label,
            "target": round(self.target, 4) if self.target is not None else None,
        }


@dataclass
class Pathway:
    """Single forward price trajectory."""

    id: int
    scenario: str  # "UP" | "SIDEWAYS" | "DOWN"
    is_primary: bool
    weight: float
    points: list[dict[str, float]]  # [{"time": int, "value": float}, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scenario": self.scenario,
            "is_primary": self.is_primary,
            "weight": round(self.weight, 4),
            "points": self.points,
        }


@dataclass
class PathwayForecast:
    """Complete live chart forecast payload."""

    symbol: str
    interval: str
    direction: str  # "LONG" | "SHORT" | "NEUTRAL"
    current_price: float
    rvol: float
    pathway_count: int
    horizon_bars: int
    confidence: float
    atr: float
    stop_loss: float
    take_profit: float | None
    risk_reward: float | None
    win_probability: float
    scenario_probs: dict[str, float]
    scenario_counts: dict[str, int]
    trade_zone: PriceZone | None
    no_trade_zone: PriceZone
    pathways: list[Pathway] = field(default_factory=list)
    generated_at: float = field(default_factory=time.time)
    refresh_interval_seconds: int = DEFAULT_REFRESH_SECONDS
    rationale: str = ""
    orderflow_summary: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "interval": self.interval,
            "direction": self.direction,
            "current_price": round(self.current_price, 4),
            "rvol": round(self.rvol, 2),
            "pathway_count": self.pathway_count,
            "horizon_bars": self.horizon_bars,
            "confidence": round(self.confidence, 3),
            "atr": round(self.atr, 4),
            "stop_loss": round(self.stop_loss, 4),
            "take_profit": round(self.take_profit, 4) if self.take_profit is not None else None,
            "risk_reward": round(self.risk_reward, 2) if self.risk_reward is not None else None,
            "win_probability": round(self.win_probability, 3),
            "scenario_probs": {k: round(v, 3) for k, v in self.scenario_probs.items()},
            "scenario_counts": dict(self.scenario_counts),
            "trade_zone": self.trade_zone.to_dict() if self.trade_zone else None,
            "no_trade_zone": self.no_trade_zone.to_dict(),
            "pathways": [p.to_dict() for p in self.pathways],
            "generated_at": self.generated_at,
            "next_refresh_at": self.generated_at + self.refresh_interval_seconds,
            "refresh_interval_seconds": self.refresh_interval_seconds,
            "rationale": self.rationale,
            "orderflow_summary": self.orderflow_summary,
        }


def _compute_atr(candles: list[dict[str, Any]], period: int = 14) -> float:
    """Compute Average True Range from OHLC candles."""
    if len(candles) < 2:
        price = float(candles[-1]["close"]) if candles else 1.0
        return max(price * 0.005, 1e-6)

    trs: list[float] = []
    start = max(1, len(candles) - period)
    for i in range(start, len(candles)):
        high = float(candles[i]["high"])
        low = float(candles[i]["low"])
        prev_close = float(candles[i - 1]["close"])
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)
    atr = sum(trs) / len(trs) if trs else 0.0
    price = float(candles[-1]["close"])
    return max(atr, price * 0.002, 1e-6)


def _compute_rvol(candles: list[dict[str, Any]]) -> float:
    """Relative volume: recent 5-bar mean volume vs 20-bar baseline."""
    vols = [float(c.get("volume") or 0.0) for c in candles[-25:]]
    non_zero = [v for v in vols if v > 0]
    if len(non_zero) < 4:
        return 1.0
    recent = non_zero[-min(5, len(non_zero)):]
    baseline = non_zero[:-len(recent)] or non_zero
    avg_base = sum(baseline) / len(baseline)
    if avg_base <= 0:
        return 1.0
    rvol = (sum(recent) / len(recent)) / avg_base
    return max(0.3, min(rvol, 3.5))


def select_pathway_count(rvol: float) -> int:
    """Choose a volume-adaptive number of pathways (15 to 45 lines)."""
    if rvol < 0.70:
        return 15
    if rvol < 1.05:
        return 25
    if rvol < 1.50:
        return 35
    return 45


def _ema(values: list[float], period: int = 21) -> float:
    if not values:
        return 0.0
    k = 2.0 / (period + 1)
    val = values[0]
    for v in values[1:]:
        val = v * k + val * (1.0 - k)
    return val


def _extract_empirical_returns(candles: list[dict[str, Any]]) -> tuple[list[float], list[float], list[float], float]:
    """Extract historical bar-to-bar price deltas and regime buckets."""
    deltas: list[float] = []
    for i in range(1, len(candles)):
        prev_c = float(candles[i - 1]["close"])
        curr_c = float(candles[i]["close"])
        if prev_c > 0:
            deltas.append(curr_c - prev_c)

    if not deltas:
        px = float(candles[-1]["close"]) if candles else 100.0
        step = px * 0.002
        return [step, step * 0.5], [-step * 0.4, step * 0.4], [-step, -step * 0.5], step

    std_delta = math.sqrt(sum(d * d for d in deltas) / len(deltas))
    pos = [d for d in deltas if d > 0] or [abs(d) for d in deltas]
    neg = [d for d in deltas if d < 0] or [-abs(d) for d in deltas]
    # Sideways bucket: inner 60% of moves around zero
    sorted_abs = sorted(abs(d) for d in deltas)
    cutoff = sorted_abs[int(len(sorted_abs) * 0.65)] if sorted_abs else std_delta
    flat = [d for d in deltas if abs(d) <= max(cutoff, 1e-9)] or deltas
    return pos, flat, neg, max(std_delta, 1e-6)


def _compute_scenario_probabilities(
    candles: list[dict[str, Any]],
    advisory_bias: str | None = None,
    advisory_confidence: float | None = None,
    orderflow: dict[str, Any] | None = None,
) -> tuple[dict[str, float], str, float, str]:
    """Compute (up, sideways, down) probabilities + dominant direction."""
    if len(candles) >= 8:
        closes = [float(c["close"]) for c in candles[-30:]]
        fast = sum(closes[-5:]) / min(5, len(closes))
        slow = sum(closes) / len(closes)
        pct_diff = (fast - slow) / max(slow, 1e-9)
    else:
        pct_diff = 0.0

    mom_tilt = max(-0.32, min(0.32, pct_diff * 55.0))
    p_sideways = max(0.18, 0.40 - abs(mom_tilt) * 0.65)
    rem = 1.0 - p_sideways
    p_up = rem * (0.5 + mom_tilt * 1.1)
    p_down = rem - p_up

    if advisory_bias in ("LONG_ONLY", "LONG", "BUY"):
        conf = max(0.5, min(float(advisory_confidence or 0.65), 0.95))
        p_up = 0.55 * conf + 0.45 * p_up
        p_sideways = max(0.12, (1.0 - p_up) * 0.55)
        p_down = max(0.05, 1.0 - p_up - p_sideways)
        rationale = f"AI regime bias LONG ({conf * 100:.0f}% conf) + empirical bootstrap"
    elif advisory_bias in ("SHORT_ONLY", "SHORT", "SELL"):
        conf = max(0.5, min(float(advisory_confidence or 0.65), 0.95))
        p_down = 0.55 * conf + 0.45 * p_down
        p_sideways = max(0.12, (1.0 - p_down) * 0.55)
        p_up = max(0.05, 1.0 - p_down - p_sideways)
        rationale = f"AI regime bias SHORT ({conf * 100:.0f}% conf) + empirical bootstrap"
    else:
        if pct_diff > 0.0015:
            rationale = f"Short-term momentum bullish (+{pct_diff * 100:.2f}% vs 30-bar mean)"
        elif pct_diff < -0.0015:
            rationale = f"Short-term momentum bearish ({pct_diff * 100:.2f}% vs 30-bar mean)"
        else:
            rationale = "Equilibrium chop band — sideways scenario carries highest weight"

    total = max(p_up + p_sideways + p_down, 1e-9)
    p_up /= total
    p_sideways /= total
    p_down /= total

    # Blend real-time Order Flow (CVD 5m slope + L2 OBI + absorption divergence)
    if orderflow:
        cvd_slope = max(-1.0, min(1.0, float(orderflow.get("cvd_5m_slope") or 0.0)))
        obi = max(-1.0, min(1.0, float(orderflow.get("obi") or 0.0)))
        buy_ratio = float(orderflow.get("buy_ratio") if orderflow.get("buy_ratio") is not None else 0.5)
        buy_tilt = max(-1.0, min(1.0, (buy_ratio - 0.5) * 2.0))
        of_score = 0.45 * cvd_slope + 0.35 * obi + 0.20 * buy_tilt

        shift = of_score * 0.18
        if shift >= 0:
            delta = min(shift, max(0.0, p_down - 0.05))
            p_up += delta
            p_down -= delta
        else:
            delta = min(-shift, max(0.0, p_up - 0.05))
            p_down += delta
            p_up -= delta

        divergence = orderflow.get("divergence")
        if divergence == "BEARISH_ABSORPTION":
            div_shift = min(0.16, max(0.0, p_up - 0.05))
            p_up -= div_shift
            p_sideways += div_shift * 0.55
            p_down += div_shift * 0.45
            rationale = f"{rationale} | Bearish CVD absorption"
        elif divergence == "BULLISH_ABSORPTION":
            div_shift = min(0.16, max(0.0, p_down - 0.05))
            p_down -= div_shift
            p_sideways += div_shift * 0.55
            p_up += div_shift * 0.45
            rationale = f"{rationale} | Bullish CVD absorption"
        elif abs(of_score) >= 0.15:
            tag = "bullish" if of_score > 0 else "bearish"
            rationale = f"{rationale} | Orderflow {tag} (OBI {obi:+.2f}, CVD {cvd_slope:+.2f})"

    total = max(p_up + p_sideways + p_down, 1e-9)
    probs = {
        "up": p_up / total,
        "sideways": p_sideways / total,
        "down": p_down / total,
    }

    if probs["up"] >= probs["down"] and probs["up"] > probs["sideways"] + 0.05:
        direction = "LONG"
        confidence = min(0.95, max(0.50, probs["up"] + 0.15))
    elif probs["down"] > probs["up"] and probs["down"] > probs["sideways"] + 0.05:
        direction = "SHORT"
        confidence = min(0.95, max(0.50, probs["down"] + 0.15))
    else:
        direction = "NEUTRAL"
        confidence = min(0.85, max(0.45, probs["sideways"] + 0.10))

    return probs, direction, confidence, rationale


def _allocate_scenario_counts(total_paths: int, probs: dict[str, float]) -> dict[str, int]:
    """Allocate total_paths across up/sideways/down proportional to likelihood."""
    raw = {k: probs[k] * total_paths for k in ("up", "sideways", "down")}
    counts = {k: max(1, int(round(v))) for k, v in raw.items()}

    diff = total_paths - sum(counts.values())
    if diff != 0:
        dominant = max(counts, key=lambda k: probs[k])
        counts[dominant] = max(1, counts[dominant] + diff)
    return counts


class PathwayForecaster:
    """Generates and caches 10-15 minute 3-scenario empirical bootstrap forecasts."""

    def __init__(self, refresh_seconds: int = DEFAULT_REFRESH_SECONDS) -> None:
        self.refresh_seconds = refresh_seconds
        self._cache: dict[tuple[str, str], PathwayForecast] = {}

    def get_or_compute(
        self,
        symbol: str,
        interval: str,
        candles: list[dict[str, Any]],
        interval_seconds: int,
        advisory_bias: str | None = None,
        advisory_confidence: float | None = None,
        invalidation_price: float | None = None,
        force_refresh: bool = False,
        orderflow: dict[str, Any] | None = None,
        structural_atr: float | None = None,
    ) -> PathwayForecast | None:
        """Return cached forecast if fresh AND still aligned with live price/bars."""
        if not candles:
            return None

        key = (symbol, interval)
        now = time.time()
        cached = self._cache.get(key)
        if not force_refresh and cached is not None:
            age_ok = (now - cached.generated_at) < self.refresh_seconds
            last_time = int(candles[-1]["time"])
            last_close = float(candles[-1]["close"])
            origin_time = int(cached.pathways[0].points[0]["time"]) if cached.pathways else last_time
            bars_elapsed = max(0, (last_time - origin_time) // max(interval_seconds, 1))
            # Roll forward automatically if >= 4 bars elapsed or price broke out of forecast bounds
            if cached.direction == "LONG":
                broke_out = last_close <= cached.stop_loss or (
                    cached.take_profit is not None and last_close >= cached.take_profit
                )
            elif cached.direction == "SHORT":
                broke_out = last_close >= cached.stop_loss or (
                    cached.take_profit is not None and last_close <= cached.take_profit
                )
            else:
                broke_out = (
                    last_close > cached.no_trade_zone.high * 1.0015
                    or last_close < cached.no_trade_zone.low * 0.9985
                )
            # Roll forward automatically on major sweep event, new CVD divergence, or large OBI/CVD shift
            orderflow_trigger = False
            if orderflow:
                sweeps = orderflow.get("recent_sweeps") or []
                if any(float(s.get("ts") or 0.0) > cached.generated_at for s in sweeps):
                    orderflow_trigger = True
                prev_of = cached.orderflow_summary or {}
                curr_div = orderflow.get("divergence")
                if curr_div and curr_div != prev_of.get("divergence"):
                    orderflow_trigger = True
                if (now - cached.generated_at) >= 15.0:
                    obi_shift = abs(float(orderflow.get("obi") or 0.0) - float(prev_of.get("obi") or 0.0))
                    cvd_shift = abs(float(orderflow.get("cvd_5m_slope") or 0.0) - float(prev_of.get("cvd_5m_slope") or 0.0))
                    if obi_shift >= 0.35 or cvd_shift >= 0.40:
                        orderflow_trigger = True

            if age_ok and bars_elapsed < 4 and not broke_out and not orderflow_trigger:
                return cached

        forecast = self.compute(
            symbol=symbol,
            interval=interval,
            candles=candles,
            interval_seconds=interval_seconds,
            advisory_bias=advisory_bias,
            advisory_confidence=advisory_confidence,
            invalidation_price=invalidation_price,
            orderflow=orderflow,
            structural_atr=structural_atr,
        )
        self._cache[key] = forecast
        return forecast

    def compute(
        self,
        symbol: str,
        interval: str,
        candles: list[dict[str, Any]],
        interval_seconds: int,
        advisory_bias: str | None = None,
        advisory_confidence: float | None = None,
        invalidation_price: float | None = None,
        horizon_bars: int = DEFAULT_HORIZON_BARS,
        orderflow: dict[str, Any] | None = None,
        structural_atr: float | None = None,
    ) -> PathwayForecast:
        """Compute empirical-bootstrap 3-scenario pathways and Trade/No-Trade/SL zones."""
        last_candle = candles[-1]
        last_time = int(last_candle["time"])
        current_price = float(last_candle["close"])
        atr = _compute_atr(candles)
        rvol = _compute_rvol(candles)
        n_paths = select_pathway_count(rvol)

        probs, direction, confidence, rationale = _compute_scenario_probabilities(
            candles,
            advisory_bias=advisory_bias,
            advisory_confidence=advisory_confidence,
            orderflow=orderflow,
        )
        counts = _allocate_scenario_counts(n_paths, probs)

        closes = [float(c["close"]) for c in candles[-40:]]
        ema21 = _ema(closes, 21) if closes else current_price
        recent_high = max(float(c["high"]) for c in candles[-20:])
        recent_low = min(float(c["low"]) for c in candles[-20:])

        # Define Trade Zone, No-Trade Zone, and Stop-Loss from real S/R + multi-timeframe structural ATR
        risk_atr = max(atr, float(structural_atr or 0.0), current_price * 0.0028)
        if direction == "LONG":
            raw_sl = min(current_price - 1.5 * risk_atr, recent_low - 0.25 * risk_atr)
            if invalidation_price and 0 < invalidation_price < current_price:
                stop_loss = max(raw_sl, invalidation_price)
            else:
                stop_loss = raw_sl
            risk_dist = max(abs(current_price - stop_loss), 1.5 * risk_atr)
            take_profit = max(current_price + 2.2 * risk_dist, recent_high + 0.5 * risk_atr)
            trade_zone = PriceZone(
                low=current_price - 0.35 * risk_atr,
                high=current_price + 0.75 * risk_atr,
                target=take_profit,
                label="TRADE ZONE (LONG)",
            )
            no_trade_zone = PriceZone(
                low=stop_loss,
                high=current_price - 0.35 * risk_atr,
                label="NO-TRADE / CHOP",
            )
        elif direction == "SHORT":
            raw_sl = max(current_price + 1.5 * risk_atr, recent_high + 0.25 * risk_atr)
            if invalidation_price and invalidation_price > current_price:
                stop_loss = min(raw_sl, invalidation_price)
            else:
                stop_loss = raw_sl
            risk_dist = max(abs(stop_loss - current_price), 1.5 * risk_atr)
            take_profit = min(current_price - 2.2 * risk_dist, recent_low - 0.5 * risk_atr)
            trade_zone = PriceZone(
                low=current_price - 0.75 * risk_atr,
                high=current_price + 0.35 * risk_atr,
                target=take_profit,
                label="TRADE ZONE (SHORT)",
            )
            no_trade_zone = PriceZone(
                low=current_price + 0.35 * risk_atr,
                high=stop_loss,
                label="NO-TRADE / CHOP",
            )
        else:
            stop_loss = min(current_price - 1.5 * risk_atr, recent_low)
            take_profit = None
            trade_zone = None
            no_trade_zone = PriceZone(
                low=current_price - 0.9 * risk_atr,
                high=current_price + 0.9 * risk_atr,
                label="NO-TRADE ZONE (NEUTRAL)",
            )

        risk = abs(current_price - stop_loss)
        reward = abs(take_profit - current_price) if take_profit is not None else 0.0
        risk_reward = (reward / risk) if (risk > 0 and reward > 0) else None

        pos_deltas, flat_deltas, neg_deltas, std_delta = _extract_empirical_returns(candles[-120:])
        all_deltas = pos_deltas + neg_deltas
        vol_mult = 0.75 + 0.30 * min(rvol, 2.0)

        of_cvd = max(-1.0, min(1.0, float((orderflow or {}).get("cvd_5m_slope") or 0.0)))
        of_obi = max(-1.0, min(1.0, float((orderflow or {}).get("obi") or 0.0)))
        of_bias = max(-1.0, min(1.0, 0.5 * of_cvd + 0.5 * of_obi))
        of_div = (orderflow or {}).get("divergence")
        up_drift_scale = max(0.45, 1.0 + 0.35 * of_bias - (0.25 if of_div == "BEARISH_ABSORPTION" else 0.0))
        down_drift_scale = max(0.45, 1.0 - 0.35 * of_bias - (0.25 if of_div == "BULLISH_ABSORPTION" else 0.0))

        # Deterministic seed per (symbol, interval, last_time) so paths are stable until new candle/refresh
        rng = random.Random(f"{symbol}:{interval}:{last_time}")

        dominant_scenario = (
            "UP" if direction == "LONG" else "DOWN" if direction == "SHORT" else "SIDEWAYS"
        )
        scenario_specs = [
            ("UP", counts["up"], pos_deltas, probs["up"]),
            ("SIDEWAYS", counts["sideways"], flat_deltas, probs["sideways"]),
            ("DOWN", counts["down"], neg_deltas, probs["down"]),
        ]

        pathways: list[Pathway] = []
        path_id = 0

        for scenario_name, count, bucket_deltas, scen_prob in scenario_specs:
            scenario_paths: list[list[dict[str, float]]] = []
            for _ in range(count):
                px = current_price
                anchor = ema21
                prev_shock = 0.0
                pts: list[dict[str, float]] = [{"time": last_time, "value": round(px, 4)}]

                for step in range(1, horizon_bars + 1):
                    t = last_time + step * interval_seconds
                    # 65% from scenario empirical returns + 35% from full distribution -> natural pullbacks!
                    if rng.random() < 0.65:
                        raw_step = rng.choice(bucket_deltas)
                    else:
                        raw_step = rng.choice(all_deltas)

                    # Volatility clustering (AR(1) shock persistence) + mean reversion
                    shock = 0.30 * prev_shock + 0.70 * raw_step * vol_mult
                    prev_shock = shock

                    if scenario_name == "SIDEWAYS":
                        # Mean-revert toward EMA21/equilibrium
                        reversion = 0.18 * (anchor - px)
                        step_move = shock + reversion
                    elif scenario_name == "UP":
                        # Upward bias with orderflow modulation & resistance checks
                        drift = 0.22 * atr * up_drift_scale * (0.6 + 0.8 * rng.random())
                        reversion = -0.06 * max(0.0, px - (current_price + 2.2 * atr))
                        step_move = 0.65 * shock + 0.35 * drift + reversion
                    else:
                        # Downward bias with orderflow modulation & support bounces
                        drift = -0.22 * atr * down_drift_scale * (0.6 + 0.8 * rng.random())
                        reversion = 0.06 * max(0.0, (current_price - 2.2 * atr) - px)
                        step_move = 0.65 * shock + 0.35 * drift + reversion

                    px = max(1e-6, px + step_move)
                    pts.append({"time": t, "value": round(px, 4)})

                scenario_paths.append(pts)

            # Pick the median-ending path in the dominant scenario as the primary consensus line
            end_vals = sorted((pts[-1]["value"], i) for i, pts in enumerate(scenario_paths))
            median_idx = end_vals[len(end_vals) // 2][1] if end_vals else 0

            for idx, pts in enumerate(scenario_paths):
                path_id += 1
                is_primary = (scenario_name == dominant_scenario and idx == median_idx)
                dist_from_med = abs(idx - median_idx) / max(count, 1)
                weight = max(0.18, scen_prob * math.exp(-1.1 * dist_from_med))
                pathways.append(
                    Pathway(
                        id=path_id,
                        scenario=scenario_name,
                        is_primary=is_primary,
                        weight=weight,
                        points=pts,
                    )
                )

        win_prob = (
            probs["up"] if direction == "LONG" else probs["down"] if direction == "SHORT" else probs["sideways"]
        )

        orderflow_summary = None
        if orderflow:
            orderflow_summary = {
                "cvd_1m": round(float(orderflow.get("cvd_1m") or 0.0), 4),
                "cvd_5m_slope": round(float(orderflow.get("cvd_5m_slope") or 0.0), 4),
                "obi": round(float(orderflow.get("obi") or 0.0), 4),
                "buy_ratio": round(float(orderflow.get("buy_ratio") if orderflow.get("buy_ratio") is not None else 0.5), 4),
                "divergence": orderflow.get("divergence"),
                "recent_sweeps": list(orderflow.get("recent_sweeps") or [])[-3:],
            }

        return PathwayForecast(
            symbol=symbol,
            interval=interval,
            direction=direction,
            current_price=current_price,
            rvol=rvol,
            pathway_count=len(pathways),
            horizon_bars=horizon_bars,
            confidence=confidence,
            atr=atr,
            stop_loss=stop_loss,
            take_profit=take_profit,
            risk_reward=risk_reward,
            win_probability=win_prob,
            scenario_probs=probs,
            scenario_counts=counts,
            trade_zone=trade_zone,
            no_trade_zone=no_trade_zone,
            pathways=pathways,
            refresh_interval_seconds=self.refresh_seconds,
            rationale=rationale,
            orderflow_summary=orderflow_summary,
        )
