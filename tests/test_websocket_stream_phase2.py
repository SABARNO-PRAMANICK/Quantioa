"""
Comprehensive Test Suite for Phase 2: Live Ingestion & WebSocket Hardening.

Covers:
1. Symbol Whitelist Filtering & Normalization.
2. Multi-Stream Ingestion (Tickers, L2 Order Books, Public Trades).
3. Ticker Normalization with Hyperliquid 1-Hour Funding, Mark Price, and Latency Stamps.
4. L2 Order Book Stream with Sequence Gap Detection & REST Reload Healing.
5. Public Trade Feed Dispatching for Queue Exhaustion.
6. Heartbeat Supervisor & Silence Timeout Reconnection.
7. Kafka Publisher binary serialization (orjson) and Symbol Partitioning.
8. Data Service Pipeline Integration.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from quantioa.broker.websocket_stream import WebSocketStreamer, SUPPORTED_SYMBOL_WHITELIST
from quantioa.engine.event_types import MarketEvent
from quantioa.models.types import OrderBookSnapshot, PublicTrade, Tick
from quantioa.services.data.kafka_producer import MarketDataPublisher
from quantioa.services.data.main import process_incoming_tick


class MockExchange:
    """Mock ccxt.pro exchange client for WebSocket streamer testing."""

    def __init__(self) -> None:
        self.watch_tickers = AsyncMock()
        self.watch_order_book = AsyncMock()
        self.watch_trades = AsyncMock()
        self.fetch_order_book = AsyncMock()


class MockAdapter:
    """Mock CryptoAdapter wrapper."""

    def __init__(self, exchange: MockExchange) -> None:
        self._exchange = exchange


@pytest.fixture
def mock_exchange() -> MockExchange:
    return MockExchange()


@pytest.fixture
def mock_adapter(mock_exchange: MockExchange) -> MockAdapter:
    return MockAdapter(mock_exchange)


# ─── 1. Whitelist Filtering & Normalization ───────────────────────────────────

def test_symbol_whitelist_filtering(mock_adapter):
    """Ensure unsupported symbols are filtered and supported crypto perp symbols retained."""
    streamer = WebSocketStreamer(
        mock_adapter,
        symbols=["BTC/USDC:USDC", "INVALID/PAIR", "ETH/USDC:USDC", "AAPL"],
    )
    assert streamer._symbols == ["BTC/USDC:USDC", "ETH/USDC:USDC"]


def test_symbol_whitelist_empty_fallback(mock_adapter):
    """Ensure all invalid symbols fallback safely to default whitelisted BTC perp."""
    streamer = WebSocketStreamer(mock_adapter, symbols=["INVALID1", "INVALID2"])
    assert streamer._symbols == ["BTC/USDC:USDC"]


# ─── 2. Ticker Normalization & Hyperliquid 1h Funding ──────────────────────────

def test_normalize_ticker_hyperliquid_fields(mock_adapter):
    """Verify 1-hour perpetual funding rate, mark price, oracle price, and latency stamps."""
    streamer = WebSocketStreamer(mock_adapter)
    ticker_payload = {
        "symbol": "BTC/USDC:USDC",
        "last": 65432.5,
        "open": 64000.0,
        "high": 66000.0,
        "low": 63500.0,
        "baseVolume": 1250.0,
        "bid": 65430.0,
        "ask": 65435.0,
        "timestamp": 1700000000123,  # ms
        "info": {
            "funding": "0.00015",  # 1h funding rate (0.015%)
            "markPx": "65433.0",
            "oraclePx": "65431.0",
        },
    }

    t1_ns = 1700000000123000000
    event = streamer._normalize_ticker("BTC/USDC:USDC", ticker_payload, t1_ns)

    assert event is not None
    assert event.symbol == "BTC/USDC:USDC"
    assert event.price == 65432.5
    assert event.bid == 65430.0
    assert event.ask == 65435.0
    assert getattr(event, "funding_rate_1h") == 0.00015
    assert getattr(event, "mark_price") == 65433.0
    assert getattr(event, "oracle_price") == 65431.0
    assert getattr(event, "_t0_exchange_ns") == 1700000000123 * 1_000_000
    assert getattr(event, "_t1_ingest_ns") == t1_ns


# ─── 3. Multi-Stream Ingestion Callbacks ───────────────────────────────────────

@pytest.mark.asyncio
async def test_ticker_stream_callback_dispatch(mock_adapter, mock_exchange):
    """Test ticker stream receives data and triggers registered callbacks."""
    streamer = WebSocketStreamer(mock_adapter, symbols=["BTC/USDC:USDC"])
    received_events: list[MarketEvent] = []

    async def on_tick(event: MarketEvent):
        received_events.append(event)

    streamer.register_callback(on_tick)

    # Mock watch_tickers to return one batch then cancel
    mock_exchange.watch_tickers.side_effect = [
        {
            "BTC/USDC:USDC": {
                "last": 65000.0,
                "bid": 64995.0,
                "ask": 65005.0,
                "baseVolume": 10.0,
                "info": {"funding": "0.0001", "markPx": "65002.0", "oraclePx": "65001.0"},
            }
        },
        asyncio.CancelledError(),
    ]

    streamer._running = True
    await streamer._stream_tickers_loop()
    await asyncio.sleep(0.05)  # Allow background callback tasks to finish

    assert len(received_events) == 1
    assert received_events[0].symbol == "BTC/USDC:USDC"
    assert received_events[0].price == 65000.0
    assert streamer._tick_count == 1


# ─── 4. L2 Order Book Stream & Sequence Gap Detection ──────────────────────────

@pytest.mark.asyncio
async def test_order_book_in_sequence_dispatch(mock_adapter):
    """Test normal in-sequence order book updates dispatch OrderBookSnapshot."""
    streamer = WebSocketStreamer(mock_adapter, symbols=["BTC/USDC:USDC"])
    received_books: list[OrderBookSnapshot] = []

    async def on_book(book: OrderBookSnapshot):
        received_books.append(book)

    streamer.register_order_book_callback(on_book)

    book_update_1 = {
        "nonce": 100,
        "bids": [[65000.0, 1.5], [64990.0, 2.0]],
        "asks": [[65010.0, 1.0], [65020.0, 3.0]],
    }
    book_update_2 = {
        "nonce": 101,
        "bids": [[65001.0, 1.8], [64990.0, 2.0]],
        "asks": [[65009.0, 1.2], [65020.0, 3.0]],
    }

    await streamer._process_order_book_update("BTC/USDC:USDC", book_update_1)
    await streamer._process_order_book_update("BTC/USDC:USDC", book_update_2)
    await asyncio.sleep(0.05)

    assert len(received_books) == 2
    assert streamer._sequence_gaps_detected == 0
    assert streamer._rest_reloads_triggered == 0
    assert streamer._last_seq["BTC/USDC:USDC"] == 101
    assert len(received_books[0].bids) == 2
    assert received_books[0].bids[0].price == 65000.0


@pytest.mark.asyncio
async def test_order_book_sequence_gap_heals_via_rest(mock_adapter, mock_exchange):
    """Sequence gap (nonce jump > prev + 1) triggers REST snapshot reload."""
    streamer = WebSocketStreamer(mock_adapter, symbols=["BTC/USDC:USDC"])
    received_books: list[OrderBookSnapshot] = []

    async def on_book(book: OrderBookSnapshot):
        received_books.append(book)

    streamer.register_order_book_callback(on_book)

    # First update: nonce 100
    await streamer._process_order_book_update("BTC/USDC:USDC", {
        "nonce": 100,
        "bids": [[65000.0, 1.0]],
        "asks": [[65010.0, 1.0]],
    })

    # Prepare mock REST response for gap reload
    mock_exchange.fetch_order_book.return_value = {
        "nonce": 105,
        "bids": [[65005.0, 2.0]],
        "asks": [[65015.0, 2.0]],
    }

    # Second update arrives with nonce 105 (gap of 4 messages!)
    gap_book_update = {
        "nonce": 105,
        "bids": [[65004.0, 1.5]],
        "asks": [[65014.0, 1.5]],
    }
    await streamer._process_order_book_update("BTC/USDC:USDC", gap_book_update)
    await asyncio.sleep(0.05)

    assert streamer._sequence_gaps_detected == 1
    assert streamer._rest_reloads_triggered == 1
    mock_exchange.fetch_order_book.assert_awaited_once_with("BTC/USDC:USDC", limit=50)
    assert streamer._last_seq["BTC/USDC:USDC"] == 105
    # Two snapshots dispatched: initial nonce 100 and REST snapshot nonce 105
    assert len(received_books) == 2
    assert received_books[1].bids[0].price == 65005.0


# ─── 5. Public Trade Stream Dispatch ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_trade_stream_dispatch(mock_adapter, mock_exchange):
    """Public trade prints are parsed and dispatched to trade callbacks."""
    streamer = WebSocketStreamer(mock_adapter, symbols=["BTC/USDC:USDC"])
    received_trades: list[PublicTrade] = []

    async def on_trade(trade: PublicTrade):
        received_trades.append(trade)

    streamer.register_trade_callback(on_trade)

    mock_exchange.watch_trades.side_effect = [
        [
            {
                "symbol": "BTC/USDC:USDC",
                "price": 65000.0,
                "amount": 0.5,
                "side": "buy",
                "timestamp": 1700000000000,
                "id": "T-1001",
            },
            {
                "symbol": "BTC/USDC:USDC",
                "price": 64999.0,
                "amount": 1.2,
                "side": "sell",
                "timestamp": 1700000000500,
                "id": "T-1002",
            },
        ],
        asyncio.CancelledError(),
    ]

    streamer._running = True
    await streamer._stream_trades_loop()
    await asyncio.sleep(0.05)

    assert len(received_trades) == 2
    assert received_trades[0].price == 65000.0
    assert received_trades[0].quantity == 0.5
    assert received_trades[0].side == "buy"
    assert received_trades[1].price == 64999.0
    assert received_trades[1].quantity == 1.2
    assert received_trades[1].side == "sell"
    assert streamer._trade_count == 2


# ─── 6. Heartbeat Supervisor & Silence Timeout ────────────────────────────────

@pytest.mark.asyncio
async def test_heartbeat_supervisor_detects_silence(mock_adapter):
    """Silence exceeding silence_timeout triggers subtask cancellation and reconnect."""
    streamer = WebSocketStreamer(
        mock_adapter,
        heartbeat_interval=0.05,
        silence_timeout=0.10,
    )
    streamer._running = True
    # Simulate last message received 1 second ago (well past 0.10s timeout)
    streamer._last_message_time = time.time() - 1.0

    dummy_task = asyncio.create_task(asyncio.sleep(10))
    streamer._tasks = [dummy_task]

    # Run supervisor loop for a short time
    supervisor_task = asyncio.create_task(streamer._heartbeat_supervisor_loop())
    await asyncio.sleep(0.08)

    assert dummy_task.cancelled() or dummy_task.done()
    await supervisor_task


# ─── 7. Kafka Publisher (orjson & Symbol Partitioning) ────────────────────────

@pytest.mark.asyncio
async def test_kafka_publisher_nanosecond_chain_and_key():
    """Verify orjson publisher stamps t2_kafka_pub_ns and partitions strictly by symbol."""
    publisher = MarketDataPublisher(topic="market_data")
    mock_producer = MagicMock()
    mock_producer.send = AsyncMock()
    publisher._producer = mock_producer

    tick_payload = {
        "symbol": "BTC/USDC:USDC",
        "price": 65000.0,
        "mark_price": 65002.0,
        "oracle_price": 65001.0,
        "funding_rate_1h": 0.0001,
        "_t0_exchange_ns": 100,
        "_t1_ingest_ns": 200,
    }

    await publisher.publish_tick(tick_payload)

    assert "_t2_kafka_pub_ns" in tick_payload
    assert tick_payload["_t2_kafka_pub_ns"] > 200
    mock_producer.send.assert_awaited_once_with(
        "market_data",
        key="BTC/USDC:USDC",
        value=tick_payload,
    )


# ─── 8. Data Service Pipeline Integration ─────────────────────────────────────

@pytest.mark.asyncio
async def test_process_incoming_tick_pipeline():
    """Verify process_incoming_tick binds metadata, evaluates guard, and publishes to Kafka."""
    mock_pub = MagicMock()
    mock_pub.publish_tick = AsyncMock()
    mock_guard = MagicMock()
    mock_guard.evaluate_tick = AsyncMock()

    test_tick = Tick(
        timestamp=time.time(),
        symbol="BTC/USDC:USDC",
        open=64000.0,
        high=65500.0,
        low=63900.0,
        close=65000.0,
        volume=120.0,
        bid=64995.0,
        ask=65005.0,
        mark_price=65002.0,
        oracle_price=65001.0,
        funding_rate_1h=0.00012,
    )

    with patch("quantioa.services.data.main.market_publisher", mock_pub), \
         patch("quantioa.services.data.main.fast_path_guard", mock_guard):
        await process_incoming_tick(test_tick)

        mock_guard.evaluate_tick.assert_awaited_once_with(test_tick)
        mock_pub.publish_tick.assert_awaited_once()

        published_dict = mock_pub.publish_tick.call_args[0][0]
        assert published_dict["symbol"] == "BTC/USDC:USDC"
        assert published_dict["mark_price"] == 65002.0
        assert published_dict["oracle_price"] == 65001.0
        assert published_dict["funding_rate_1h"] == 0.00012
        assert "_t1_ingest_ns" in published_dict
