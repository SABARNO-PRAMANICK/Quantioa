"""
Phase 8 — Redis Tick Buffer (Layer 0: Zero-Cost Data Ingestion).

Registers as a callback on the CryptoAdapter and processes every
incoming tick through the StreamingIndicatorSuite, then writes enriched
indicator snapshots to Redis sorted sets for consumption by swarm workers.

Redis keys written per symbol:
    ticks:{SYMBOL}       Sorted set (score = Unix timestamp)
                         Members are JSON strings with indicators snapshot.
    ticks:meta:{SYMBOL}  Hash: last_update, tick_count
    volatility_rank      Sorted set (score = ATR%) → symbol name

The tick buffer does NOT enqueue DeepDiveTasks — that is the anomaly
detector's job. The buffer purely stores data and updates the volatility
leaderboard.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import defaultdict
from typing import Callable

import redis.asyncio as aioredis

from quantioa.indicators.suite import StreamingIndicatorSuite
from quantioa.increments.inc1_microstructure import OrderFlowAnalyzer
from quantioa.increments.inc2_volatility import VolatilityRegimeDetector
from quantioa.increments.vpin import VPINCalculator
from quantioa.models.types import IndicatorSnapshot, Tick

logger = logging.getLogger(__name__)

# Keep 2 hours of ticks per symbol (120 minutes × 60s = 7200s)
_TICK_TTL_SECONDS = 7_200
# Maximum ticks per sorted set (eviction beyond this)
_MAX_TICKS_PER_SYMBOL = 2_000


class TickBuffer:
    """Streaming tick ingestion daemon.

    Registers on the CryptoAdapter via ``register_callback()`` and
    processes every incoming tick:

    1. Run indicator suite (O(1) per tick — streaming algorithms).
    2. Run OFI analyzer, VPIN calculator, regime detector.
    3. Write enriched JSON to Redis sorted set ``ticks:{SYMBOL}``.
    4. Update ``volatility_rank`` leaderboard with current ATR%.
    5. Trim entries older than 2 hours from each sorted set.

    Workers read historical tick data from Redis via
    ``get_indicator_snapshot()``. Live indicator values are available
    synchronously via ``get_current_indicators()`` (in-memory, no Redis hop).

    Usage::

        buffer = TickBuffer(redis_url="redis://localhost:6379/0",
                            symbols=["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC"])
        await buffer.start(ws_client)
    """

    def __init__(
        self,
        redis_url: str,
        symbols: list[str],
    ) -> None:
        """Initialise the tick buffer.

        Args:
            redis_url: Redis connection URL.
            symbols: List of symbols to track (creates per-symbol state).
        """
        self._redis_url = redis_url
        self._symbols = symbols
        self._redis: aioredis.Redis | None = None

        # Per-symbol streaming state
        self._suites: dict[str, StreamingIndicatorSuite] = {
            s: StreamingIndicatorSuite() for s in symbols
        }
        self._ofi_analyzers: dict[str, OrderFlowAnalyzer] = {
            s: OrderFlowAnalyzer() for s in symbols
        }
        self._regime_detectors: dict[str, VolatilityRegimeDetector] = {
            s: VolatilityRegimeDetector() for s in symbols
        }
        self._vpin_calculators: dict[str, VPINCalculator] = {
            s: VPINCalculator() for s in symbols
        }

        # Latest in-memory snapshots (no Redis hop for hot reads)
        self._latest_snapshots: dict[str, IndicatorSnapshot] = {}
        self._latest_raw_ticks: dict[str, Tick] = {}

        # Registered post-tick callbacks (e.g., anomaly detector)
        self._callbacks: list[Callable] = []

        # Tick counters
        self._tick_counts: dict[str, int] = defaultdict(int)

    # ── Lifecycle ─────────────────────────────────────────────────────────

    async def start(self, ws_client) -> None:
        """Connect to Redis and register self as a WebSocket tick callback.

        Args:
            ws_client: An initialised ``CryptoAdapter`` instance.
        """
        self._redis = aioredis.from_url(
            self._redis_url, encoding="utf-8", decode_responses=True
        )
        ws_client.register_callback(self._on_tick)
        logger.info(
            "TickBuffer: started for %d symbols → Redis %s",
            len(self._symbols),
            self._redis_url,
        )

    async def stop(self) -> None:
        """Close the Redis connection."""
        if self._redis:
            await self._redis.aclose()
            self._redis = None
        logger.info("TickBuffer: stopped")

    # ── Callback registration ──────────────────────────────────────────────

    def register_post_tick_callback(self, cb: Callable) -> None:
        """Register an async callable to be triggered after every tick.

        The callable receives:
            (tick, snapshot, ofi_value, vpin_value, regime)

        Used by the AnomalyDetector to run its 6-channel scoring pipeline.
        """
        self._callbacks.append(cb)

    # ── Core tick handler ────────────────────────────────────────────────

    async def _on_tick(self, tick: Tick) -> None:
        """Process a single incoming tick end-to-end.

        This is the hot path — called on every Market tick. All operations
        must be O(1) per symbol. No blocking I/O allowed before Redis writes.
        """
        symbol = tick.symbol

        # Auto-expand symbol set on first encounter
        if symbol not in self._suites:
            self._suites[symbol] = StreamingIndicatorSuite()
            self._ofi_analyzers[symbol] = OrderFlowAnalyzer()
            self._regime_detectors[symbol] = VolatilityRegimeDetector()
            self._vpin_calculators[symbol] = VPINCalculator()
            self._symbols.append(symbol)

        # ── 1. Update streaming indicators ──────────────────────────────────
        snapshot = self._suites[symbol].update(tick)
        self._latest_snapshots[symbol] = snapshot
        self._latest_raw_ticks[symbol] = tick
        self._tick_counts[symbol] += 1

        # ── 2. OFI, Regime, VPIN (require order book mock from tick) ─────────
        # OrderFlowAnalyzer needs an OrderBookSnapshot. We generate a synthetic
        # one from the OHLCV tick until real L2 data is available.
        from quantioa.models.types import OrderBookSnapshot, OrderBookLevel

        book = OrderBookSnapshot(
            symbol=symbol,
            timestamp=tick.timestamp,
            bids=[OrderBookLevel(price=tick.low, quantity=int(tick.volume * 0.5))],
            asks=[OrderBookLevel(price=tick.high, quantity=int(tick.volume * 0.5))],
        )
        ofi_result = self._ofi_analyzers[symbol].analyze(book)
        ofi_value = ofi_result.ofi

        regime_result = self._regime_detectors[symbol].detect(
            atr=snapshot.atr or 0.0, close_price=tick.close
        )
        atr_pct = regime_result.volatility_pct

        vpin_value = self._vpin_calculators[symbol].update(tick)

        # ── 3. Write to Redis ──────────────────────────────────────────────
        if self._redis:
            await self._write_to_redis(tick, snapshot, ofi_value, atr_pct)

        # ── 4. Fire post-tick callbacks (anomaly detector) ────────────────
        for cb in self._callbacks:
            try:
                await cb(tick, snapshot, ofi_value, vpin_value, regime_result)
            except Exception as exc:  # noqa: BLE001
                logger.error("TickBuffer: callback error: %s", exc)

    async def _write_to_redis(
        self,
        tick: Tick,
        snapshot: IndicatorSnapshot,
        ofi_value: float,
        atr_pct: float,
    ) -> None:
        """Write enriched tick data to Redis sorted sets."""
        symbol = tick.symbol
        ts = tick.timestamp if isinstance(tick.timestamp, float) else time.time()

        payload = json.dumps({
            "timestamp": ts,
            "close": tick.close,
            "open": tick.open,
            "high": tick.high,
            "low": tick.low,
            "volume": tick.volume,
            "rsi": snapshot.rsi,
            "macd_hist": snapshot.macd_hist,
            "macd_line": snapshot.macd_line,
            "macd_signal": snapshot.macd_signal,
            "atr": snapshot.atr,
            "atr_pct": atr_pct,
            "obv": snapshot.obv,
            "vwap": snapshot.vwap,
            "ema_9": snapshot.ema_9,
            "ema_21": snapshot.ema_21,
            "ema_55": snapshot.ema_55,
            "sma_20": snapshot.sma_20,
            "sma_50": snapshot.sma_50,
            "ofi": ofi_value,
            "signal_rsi_oversold": snapshot.signal_rsi_oversold,
            "signal_rsi_overbought": snapshot.signal_rsi_overbought,
            "signal_ema_9_gt_21": snapshot.signal_ema_9_gt_21,
            "signal_macd_positive": snapshot.signal_macd_positive,
            "signal_price_above_vwap": snapshot.signal_price_above_vwap,
        })

        assert self._redis is not None
        pipe = self._redis.pipeline(transaction=False)
        tick_key = f"ticks:{symbol}"
        meta_key = f"ticks:meta:{symbol}"

        # Write enriched tick to sorted set (score = timestamp)
        pipe.zadd(tick_key, {payload: ts})

        # Trim entries older than TTL
        cutoff = ts - _TICK_TTL_SECONDS
        pipe.zremrangebyscore(tick_key, "-inf", cutoff)

        # Evict if we exceed max ticks
        pipe.zremrangebyrank(tick_key, 0, -(_MAX_TICKS_PER_SYMBOL + 1))

        # Update metadata
        pipe.hset(meta_key, mapping={
            "last_update": str(ts),
            "tick_count": str(self._tick_counts[symbol]),
        })

        # Update volatility rank (score = ATR%)
        if atr_pct > 0:
            pipe.zadd("volatility_rank", {symbol: atr_pct})

        await pipe.execute()

    # ── Data access API ───────────────────────────────────────────────────

    async def get_indicator_snapshot(
        self,
        symbol: str,
        lookback_minutes: int = 60,
    ) -> list[dict]:
        """Retrieve the last ``lookback_minutes`` of enriched tick data from Redis.

        Called by worker agents when assembling context for Gemini.

        Args:
            symbol: The symbol to query.
            lookback_minutes: How far back to look (default: 60 minutes).

        Returns:
            List of dicts (newest last) with indicator snapshots.
        """
        if not self._redis:
            return []

        cutoff = time.time() - (lookback_minutes * 60)
        raw_entries = await self._redis.zrangebyscore(
            f"ticks:{symbol}",
            min=cutoff,
            max="+inf",
        )

        result = []
        for raw in raw_entries:
            try:
                result.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
        return result

    def get_current_indicators(self, symbol: str) -> IndicatorSnapshot | None:
        """Return the latest live indicator snapshot without a Redis round-trip.

        This is the fast path — reads from in-memory state updated on the
        last tick. Safe to call from the anomaly detector on every tick.
        """
        return self._latest_snapshots.get(symbol)

    def get_current_tick(self, symbol: str) -> Tick | None:
        """Return the most recent raw tick for a symbol."""
        return self._latest_raw_ticks.get(symbol)

    async def get_top_volatile_symbols(self, n: int) -> list[str]:
        """Return the top ``n`` symbols by ATR% from the Redis leaderboard.

        Called by the swarm orchestrator heartbeat loop every 120 seconds.
        """
        if not self._redis:
            return list(self._symbols)[:n]

        results = await self._redis.zrevrange("volatility_rank", 0, n - 1)
        return list(results) if results else list(self._symbols)[:n]

    @property
    def ready_symbols(self) -> list[str]:
        """Return symbols whose indicator suites have warmed up (≥55 ticks)."""
        return [s for s, suite in self._suites.items() if suite.ready]
