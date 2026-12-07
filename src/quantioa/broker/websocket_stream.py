"""
WebSocket Streamer — Multi-stream Hyperliquid L1 WebSocket Ingestion Engine (Phase 2).

Concurrently streams:
1. Ticker & Oracle Stream (BBO, Mark/Oracle Price, Volume, 1h Perpetual Funding Rate).
2. Full L2 Order Book Stream (Depth: 20-50 levels) with Sequence Gap Detection & REST Reload.
3. Public Trade Feed (P, Q, Side, t) for realistic order queue exhaustion modeling.

Connection Resilience:
- Heartbeat supervisor (15s ping check / 30s timeout reconnect).
- Symbol whitelist normalization against active crypto perp markets.
- Nanosecond latency chain tracking (t0 -> t1).
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
import time
from typing import Callable, Awaitable, Any

from quantioa.engine.event_types import MarketEvent
from quantioa.models.types import OrderBookLevel, OrderBookSnapshot, PublicTrade, Tick
from quantioa.broker.crypto_adapter import CryptoAdapter

logger = logging.getLogger(__name__)

SUPPORTED_SYMBOL_WHITELIST = {
    "BTC/USDC:USDC",
    "ETH/USDC:USDC",
    "SOL/USDC:USDC",
}


class WebSocketStreamer:
    """Streams live market data from Hyperliquid via ccxt.pro with sequence gap healing."""

    def __init__(
        self,
        adapter: CryptoAdapter,
        symbols: list[str] | None = None,
        heartbeat_interval: float = 15.0,
        silence_timeout: float = 30.0,
    ) -> None:
        self._adapter = adapter
        raw_symbols = symbols or ["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC"]
        # Symbol whitelist normalization
        self._symbols = [s for s in raw_symbols if s in SUPPORTED_SYMBOL_WHITELIST] or ["BTC/USDC:USDC"]

        self._tick_callbacks: list[Callable[[MarketEvent], Awaitable[None]]] = []
        self._book_callbacks: list[Callable[[OrderBookSnapshot], Awaitable[None]]] = []
        self._trade_callbacks: list[Callable[[PublicTrade], Awaitable[None]]] = []

        self._running = False
        self._tick_count = 0
        self._trade_count = 0
        self._book_update_count = 0
        self._last_message_time: float = 0.0

        self._heartbeat_interval = heartbeat_interval
        self._silence_timeout = silence_timeout
        # Set by the silence watchdog so start() restarts the streams instead of
        # treating the cancellation as a shutdown request (the bug that killed the
        # feed permanently after a single transient DNS hiccup).
        self._restart_requested = False
        # Strong references for fire-and-forget callback tasks. asyncio only keeps
        # weak references; unreferenced pending tasks can be GC'd silently.
        self._cb_tasks: set[asyncio.Task] = set()

        # Sequence gap detection
        self._last_seq: dict[str, int] = {}
        self._sequence_gaps_detected: int = 0
        self._rest_reloads_triggered: int = 0

        # Background tasks
        self._tasks: list[asyncio.Task] = []

    def register_callback(self, callback: Callable[[MarketEvent], Awaitable[None]]) -> None:
        """Register a handler to receive live MarketEvents."""
        self._tick_callbacks.append(callback)

    def register_order_book_callback(self, callback: Callable[[OrderBookSnapshot], Awaitable[None]]) -> None:
        """Register a handler to receive live L2 OrderBookSnapshots."""
        self._book_callbacks.append(callback)

    def register_trade_callback(self, callback: Callable[[PublicTrade], Awaitable[None]]) -> None:
        """Register a handler to receive live PublicTrades."""
        self._trade_callbacks.append(callback)

    def _spawn(self, coro) -> None:
        """Run a callback task with a strong reference (prevents silent GC cancellation)."""
        task = asyncio.create_task(coro)
        self._cb_tasks.add(task)
        task.add_done_callback(self._cb_tasks.discard)

    async def start(self) -> None:
        """Start streaming tickers, order books, and public trades."""
        self._running = True
        self._last_message_time = time.time()
        logger.info(
            "WebSocketStreamer started for %d whitelisted symbols: %s",
            len(self._symbols),
            ", ".join(self._symbols),
        )

        while self._running:
            try:
                # Launch concurrent stream loops and heartbeat supervisor
                self._tasks = [
                    asyncio.create_task(self._stream_tickers_loop()),
                    asyncio.create_task(self._stream_order_books_loop()),
                    asyncio.create_task(self._stream_trades_loop()),
                    asyncio.create_task(self._heartbeat_supervisor_loop()),
                ]
                await asyncio.gather(*self._tasks)
            except asyncio.CancelledError:
                if self._restart_requested:
                    # Silence watchdog asked for a supervised restart — reconnect.
                    self._restart_requested = False
                    logger.warning("WebSocket streams restarting after a silence event...")
                    await asyncio.sleep(1.0)
                    continue
                break
            except Exception as e:
                logger.error("WebSocket supervisor encounter error: %s. Reconnecting in 2s...", e)
                await self._cancel_subtasks()
                await asyncio.sleep(2.0)

    async def _cancel_subtasks(self) -> None:
        for t in self._tasks:
            if not t.done():
                t.cancel()
                with suppress(asyncio.CancelledError):
                    await t
        self._tasks.clear()

    async def stop(self) -> None:
        """Stop all streams gracefully."""
        self._running = False
        await self._cancel_subtasks()
        logger.info(
            "WebSocketStreamer stopped. Processed %d ticks, %d books, %d trades.",
            self._tick_count,
            self._book_update_count,
            self._trade_count,
        )

    # ─── 1. Ticker & Oracle Stream ─────────────────────────────────────────────

    async def _stream_tickers_loop(self) -> None:
        """Streams tickers, BBO, mark price, and 1h funding rate."""
        assert self._adapter._exchange is not None

        while self._running:
            try:
                tickers = await self._adapter._exchange.watch_tickers(self._symbols)
                t1_ns = time.time_ns()
                self._last_message_time = time.time()

                for symbol, ticker in tickers.items():
                    event = self._normalize_ticker(symbol, ticker, t1_ns)
                    if event:
                        self._tick_count += 1
                        for cb in self._tick_callbacks:
                            self._spawn(cb(event))

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("Ticker stream loop error: %s", e)
                await asyncio.sleep(0.2)

    def _normalize_ticker(self, symbol: str, ticker: dict[str, Any], t1_ns: int) -> MarketEvent | None:
        """Extract prices, BBO, and Hyperliquid 1-hour hourly funding rate."""
        try:
            info = ticker.get("info", {})
            # Hyperliquid perpetual settles hourly (1h funding rate)
            raw_funding = info.get("funding") or ticker.get("fundingRate") or 0.0
            funding_rate_1h = float(raw_funding)

            mark_price = float(info.get("markPx") or ticker.get("mark") or ticker.get("last", 0.0) or 0.0)
            oracle_price = float(info.get("oraclePx") or ticker.get("index") or mark_price)

            t0_ts = ticker.get("timestamp")
            t0_ns = int(t0_ts * 1_000_000) if t0_ts else t1_ns

            event = MarketEvent(
                symbol=symbol,
                timestamp=time.time(),
                price=float(ticker.get("last", 0.0) or 0.0),
                open=float(ticker.get("open", 0.0) or 0.0),
                high=float(ticker.get("high", 0.0) or 0.0),
                low=float(ticker.get("low", 0.0) or 0.0),
                close=float(ticker.get("last", 0.0) or 0.0),
                volume=float(ticker.get("baseVolume", 0.0) or 0.0),
                bid=float(ticker.get("bid", 0.0) or 0.0),
                ask=float(ticker.get("ask", 0.0) or 0.0),
                mark_price=mark_price,
                oracle_price=oracle_price,
                funding_rate_1h=funding_rate_1h,
                funding_rate=funding_rate_1h,
                is_historical=False,
            )

            # Attach latency attributes for downstream telemetry
            setattr(event, "_t0_exchange_ns", t0_ns)
            setattr(event, "_t1_ingest_ns", t1_ns)
            return event
        except Exception as e:
            logger.warning("Failed to normalize ticker for %s: %s", symbol, e)
            return None

    # ─── 2. Full L2 Order Book Stream & Gap Healing ────────────────────────────

    async def _stream_order_books_loop(self) -> None:
        """Streams L2 order book (depth: 20-50 levels) with sequence gap healing."""
        assert self._adapter._exchange is not None

        while self._running:
            try:
                for symbol in self._symbols:
                    # watch_order_book up to 50 depth levels
                    book = await self._adapter._exchange.watch_order_book(symbol, limit=50)
                    self._last_message_time = time.time()
                    await self._process_order_book_update(symbol, book)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("Order book stream error: %s", e)
                await asyncio.sleep(0.2)

    async def _process_order_book_update(self, symbol: str, book: dict[str, Any]) -> None:
        """Check sequence gap and dispatch normalized OrderBookSnapshot."""
        nonce = book.get("nonce")
        if nonce is not None:
            prev_seq = self._last_seq.get(symbol)
            if prev_seq is not None and nonce > prev_seq + 1:
                # Sequence gap detected! Heal by fetching instantaneous REST snapshot
                self._sequence_gaps_detected += 1
                logger.warning(
                    "Order book sequence gap on %s (expected %d, got %d). Triggering REST snapshot reload.",
                    symbol, prev_seq + 1, nonce,
                )
                await self._heal_order_book_snapshot(symbol)
                return
            self._last_seq[symbol] = nonce

        bids = [OrderBookLevel(price=float(p), quantity=float(q)) for p, q in book.get("bids", [])[:50]]
        asks = [OrderBookLevel(price=float(p), quantity=float(q)) for p, q in book.get("asks", [])[:50]]
        snapshot = OrderBookSnapshot(
            symbol=symbol,
            bids=bids,
            asks=asks,
            timestamp=time.time(),
        )

        self._book_update_count += 1
        for cb in self._book_callbacks:
            self._spawn(cb(snapshot))

    async def _heal_order_book_snapshot(self, symbol: str) -> None:
        """Reload order book snapshot via REST to eliminate stale depth state."""
        try:
            self._rest_reloads_triggered += 1
            fresh_book = await self._adapter._exchange.fetch_order_book(symbol, limit=50)
            if fresh_book.get("nonce"):
                self._last_seq[symbol] = fresh_book["nonce"]

            bids = [OrderBookLevel(price=float(p), quantity=float(q)) for p, q in fresh_book.get("bids", [])[:50]]
            asks = [OrderBookLevel(price=float(p), quantity=float(q)) for p, q in fresh_book.get("asks", [])[:50]]
            snapshot = OrderBookSnapshot(
                symbol=symbol,
                bids=bids,
                asks=asks,
                timestamp=time.time(),
            )
            for cb in self._book_callbacks:
                self._spawn(cb(snapshot))
            logger.info("Order book REST snapshot successfully reloaded for %s", symbol)
        except Exception as e:
            logger.error("Failed to reload REST order book for %s: %s", symbol, e)

    # ─── 3. Public Trade Feed ──────────────────────────────────────────────────

    async def _stream_trades_loop(self) -> None:
        """Streams public executions for queue exhaustion modeling."""
        assert self._adapter._exchange is not None

        while self._running:
            try:
                for symbol in self._symbols:
                    trades = await self._adapter._exchange.watch_trades(symbol)
                    self._last_message_time = time.time()
                    for trade in trades:
                        self._trade_count += 1
                        pt = PublicTrade(
                            symbol=symbol,
                            price=float(trade.get("price", 0.0)),
                            quantity=float(trade.get("amount", 0.0)),
                            side=str(trade.get("side", "buy")).lower(),
                            timestamp=float(trade.get("timestamp", time.time() * 1000) / 1000.0),
                            trade_id=str(trade.get("id", "")),
                        )
                        for cb in self._trade_callbacks:
                            self._spawn(cb(pt))

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("Trades stream error: %s", e)
                await asyncio.sleep(0.2)

    # ─── 4. Heartbeat Supervisor ───────────────────────────────────────────────

    async def _heartbeat_supervisor_loop(self) -> None:
        """Automated ping/pong and silence monitor."""
        while self._running:
            try:
                await asyncio.sleep(self._heartbeat_interval)
                now = time.time()
                silence_duration = now - self._last_message_time

                if silence_duration > self._silence_timeout:
                    logger.warning(
                        "WebSocket silence detected (%.1fs > %.1fs timeout). Triggering immediate reconnect.",
                        silence_duration,
                        self._silence_timeout,
                    )
                    # Request a supervised restart (NOT a shutdown): start() must
                    # recreate the stream tasks instead of exiting.
                    self._restart_requested = True
                    await self._cancel_subtasks()
                    break

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Heartbeat supervisor error: %s", e)

    @property
    def status(self) -> dict[str, Any]:
        return {
            "running": self._running,
            "symbols": self._symbols,
            "tick_count": self._tick_count,
            "trade_count": self._trade_count,
            "book_update_count": self._book_update_count,
            "sequence_gaps_detected": self._sequence_gaps_detected,
            "rest_reloads_triggered": self._rest_reloads_triggered,
            "last_message_ago_sec": round(time.time() - self._last_message_time, 1) if self._last_message_time else None,
        }
