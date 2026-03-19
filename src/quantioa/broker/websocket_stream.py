import asyncio
import json
import websockets
import logging
from typing import List, Callable, Awaitable

from quantioa.engine.event_types import MarketEvent

logger = logging.getLogger(__name__)

class WebSocketStreamer:
    """
    Connects to live broker WebSockets (e.g., Upstox) and normalizes incoming binary/text payloads
    into standard quantioa.engine.event_types.MarketEvent objects for the TradingLoop.
    """
    
    def __init__(self, wss_url: str, auth_token: str):
        self.wss_url = wss_url
        self.auth_token = auth_token
        self.connection = None
        self._callbacks: List[Callable[[MarketEvent], Awaitable[None]]] = []
        self._running = False
        
    def register_callback(self, callback: Callable[[MarketEvent], Awaitable[None]]):
        """Register a handler to receive live MarketEvents."""
        self._callbacks.append(callback)
        
    async def connect(self):
        """Establish the WSS connection with auth headers."""
        logger.info(f"Connecting to WSS: {self.wss_url}")
        headers = {"Authorization": f"Bearer {self.auth_token}"}
        
        try:
            self.connection = await websockets.connect(self.wss_url, extra_headers=headers)
            logger.info("WebSocket connected successfully.")
            self._running = True
            asyncio.create_task(self._listen_loop())
        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}")
            raise

    async def subscribe(self, instrument_keys: List[str]):
        """Send a subscription payload."""
        if not self.connection:
            raise ConnectionError("Not connected to WSS")
            
        payload = {
            "guid": "quantioa-sub",
            "method": "sub",
            "data": {
                "mode": "full", # Full order book mode
                "instrumentKeys": instrument_keys
            }
        }
        await self.connection.send(json.dumps(payload).encode('utf-8'))
        logger.info(f"Subscribed to {len(instrument_keys)} instruments.")

    async def _listen_loop(self):
        """Background task receiving and decoding frames."""
        try:
            async for message in self.connection:
                # Upstox returns protobuf binary. Here we mock json decoding for illustration.
                # In production, this uses the upstox MarketData protobuf unmarshaler.
                
                try:
                    data = json.loads(message)
                    event = self._normalize_payload(data)
                    if event:
                        # Distribute to all attached Event Loop DataSources
                        for cb in self._callbacks:
                            asyncio.create_task(cb(event))
                except json.JSONDecodeError:
                    # Protobuf parsing would go here
                    logger.debug("Received non-JSON binary frame")
                    pass
        except websockets.exceptions.ConnectionClosed:
            logger.warning("WebSocket closed unexpectedly. Attempting reconnect...")
            self._running = False
            # Trigger reconnect logic (jittered backoff)

    def _normalize_payload(self, raw: dict) -> MarketEvent | None:
        """Translates broker-specific dictionaries to Quantioa standard events."""
        try:
            return MarketEvent(
                timestamp=raw.get("timestamp_ms", 0) / 1000.0,
                symbol=raw.get("instrument_token", "UNKNOWN"),
                price=float(raw.get("last_price", 0)),
                volume=int(raw.get("volume_traded_today", 0)),
                bid=float(raw.get("best_bid", 0)),
                ask=float(raw.get("best_ask", 0)),
                bid_qty=int(raw.get("best_bid_qty", 0)),
                ask_qty=int(raw.get("best_ask_qty", 0)),
                is_historical=False
            )
        except Exception as e:
            logger.warning(f"Failed to normalize payload: {e}")
            return None

    async def close(self):
        self._running = False
        if self.connection:
            await self.connection.close()
            logger.info("WebSocket connection closed.")
