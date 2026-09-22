"""
WebSocket Streamer — normalizes live exchange WebSocket feeds into MarketEvents.

Crypto pivot: uses ccxt.pro watch_* methods via CryptoAdapter instead of
raw Upstox protobuf decoding. The CryptoAdapter handles all exchange-specific
normalization internally.

Architecture:
    CryptoAdapter.watch_ticks() → WebSocketStreamer → MarketEvent → callbacks
"""

import asyncio
import logging
import time
from typing import Callable, Awaitable

from quantioa.engine.event_types import MarketEvent
from quantioa.broker.crypto_adapter import CryptoAdapter

logger = logging.getLogger(__name__)


class WebSocketStreamer:
    """Streams live market data from a CryptoAdapter into MarketEvent callbacks.

    Uses the CryptoAdapter's watch_ticks() WebSocket generator for data.
    Handles reconnection, backpressure, and event normalization.

    Usage::

        adapter = CryptoAdapter(user_id="0xabc...")
        await adapter.connect()

        streamer = WebSocketStreamer(adapter, symbols=["BTC/USDC:USDC", "ETH/USDC:USDC"])
        streamer.register_callback(on_tick)
        await streamer.start()
    """

    def __init__(
        self,
        adapter: CryptoAdapter,
        symbols: list[str] | None = None,
    ) -> None:
        self._adapter = adapter
        self._symbols = symbols or ["BTC/USDC:USDC", "ETH/USDC:USDC"]
        self._callbacks: list[Callable[[MarketEvent], Awaitable[None]]] = []
        self._running = False
        self._tick_count = 0
        self._last_tick_time: float = 0.0

    def register_callback(self, callback: Callable[[MarketEvent], Awaitable[None]]) -> None:
        """Register a handler to receive live MarketEvents."""
        self._callbacks.append(callback)

    async def start(self) -> None:
        """Start streaming ticks from the exchange.

        Runs indefinitely until stop() is called.
        """
        self._running = True
        logger.info(
            "WebSocketStreamer starting for %d symbols: %s",
            len(self._symbols),
            ", ".join(self._symbols),
        )

        while self._running:
            try:
                await self._stream_loop()
            except Exception as e:
                logger.error("WebSocket stream error: %s, reconnecting in 2s...", e)
                await asyncio.sleep(2)

    async def _stream_loop(self) -> None:
        """Core streaming loop using CryptoAdapter's watch methods."""
        assert self._adapter._exchange is not None

        while self._running:
            try:
                # Watch tickers for all subscribed symbols
                tickers = await self._adapter._exchange.watch_tickers(self._symbols)

                for symbol, ticker in tickers.items():
                    event = self._normalize_ticker(symbol, ticker) # type: ignore
                    if event:
                        self._tick_count += 1
                        self._last_tick_time = time.time()

                        # Dispatch to all registered callbacks
                        for cb in self._callbacks:
                            asyncio.create_task(cb(event)) # type: ignore

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("Tick processing error: %s", e)
                await asyncio.sleep(0.1)

    def _normalize_ticker(self, symbol: str, ticker: dict) -> MarketEvent | None:
        """Convert a ccxt ticker dict into a MarketEvent."""
        try:
            return MarketEvent(
                symbol=symbol,
                timestamp=time.time(),
                price=float(ticker.get("last", 0)),
                open=float(ticker.get("open", 0) or 0),
                high=float(ticker.get("high", 0) or 0),
                low=float(ticker.get("low", 0) or 0),
                close=float(ticker.get("last", 0)),
                volume=float(ticker.get("baseVolume", 0) or 0),
                bid=float(ticker.get("bid", 0) or 0),
                ask=float(ticker.get("ask", 0) or 0),
                is_historical=False,
            )
        except Exception as e:
            logger.warning("Failed to normalize ticker for %s: %s", symbol, e)
            return None

    async def stop(self) -> None:
        """Stop the streaming loop."""
        self._running = False
        logger.info(
            "WebSocketStreamer stopped. Total ticks processed: %d",
            self._tick_count,
        )

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def tick_count(self) -> int:
        return self._tick_count

    @property
    def last_tick_time(self) -> float:
        return self._last_tick_time

    def get_status(self) -> dict:
        """Status for monitoring."""
        return {
            "running": self._running,
            "symbols": self._symbols,
            "tick_count": self._tick_count,
            "last_tick_ago_sec": round(time.time() - self._last_tick_time, 1) if self._last_tick_time else None,
            "callbacks": len(self._callbacks),
        }
