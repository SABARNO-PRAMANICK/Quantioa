"""
Real-Time Order Flow & Microstructure Engine.

Tracks per-symbol order flow in O(1) per event:
1. Bar-level (1m) and cumulative volume delta (CVD) + 5m/15m CVD slopes.
2. CVD divergence detection (BEARISH_ABSORPTION / BULLISH_ABSORPTION).
3. L2 Order Book Imbalance (OBI) across top-5 bid/ask levels.
4. Aggressive same-side sweep detection (< 1s burst > 3x rolling 20-trade mean notional).
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass
class OrderFlowBar:
    """Single 1-minute orderflow bar."""

    time: int
    open: float
    high: float
    low: float
    close: float
    buy_vol: float = 0.0
    sell_vol: float = 0.0
    delta: float = 0.0
    cvd_close: float = 0.0
    trade_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "time": self.time,
            "open": round(self.open, 4),
            "high": round(self.high, 4),
            "low": round(self.low, 4),
            "close": round(self.close, 4),
            "buy_vol": round(self.buy_vol, 6),
            "sell_vol": round(self.sell_vol, 6),
            "delta": round(self.delta, 6),
            "cvd_close": round(self.cvd_close, 6),
            "trade_count": self.trade_count,
        }


@dataclass
class _SymbolOrderFlowState:
    """Per-symbol O(1) rolling microstructure state."""

    bars: deque[OrderFlowBar] = field(default_factory=lambda: deque(maxlen=300))
    cumulative_cvd: float = 0.0
    obi: float = 0.0
    bid_vol_top5: float = 0.0
    ask_vol_top5: float = 0.0
    last_book_ts: float = 0.0

    # Rolling 20-trade notional window for sweep detection
    recent_notionals: deque[float] = field(default_factory=lambda: deque(maxlen=20))
    recent_sweeps: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=20))

    # Active same-side burst state
    burst_side: str | None = None
    burst_start_ts: float = 0.0
    burst_notional: float = 0.0
    burst_count: int = 0
    burst_flagged: bool = False


class OrderFlowTracker:
    """Pure-Python O(1) per-symbol order flow & microstructure tracker."""

    def __init__(self, max_bars: int = 300, sweep_window_sec: float = 1.0, sweep_mult: float = 3.0) -> None:
        self.max_bars = max_bars
        self.sweep_window_sec = sweep_window_sec
        self.sweep_mult = sweep_mult
        self._states: dict[str, _SymbolOrderFlowState] = {}

    def _get_state(self, symbol: str) -> _SymbolOrderFlowState:
        st = self._states.get(symbol)
        if st is None:
            st = _SymbolOrderFlowState(bars=deque(maxlen=self.max_bars))
            self._states[symbol] = st
        return st

    def on_trade(
        self,
        symbol: str,
        price: float,
        size: float,
        side: str,
        ts: float | None = None,
    ) -> dict[str, Any] | None:
        """Ingest a public trade print and return a sweep_event dict if triggered."""
        if not symbol or price <= 0 or size <= 0:
            return None

        now_ts = float(ts if ts is not None else time.time())
        norm_side = "buy" if str(side).lower() in ("buy", "b", "bid", "long") else "sell"
        delta = size if norm_side == "buy" else -size
        st = self._get_state(symbol)

        st.cumulative_cvd += delta
        bucket = int(now_ts // 60) * 60

        if not st.bars or st.bars[-1].time != bucket:
            if st.bars and bucket < st.bars[-1].time:
                # Out-of-order stale trade: fold into latest bar without rewinding time
                bar = st.bars[-1]
            else:
                bar = OrderFlowBar(
                    time=bucket,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                )
                st.bars.append(bar)
        else:
            bar = st.bars[-1]

        bar.high = max(bar.high, price)
        bar.low = min(bar.low, price)
        bar.close = price
        if norm_side == "buy":
            bar.buy_vol += size
        else:
            bar.sell_vol += size
        bar.delta += delta
        bar.cvd_close = st.cumulative_cvd
        bar.trade_count += 1

        # ── Aggressive Sweep Detection ───────────────────────────────────
        notional = price * size
        mean_notional = (
            sum(st.recent_notionals) / len(st.recent_notionals)
            if len(st.recent_notionals) >= 5
            else 0.0
        )

        if st.burst_side == norm_side and (now_ts - st.burst_start_ts) < self.sweep_window_sec:
            st.burst_notional += notional
            st.burst_count += 1
        else:
            st.burst_side = norm_side
            st.burst_start_ts = now_ts
            st.burst_notional = notional
            st.burst_count = 1
            st.burst_flagged = False

        sweep_event: dict[str, Any] | None = None
        if (
            mean_notional > 0.0
            and st.burst_count >= 2
            and st.burst_notional > self.sweep_mult * mean_notional
        ):
            ratio = round(st.burst_notional / mean_notional, 2)
            sweep_event = {
                "symbol": symbol,
                "side": "BULLISH_SWEEP" if norm_side == "buy" else "BEARISH_SWEEP",
                "taker_side": norm_side,
                "notional": round(st.burst_notional, 2),
                "ratio": ratio,
                "count": st.burst_count,
                "price": round(price, 4),
                "ts": now_ts,
            }
            if not st.burst_flagged:
                st.recent_sweeps.append(sweep_event)
                st.burst_flagged = True
            elif st.recent_sweeps:
                st.recent_sweeps[-1] = sweep_event

        st.recent_notionals.append(notional)
        return sweep_event

    def on_book(
        self,
        symbol: str,
        bids: list[Any],
        asks: list[Any],
        ts: float | None = None,
    ) -> float:
        """Compute L2 Order Book Imbalance (OBI) across top 5 levels in [-1.0, +1.0]."""
        if not symbol:
            return 0.0

        def _sum_top5(levels: list[Any]) -> float:
            total = 0.0
            for lvl in levels[:5]:
                if hasattr(lvl, "quantity"):
                    total += float(lvl.quantity)
                elif isinstance(lvl, (list, tuple)) and len(lvl) >= 2:
                    total += float(lvl[1])
                elif isinstance(lvl, dict):
                    total += float(lvl.get("quantity", lvl.get("size", 0.0)))
            return max(0.0, total)

        bid_vol = _sum_top5(bids or [])
        ask_vol = _sum_top5(asks or [])
        denom = bid_vol + ask_vol
        obi = ((bid_vol - ask_vol) / denom) if denom > 0.0 else 0.0
        obi = max(-1.0, min(1.0, obi))

        st = self._get_state(symbol)
        st.bid_vol_top5 = bid_vol
        st.ask_vol_top5 = ask_vol
        st.obi = obi
        st.last_book_ts = float(ts if ts is not None else time.time())
        return obi

    @staticmethod
    def _compute_cvd_slope(bars: list[OrderFlowBar], window: int) -> float:
        """Normalized linear slope of cvd_close over the last `window` bars."""
        if len(bars) < 2:
            return 0.0
        subset = bars[-window:] if len(bars) >= window else bars
        n = len(subset)
        if n < 2:
            return 0.0
        ys = [b.cvd_close for b in subset]
        x_mean = (n - 1) / 2.0
        y_mean = sum(ys) / n
        num = sum((i - x_mean) * (y - y_mean) for i, y in enumerate(ys))
        den = sum((i - x_mean) ** 2 for i in range(n))
        slope = (num / den) if den > 0 else 0.0

        # Normalize by average bar volume so slope is comparable across assets
        avg_vol = sum((b.buy_vol + b.sell_vol) for b in subset) / n
        if avg_vol > 0:
            return round(max(-5.0, min(5.0, slope / avg_vol)), 4)
        return 0.0

    @staticmethod
    def _detect_divergence(bars: list[OrderFlowBar]) -> str | None:
        """Detect price vs CVD absorption divergence over the last 10-15 bars."""
        if len(bars) < 6:
            return None
        window = bars[-15:] if len(bars) >= 15 else bars
        split = max(3, len(window) // 2)
        prior = window[:split]
        recent = window[split:]
        if not prior or not recent:
            return None

        prev_high = max(b.high for b in prior)
        curr_high = max(b.high for b in recent)
        prev_cvd_high = max(b.cvd_close for b in prior)
        curr_cvd_high = max(b.cvd_close for b in recent)

        prev_low = min(b.low for b in prior)
        curr_low = min(b.low for b in recent)
        prev_cvd_low = min(b.cvd_close for b in prior)
        curr_cvd_low = min(b.cvd_close for b in recent)

        # Bearish absorption: price makes higher high while CVD makes lower high
        if curr_high > prev_high and curr_cvd_high < prev_cvd_high:
            return "BEARISH_ABSORPTION"
        # Bullish absorption: price makes lower low while CVD makes higher low
        if curr_low < prev_low and curr_cvd_low > prev_cvd_low:
            return "BULLISH_ABSORPTION"
        return None

    def get_snapshot(self, symbol: str, include_bars: int = 120) -> dict[str, Any]:
        """Return current order flow microstructure snapshot for a symbol."""
        st = self._states.get(symbol)
        if st is None:
            return {
                "symbol": symbol,
                "cvd_1m": 0.0,
                "cvd_total": 0.0,
                "cvd_5m_slope": 0.0,
                "cvd_15m_slope": 0.0,
                "obi": 0.0,
                "buy_ratio": 0.5,
                "divergence": None,
                "recent_sweeps": [],
                "bars": [],
            }

        bars = list(st.bars)
        cvd_1m = bars[-1].delta if bars else 0.0
        recent_5 = bars[-5:]
        total_buy = sum(b.buy_vol for b in recent_5)
        total_sell = sum(b.sell_vol for b in recent_5)
        total_vol = total_buy + total_sell
        buy_ratio = (total_buy / total_vol) if total_vol > 0 else 0.5

        now = time.time()
        sweeps = [s for s in st.recent_sweeps if (now - s["ts"]) <= 300.0]

        return {
            "symbol": symbol,
            "cvd_1m": round(cvd_1m, 6),
            "cvd_total": round(st.cumulative_cvd, 6),
            "cvd_5m_slope": self._compute_cvd_slope(bars, 5),
            "cvd_15m_slope": self._compute_cvd_slope(bars, 15),
            "obi": round(st.obi, 4),
            "buy_ratio": round(buy_ratio, 4),
            "divergence": self._detect_divergence(bars),
            "recent_sweeps": sweeps[-5:],
            "bars": [b.to_dict() for b in bars[-include_bars:]] if include_bars > 0 else [],
        }

    def get_all_snapshots(self, symbols: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """Return snapshots (without full bar history) for telemetry overview."""
        targets = symbols if symbols is not None else list(self._states.keys())
        return {sym: self.get_snapshot(sym, include_bars=0) for sym in targets}
