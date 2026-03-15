"""
Async Upstox WebSocket consumer.
"""

import asyncio
import importlib
import json
import logging
import time

import websockets

from quantioa.config import settings
from quantioa.models.types import Tick

logger = logging.getLogger(__name__)


class UpstoxWebSocketClient:
    """Connects to Upstox Market Data Feed."""

    def __init__(self, api_key: str, access_token: str, circuit_breaker=None):
        self.api_key = api_key
        self.access_token = access_token
        self.url = settings.upstox_ws_url
        self._ws = None
        self._subscriptions: set[str] = set()
        self._callbacks = []
        # Optional circuit breaker (DataFeedCircuitBreaker or compatible)
        self._circuit_breaker = circuit_breaker

    def register_callback(self, callback) -> None:
        """Register an async function to receive Ticks."""
        self._callbacks.append(callback)

    def subscribe(self, instrument_keys: list[str]) -> None:
        """Add instruments to the subscription list."""
        self._subscriptions.update(instrument_keys)
        # If already connected, send the subscription message immediately
        if self._ws and self._ws.open:
            asyncio.create_task(self._send_subscription(instrument_keys))

    async def _send_subscription(self, instrument_keys: list[str]) -> None:
        """Send the protobuf/JSON subscription message to Upstox."""
        req = {
            "guid": "quantioa-1",
            "method": "sub",
            "data": {
                "mode": "full",
                "instrumentKeys": list(instrument_keys)
            }
        }
        await self._ws.send(json.dumps(req))
        logger.info("Subscribed to %d instruments on Upstox WS", len(instrument_keys))

    @staticmethod
    def _safe_float(value, default: float = 0.0) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def _decode_binary_message(self, message: bytes) -> dict | None:
        """Decode binary frame into a dict (protobuf preferred, JSON fallback)."""
        try:
            return json.loads(message.decode("utf-8"))
        except Exception:
            pass

        # Best-effort protobuf decode for Upstox market feed responses.
        # We keep imports dynamic because protobuf/upstox SDK may be optional.
        candidates = [
            ("upstox_client.feeder.proto.MarketDataFeed_pb2", "FeedResponse"),
            ("upstox_client.feed.market_data_feed_pb2", "FeedResponse"),
        ]

        for module_name, message_name in candidates:
            try:
                module = importlib.import_module(module_name)
                message_cls = getattr(module, message_name)
                payload = message_cls()
                payload.ParseFromString(message)

                from google.protobuf.json_format import MessageToDict
                return MessageToDict(payload, preserving_proto_field_name=True)
            except Exception:
                continue

        return None

    def _extract_ticks(self, payload: dict) -> list[Tick]:
        """Normalize feed payload into one-or-more Tick objects."""
        ticks: list[Tick] = []

        # Legacy/JSON fallback single-tick payload.
        if "symbol" in payload:
            ticks.append(
                Tick(
                    timestamp=self._safe_float(payload.get("timestamp"), time.time()),
                    symbol=str(payload["symbol"]),
                    open=self._safe_float(payload.get("open")),
                    high=self._safe_float(payload.get("high")),
                    low=self._safe_float(payload.get("low")),
                    close=self._safe_float(payload.get("close")),
                    volume=self._safe_float(payload.get("volume")),
                )
            )
            return ticks

        # V3-like payload shape: {"type": "live_feed", "feeds": {...}}
        feeds = payload.get("feeds", {}) if isinstance(payload, dict) else {}
        if not isinstance(feeds, dict):
            return ticks

        for instrument_key, tick_data in feeds.items():
            if not isinstance(tick_data, dict):
                continue

            ltpc = tick_data.get("ltpc", {}) if isinstance(tick_data.get("ltpc"), dict) else {}

            ohlc_data = tick_data.get("ohlc")
            day_ohlc = {}
            if isinstance(ohlc_data, list) and ohlc_data:
                day_ohlc = ohlc_data[0] if isinstance(ohlc_data[0], dict) else {}
            elif isinstance(ohlc_data, dict):
                day_ohlc = ohlc_data

            close = self._safe_float(
                ltpc.get("ltp", tick_data.get("last_price", tick_data.get("close", 0.0)))
            )
            ticks.append(
                Tick(
                    timestamp=self._safe_float(ltpc.get("ltt"), time.time()),
                    symbol=str(instrument_key),
                    open=self._safe_float(day_ohlc.get("open", tick_data.get("open", close))),
                    high=self._safe_float(day_ohlc.get("high", tick_data.get("high", close))),
                    low=self._safe_float(day_ohlc.get("low", tick_data.get("low", close))),
                    close=close,
                    volume=self._safe_float(day_ohlc.get("volume", tick_data.get("volume", 0.0))),
                )
            )

        return ticks

    async def connect_and_listen(self) -> None:
        """Establish connection and listen in an infinite loop."""
        headers = {
            "Api-Version": "2.0",
            "Authorization": f"Bearer {self.access_token}"
        }
        
        while True:
            try:
                logger.info("Connecting to Upstox Market Data WS: %s", self.url)
                async with websockets.connect(self.url, extra_headers=headers) as ws:
                    self._ws = ws
                    logger.info("Successfully connected to Upstox WS.")

                    # Record successful connection
                    if self._circuit_breaker:
                        await self._circuit_breaker.record_success()

                    if self._subscriptions:
                        await self._send_subscription(list(self._subscriptions))

                    async for message in ws:
                        await self._handle_message(message)
                        # Reset failure count on every successful message
                        if self._circuit_breaker:
                            await self._circuit_breaker.record_success()

            except websockets.exceptions.ConnectionClosed:
                logger.warning("Upstox WS Connection closed. Reconnecting in 5s...")
                if self._circuit_breaker:
                    await self._circuit_breaker.record_failure()
                await asyncio.sleep(5)
            except Exception as e:
                logger.error("Upstox WS Error: %s. Reconnecting in 5s...", e)
                if self._circuit_breaker:
                    await self._circuit_breaker.record_failure()
                await asyncio.sleep(5)

    async def _handle_message(self, message: bytes | str) -> None:
        """Decode the incoming message and trigger callbacks."""
        try:
            if isinstance(message, str):
                data = json.loads(message)
            else:
                data = self._decode_binary_message(message)
                if data is None:
                    logger.warning(
                        "Dropped binary WS frame: no JSON/protobuf decoder available"
                    )
                    return

            ticks = self._extract_ticks(data)
            if not ticks:
                return

            for tick in ticks:
                tasks = [cb(tick) for cb in self._callbacks]
                if tasks:
                    await asyncio.gather(*tasks)

        except Exception as e:
            logger.error("Failed to decode WS message: %s", e)
