"""
Data Service — market data collection and streaming.

Handles:
- OHLCV historical data collection
- WebSocket market data streaming via ccxt.pro (Hyperliquid)
- Candle aggregation (1M → 5M → 15M → 1H → 4H → 1D)
- Data storage to TimescaleDB / PostgreSQL
"""

from fastapi import FastAPI
from contextlib import asynccontextmanager, suppress
import asyncio
import json
import os
import time
import logging

try:
    import redis.asyncio as aioredis
except Exception:  # pragma: no cover
    aioredis = None

from quantioa.broker.crypto_adapter import CryptoAdapter
from quantioa.services.data.kafka_producer import MarketDataPublisher
from quantioa.services.data.fast_path import FastPathRiskGuard
from quantioa.portfolio.universe import CRYPTO_PERP_ASSETS

logger = logging.getLogger(__name__)

# --- Global State ---
market_publisher: MarketDataPublisher | None = None
from quantioa.broker.websocket_stream import WebSocketStreamer
ws_client: WebSocketStreamer | None = None
fast_path_guard: FastPathRiskGuard | None = None
streamer_task: asyncio.Task | None = None
streamer_watchdog_task: asyncio.Task | None = None
subscription_listener_task: asyncio.Task | None = None


async def _listen_market_subscriptions(ws: "WebSocketStreamer") -> None:
    """Listen to Redis Pub/Sub `market:subscribe` for on-demand L2/trade symbols."""
    if aioredis is None:
        return
    redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
    while True:
        client = None
        pubsub = None
        try:
            client = aioredis.from_url(redis_url, decode_responses=True)
            pubsub = client.pubsub()
            await pubsub.subscribe("market:subscribe")
            logger.info("Subscribed to Redis channel market:subscribe for dynamic symbols")
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                raw = message.get("data")
                sym = None
                if isinstance(raw, str):
                    try:
                        parsed = json.loads(raw)
                        sym = parsed.get("symbol") if isinstance(parsed, dict) else str(parsed)
                    except Exception:
                        sym = raw.strip()
                if sym:
                    ws.subscribe_symbol(sym)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.debug("Redis market:subscribe listener reconnecting: %s", exc)
            await asyncio.sleep(5.0)
        finally:
            if pubsub is not None:
                with suppress(Exception):
                    await pubsub.close()
            if client is not None:
                with suppress(Exception):
                    await client.aclose()


async def _streamer_watchdog(ws: "WebSocketStreamer") -> None:
    """Restart the market-data streamer if it goes silent — never stay blind.

    Protects against any silent stream death (supervisor bug, DNS outage, GC,
    zombie sockets). Restarts the whole streamer task when no message has
    arrived for >120s.
    """
    global streamer_task
    while True:
        try:
            await asyncio.sleep(20.0)
            last = float(getattr(ws, "_last_message_time", 0.0) or 0.0)
            stale = (time.time() - last) if last else 1e9
            if stale > 120.0:
                logger.critical(
                    "MARKET DATA FEED STALE for %.0fs — restarting streamer", stale
                )
                ws._running = False
                ws._restart_requested = False
                await ws._cancel_subtasks()
                ws._running = True
                ws._last_message_time = time.time()
                streamer_task = asyncio.create_task(ws.start())
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Streamer watchdog error: %s", exc)

async def process_incoming_tick(tick):
    """Callback for every tick received from the broker WS."""
    t1_ns = time.time_ns()
    
    # 1. Evaluate Fast-Path Risk Guard (Sub-10ms bypass)
    if fast_path_guard:
        await fast_path_guard.evaluate_tick(tick)
        
    # 2. Publish to Kafka (Partitioned by symbol with latency chain)
    if market_publisher:
        if hasattr(tick, "model_dump"):
            tick_dict = tick.model_dump()
        else:
            import dataclasses
            tick_dict = dataclasses.asdict(tick)
        
        tick_dict["event_type"] = "tick"
        tick_dict["mark_price"] = getattr(tick, "mark_price", tick_dict.get("close", 0.0))
        tick_dict["oracle_price"] = getattr(tick, "oracle_price", tick_dict.get("close", 0.0))
        tick_dict["funding_rate_1h"] = getattr(tick, "funding_rate_1h", 0.0)
        tick_dict["bid"] = getattr(tick, "bid", tick_dict.get("bid", 0.0))
        tick_dict["ask"] = getattr(tick, "ask", tick_dict.get("ask", 0.0))
        tick_dict["_t0_exchange_ns"] = getattr(tick, "_t0_exchange_ns", t1_ns)
        tick_dict["_t1_ingest_ns"] = getattr(tick, "_t1_ingest_ns", t1_ns)
        
        await market_publisher.publish_tick(tick_dict)


