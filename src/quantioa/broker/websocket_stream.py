import asyncio
import json
import websockets
import logging
from typing import List, Callable, Awaitable

from quantioa.engine.event_types import MarketEvent
from quantioa.broker.proto.MarketDataFeed_pb2 import FeedResponse
from google.protobuf.json_format import MessageToDict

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
                try:
                    # Attempt JSON decode first (for control messages)
                    data = json.loads(message)
                except json.JSONDecodeError:
                    # Protobuf binary frame from Upstox MarketDataFeed
                    try:
                        feed_response = FeedResponse()
                        feed_response.ParseFromString(message)
                        data = MessageToDict(feed_response, preserving_proto_field_name=True)
                        
                        # Data is structured like {"feeds": {"NSE_EQ|INE123": {"fullFeed": {"marketFF": {"ltpc": {"ltp": ...}}}}}}
                        if "feeds" in data:
                            for instrument_key, feed in data["feeds"].items():
                                event = self._normalize_protobuf_feed(instrument_key, feed)
                                if event:
                                    for cb in self._callbacks:
                                        asyncio.create_task(cb(event))
                    except Exception as e:
                        logger.warning(f"Failed to decode Protobuf frame: {e}")
                        continue
                else:
                    # If it WAS JSON (e.g. initial connection success message)
                    event = self._normalize_payload(data)
                    if event:
                        for cb in self._callbacks:
                            asyncio.create_task(cb(event))

        except websockets.exceptions.ConnectionClosed:
            logger.warning("WebSocket closed unexpectedly. Attempting reconnect...")
            self._running = False
            asyncio.create_task(self._reconnect())

    async def _reconnect(self):
        """Exponential backoff reconnection."""
        retries = 0
        while not self._running and retries < 5:
            await asyncio.sleep(2 ** retries)
            try:
                await self.connect()
                # Tracking instrument_keys state would allow automatic resubscription here
                break
            except Exception:
                retries += 1
        if not self._running:
            logger.error("Failed to reconnect after multiple attempts.")

    def _normalize_protobuf_feed(self, instrument_key: str, feed: dict) -> MarketEvent | None:
        """Translates Upstox protobuf dict to MarketEvent."""
        try:
            if "fullFeed" in feed and "marketFF" in feed["fullFeed"]:
                ff = feed["fullFeed"]["marketFF"]
                ltpc = ff.get("ltpc", {})
                market_level = ff.get("marketLevel", {})
                bids_asks = market_level.get("bidAskQuote", [])
                
                best_bid = 0.0
                best_ask = 0.0
                best_bid_qty = 0
                best_ask_qty = 0
                
                if bids_asks and len(bids_asks) > 0:
                    best_bid = float(bids_asks[0].get("bidP", 0))
                    best_bid_qty = int(bids_asks[0].get("bidQ", 0))
                    best_ask = float(bids_asks[0].get("askP", 0))
                    best_ask_qty = int(bids_asks[0].get("askQ", 0))

                return MarketEvent(
                    timestamp=ff.get("ltpc", {}).get("ltt", 0) / 1000.0,
                    symbol=instrument_key,
                    price=float(ltpc.get("ltp", 0)),
                    volume=int(ff.get("vtt", 0)),
                    bid=best_bid,
                    ask=best_ask,
                    bid_qty=best_bid_qty,
                    ask_qty=best_ask_qty,
                    is_historical=False
                )
        except Exception as e:
            logger.warning(f"Failed to normalize protobuf payload: {e}")
            return None

    def _normalize_payload(self, raw: dict) -> MarketEvent | None:
        """Translates basic JSON to Quantioa standard events (fallback)."""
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
            logger.warning(f"Failed to normalize JSON payload: {e}")
            return None

    async def close(self):
        self._running = False
        if self.connection:
            await self.connection.close()
            logger.info("WebSocket connection closed.")