async def process_incoming_order_book(book):
    """Callback for L2 order book depth updates from WS."""
    if market_publisher:
        bids = [(lvl.price, lvl.quantity) for lvl in book.bids]
        asks = [(lvl.price, lvl.quantity) for lvl in book.asks]
        payload = {
            "event_type": "order_book",
            "symbol": book.symbol,
            "bids": bids,
            "asks": asks,
            "timestamp": book.timestamp,
            "_t1_ingest_ns": time.time_ns(),
        }
        await market_publisher.publish_tick(payload)


async def process_incoming_trade(trade):
    """Callback for public trades from WS."""
    if market_publisher:
        payload = {
            "event_type": "trade",
            "symbol": trade.symbol,
            "price": trade.price,
            "quantity": trade.quantity,
            "side": trade.side,
            "timestamp": trade.timestamp,
            "_t1_ingest_ns": time.time_ns(),
        }
        await market_publisher.publish_tick(payload)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global market_publisher, ws_client, fast_path_guard
    global streamer_task, streamer_watchdog_task, subscription_listener_task
    
    # 1. Start Kafka Publisher
    market_publisher = MarketDataPublisher(topic="market_data")
    await market_publisher.connect()
    
    # 2. Start Fast-Path Guard
    fast_path_guard = FastPathRiskGuard()

    # 3. Start WebSocket Client (crypto adapter + streamer)
    initial_symbols = list(CRYPTO_PERP_ASSETS.keys())[:10]
    logger.info("Data service will stream allMids + L2/trades for: %s", initial_symbols)
    
    adapter = CryptoAdapter(user_id="data-service-default")
    await adapter.connect()
    
    ws_client = WebSocketStreamer(
        adapter,
        symbols=initial_symbols,
        max_active_symbols=20,
        all_mids=True,
    )
    ws_client.register_callback(process_incoming_tick)
    ws_client.register_order_book_callback(process_incoming_order_book)
    ws_client.register_trade_callback(process_incoming_trade)
    
    # Strong references: asyncio only keeps weak refs to tasks, and unreferenced
    # tasks can be garbage-collected mid-flight (silent feed death).
    streamer_task = asyncio.create_task(ws_client.start())
    streamer_watchdog_task = asyncio.create_task(_streamer_watchdog(ws_client))
    subscription_listener_task = asyncio.create_task(_listen_market_subscriptions(ws_client))

    yield

    if subscription_listener_task and not subscription_listener_task.done():
        subscription_listener_task.cancel()
        with suppress(asyncio.CancelledError):
            await subscription_listener_task
    if streamer_watchdog_task and not streamer_watchdog_task.done():
        streamer_watchdog_task.cancel()
        with suppress(asyncio.CancelledError):
            await streamer_watchdog_task
    if ws_client:
        await ws_client.stop()
    await adapter.disconnect()
    
    if market_publisher:
        await market_publisher.close()
    if fast_path_guard:
        await fast_path_guard.client.aclose()


app = FastAPI(title="Quantioa Data Service", version="0.1.0", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "healthy", "service": "data-service"}


@app.get("/ohlcv/{symbol:path}")
async def get_ohlcv(symbol: str, interval: str = "1D", limit: int = 100):
    """Get historical OHLCV data."""
    return {"symbol": symbol, "interval": interval, "limit": limit, "data": []}


@app.get("/stream/{symbol:path}")
async def stream_info(symbol: str):
    """Get streaming connection info for a symbol."""
    return {
        "symbol": symbol,
        "active_symbols": ws_client._symbols if ws_client else [],
        "all_mids": bool(ws_client and ws_client._all_mids),
    }


@app.post("/subscribe/{symbol:path}")
async def subscribe_symbol(symbol: str):
    """Dynamically subscribe to L2 order book and public trades for a symbol."""
    if ws_client is None:
        return {"status": "offline", "symbol": symbol}
    active = ws_client.subscribe_symbol(symbol)
    return {"status": "subscribed", "symbol": symbol, "active_symbols": active}
