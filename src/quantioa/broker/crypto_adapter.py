"""
Hyperliquid Exchange Adapter — ccxt.pro WebSocket-first interface.

Uses ccxt.pro for both REST and WebSocket operations against Hyperliquid.
Supports per-user sub-account trading via the API Wallet / vaultAddress pattern.

Architecture:
    - WebSocket supervisor maintains persistent connections for ticks/positions
    - REST fallback for order management and account queries
    - All operations are async-native
    - Sub-account isolation via vaultAddress routing
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import ccxt.pro as ccxtpro

from quantioa.broker.base import BrokerAdapter
from quantioa.config import settings
from quantioa.models.enums import OrderStatus, OrderType, TradeSide
from quantioa.models.types import (
    Order,
    OrderBookLevel,
    OrderBookSnapshot,
    OrderResponse,
    Position,
    Quote,
)

logger = logging.getLogger(__name__)


class CryptoAdapter(BrokerAdapter):
    """Hyperliquid exchange adapter via ccxt.pro.

    Handles:
    - WebSocket market data subscriptions (tickers, order book)
    - REST order management (place, cancel, modify)
    - Per-user sub-account routing via vaultAddress
    - Perpetual-specific operations (leverage, funding, mark price)

    Usage::

        adapter = CryptoAdapter(
            user_id="0xabc...",
            sub_account_address="0xdef...",  # User's sub-account
        )
        await adapter.connect()
        quote = await adapter.get_quote("BTC/USDC:USDC")
    """

    def __init__(
        self,
        user_id: str,
        sub_account_address: str | None = None,
    ) -> None:
        self._user_id = user_id
        self._sub_account_address = sub_account_address
        self._exchange: ccxtpro.hyperliquid | None = None
        self._connected = False

    # ─── Connection ───────────────────────────────────────────────────────

    async def connect(self) -> None:
        """Initialize ccxt.pro Hyperliquid exchange instance."""
        exchange_config: dict[str, Any] = {
            "apiKey": settings.hyperliquid_api_wallet_key,
            "enableRateLimit": True,
            "options": {
                "defaultType": "swap",  # Perpetual futures
            },
        }

        # Use testnet if not mainnet
        if not settings.hyperliquid_mainnet:
            exchange_config["sandbox"] = True

        # Route trades to specific sub-account if provided
        if self._sub_account_address:
            exchange_config["options"]["vaultAddress"] = self._sub_account_address

        self._exchange = ccxtpro.hyperliquid(exchange_config)

        # Verify connectivity
        try:
            await self._exchange.load_markets()
            self._connected = True
            mode = "mainnet" if settings.hyperliquid_mainnet else "testnet"
            logger.info(
                "CryptoAdapter connected: user=%s mode=%s sub_account=%s markets=%d",
                self._user_id,
                mode,
                self._sub_account_address or "master",
                len(self._exchange.markets),
            )
        except Exception as e:
            logger.error("CryptoAdapter connection failed: %s", e)
            raise ConnectionError(f"Failed to connect to Hyperliquid: {e}") from e

    async def disconnect(self) -> None:
        """Close all WebSocket connections and clean up."""
        if self._exchange:
            try:
                await self._exchange.close()
            except Exception as e:
                logger.warning("Error closing exchange connection: %s", e)
            finally:
                self._exchange = None
                self._connected = False
                logger.info("CryptoAdapter disconnected: user=%s", self._user_id)

    def _assert_connected(self) -> None:
        if not self._connected or not self._exchange:
            raise RuntimeError("CryptoAdapter not connected. Call connect() first.")

    # ─── Market Data ──────────────────────────────────────────────────────

    async def get_quote(self, symbol: str) -> Quote:
        """Fetch live ticker via WebSocket (auto-subscribes)."""
        self._assert_connected()
        assert self._exchange is not None

        ticker = await self._exchange.watch_ticker(symbol)
        return Quote(
            symbol=symbol,
            price=ticker.get("last", 0.0),
            bid=ticker.get("bid", 0.0),
            ask=ticker.get("ask", 0.0),
            volume=ticker.get("baseVolume", 0.0),
            timestamp=time.time(),
        )

    async def get_order_book_snapshot(self, symbol: str) -> OrderBookSnapshot:
        """Fetch order book via WebSocket."""
        self._assert_connected()
        assert self._exchange is not None

        ob = await self._exchange.watch_order_book(symbol, limit=10)
        return OrderBookSnapshot(
            symbol=symbol,
            bids=[
                OrderBookLevel(price=b[0], quantity=int(b[1]))
                for b in (ob.get("bids", [])[:5])
            ],
            asks=[
                OrderBookLevel(price=a[0], quantity=int(a[1]))
                for a in (ob.get("asks", [])[:5])
            ],
            timestamp=time.time(),
        )

    # ─── Order Management ─────────────────────────────────────────────────

    async def place_order(self, order: Order) -> OrderResponse:
        """Place an order on Hyperliquid."""
        self._assert_connected()
        assert self._exchange is not None

        side = "buy" if order.side == TradeSide.LONG else "sell"
        order_type = "market" if order.order_type == OrderType.MARKET else "limit"

        start_ts = time.time()
        try:
            result = await self._exchange.create_order(
                symbol=order.symbol,
                type=order_type,
                side=side,
                amount=order.quantity,
                price=order.price,
                params={
                    "timeInForce": "Ioc" if order_type == "market" else "Gtc",
                },
            )

            latency_ms = int((time.time() - start_ts) * 1000)

            return OrderResponse(
                order_id=result.get("id", ""),
                status=self._map_order_status(result.get("status", "open")),
                symbol=order.symbol,
                side=order.side,
                quantity=order.quantity,
                filled_price=result.get("average", result.get("price")),
                filled_quantity=int(result.get("filled", 0)),
                exchange_order_id=result.get("id", ""),
                average_price=result.get("average", 0.0),
                latency_ms=latency_ms,
                timestamp=time.time(),
            )
        except Exception as e:
            logger.error("Order placement failed: %s", e)
            return OrderResponse(
                order_id="",
                status=OrderStatus.REJECTED,
                symbol=order.symbol,
                side=order.side,
                quantity=order.quantity,
                message=str(e),
                timestamp=time.time(),
            )

    async def cancel_order(self, order_id: str) -> bool:
        """Cancel an open order."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            await self._exchange.cancel_order(order_id)
            return True
        except Exception as e:
            logger.error("Cancel order failed for %s: %s", order_id, e)
            return False

    async def modify_order(
        self,
        order_id: str,
        quantity: int | None = None,
        price: float | None = None,
        trigger_price: float | None = None,
        order_type: str | None = None,
    ) -> OrderResponse:
        """Modify an existing order (cancel + replace on Hyperliquid)."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            # Hyperliquid doesn't support native modify — cancel + replace
            existing = await self._exchange.fetch_order(order_id)
            await self._exchange.cancel_order(order_id)

            new_order = Order(
                symbol=existing["symbol"],
                side=TradeSide.LONG if existing["side"] == "buy" else TradeSide.SHORT,
                quantity=quantity or int(existing.get("amount", 0)),
                order_type=OrderType(order_type.upper()) if order_type else OrderType.LIMIT,
                price=price or existing.get("price"),
            )
            return await self.place_order(new_order)
        except Exception as e:
            logger.error("Modify order failed for %s: %s", order_id, e)
            return OrderResponse(
                order_id=order_id,
                status=OrderStatus.REJECTED,
                symbol="",
                side=TradeSide.LONG,
                quantity=0,
                message=f"Modify failed: {e}",
                timestamp=time.time(),
            )

    async def get_order_status(self, order_id: str) -> OrderResponse:
        """Fetch status of a specific order."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            order = await self._exchange.fetch_order(order_id)
            side = TradeSide.LONG if order.get("side") == "buy" else TradeSide.SHORT
            return OrderResponse(
                order_id=order_id,
                status=self._map_order_status(order.get("status", "")),
                symbol=order.get("symbol", ""),
                side=side,
                quantity=int(order.get("amount", 0)),
                filled_price=order.get("average"),
                filled_quantity=int(order.get("filled", 0)),
                timestamp=order.get("timestamp", 0) / 1000,
            )
        except Exception as e:
            return OrderResponse(
                order_id=order_id,
                status=OrderStatus.REJECTED,
                symbol="",
                side=TradeSide.LONG,
                quantity=0,
                message=str(e),
                timestamp=time.time(),
            )

    async def get_order_book(self) -> list[OrderResponse]:
        """Get all open orders."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            orders = await self._exchange.fetch_open_orders()
            return [
                OrderResponse(
                    order_id=o.get("id", ""),
                    status=self._map_order_status(o.get("status", "")),
                    symbol=o.get("symbol", ""),
                    side=TradeSide.LONG if o.get("side") == "buy" else TradeSide.SHORT,
                    quantity=int(o.get("amount", 0)),
                    filled_price=o.get("average"),
                    filled_quantity=int(o.get("filled", 0)),
                    timestamp=o.get("timestamp", 0) / 1000 if o.get("timestamp") else 0,
                )
                for o in orders
            ]
        except Exception as e:
            logger.error("Failed to fetch order book: %s", e)
            return []

    async def get_trades(self) -> list[dict]:
        """Get recent fills/trades."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            trades = await self._exchange.fetch_my_trades(limit=100)
            return [
                {
                    "order_id": t.get("order", ""),
                    "symbol": t.get("symbol", ""),
                    "side": t.get("side", ""),
                    "quantity": t.get("amount", 0),
                    "price": t.get("price", 0),
                    "fee": t.get("fee", {}).get("cost", 0),
                    "timestamp": t.get("timestamp", 0) / 1000 if t.get("timestamp") else 0,
                }
                for t in trades
            ]
        except Exception as e:
            logger.error("Failed to fetch trades: %s", e)
            return []

    # ─── Account & Positions ──────────────────────────────────────────────

    async def get_positions(self) -> list[Position]:
        """Get all open perpetual positions."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            positions = await self._exchange.fetch_positions()
            result = []
            for p in positions:
                contracts = abs(float(p.get("contracts", 0)))
                if contracts == 0:
                    continue  # Skip closed positions

                side_str = p.get("side", "long")
                side = TradeSide.LONG if side_str == "long" else TradeSide.SHORT

                result.append(Position(
                    id=f"{p.get('symbol', '')}:{side_str}",
                    symbol=p.get("symbol", ""),
                    side=side,
                    quantity=int(contracts),
                    entry_price=float(p.get("entryPrice", 0)),
                    current_price=float(p.get("markPrice", 0)),
                ))
            return result
        except Exception as e:
            logger.error("Failed to fetch positions: %s", e)
            return []

    async def get_account_balance(self) -> float:
        """Get available (free) USDC margin."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            balance = await self._exchange.fetch_balance()
            return float(balance.get("USDC", {}).get("free", 0))
        except Exception as e:
            logger.error("Failed to fetch balance: %s", e)
            return 0.0

    async def get_equity(self) -> float:
        """Get total account equity (balance + unrealized P&L)."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            balance = await self._exchange.fetch_balance()
            return float(balance.get("USDC", {}).get("total", 0))
        except Exception as e:
            logger.error("Failed to fetch equity: %s", e)
            return 0.0

    # ─── Perpetual-Specific ───────────────────────────────────────────────

    async def get_mark_price(self, symbol: str) -> float:
        """Get the Hyperliquid mark price for a perpetual."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            ticker = await self._exchange.fetch_ticker(symbol)
            return float(ticker.get("mark", ticker.get("last", 0)))
        except Exception as e:
            logger.error("Failed to fetch mark price for %s: %s", symbol, e)
            return 0.0

    async def get_funding_rate(self, symbol: str) -> float:
        """Get current funding rate for a perpetual.

        Returns rate as decimal (e.g., 0.0001 = 0.01%).
        """
        self._assert_connected()
        assert self._exchange is not None

        try:
            funding = await self._exchange.fetch_funding_rate(symbol)
            return float(funding.get("fundingRate", 0))
        except Exception as e:
            logger.error("Failed to fetch funding rate for %s: %s", symbol, e)
            return 0.0

    async def set_leverage(self, symbol: str, leverage: int) -> bool:
        """Set leverage for a symbol on Hyperliquid."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            await self._exchange.set_leverage(leverage, symbol)
            logger.info("Leverage set: %s → %dx", symbol, leverage)
            return True
        except Exception as e:
            logger.error("Failed to set leverage for %s: %s", symbol, e)
            return False

    async def get_liquidation_price(self, symbol: str) -> float | None:
        """Get liquidation price for current position."""
        self._assert_connected()
        assert self._exchange is not None

        try:
            positions = await self._exchange.fetch_positions([symbol])
            for p in positions:
                if abs(float(p.get("contracts", 0))) > 0:
                    return float(p.get("liquidationPrice", 0)) or None
            return None
        except Exception as e:
            logger.error("Failed to fetch liquidation price for %s: %s", symbol, e)
            return None

    async def set_margin_mode(self, symbol: str, mode: str) -> bool:
        """Set margin mode (ISOLATED or CROSS)."""
        self._assert_connected()
        assert self._exchange is not None

        ccxt_mode = "isolated" if mode.upper() == "ISOLATED" else "cross"
        try:
            await self._exchange.set_margin_mode(ccxt_mode, symbol)
            logger.info("Margin mode set: %s → %s", symbol, mode)
            return True
        except Exception as e:
            logger.error("Failed to set margin mode for %s: %s", symbol, e)
            return False

    # ─── WebSocket Streaming ──────────────────────────────────────────────

    async def watch_ticks(self, symbols: list[str]):
        """Generator that yields live tickers via WebSocket.

        Usage::

            async for ticker in adapter.watch_ticks(["BTC/USDC:USDC"]):
                process(ticker)
        """
        self._assert_connected()
        assert self._exchange is not None

        while self._connected:
            try:
                tickers = await self._exchange.watch_tickers(symbols)
                for symbol, ticker in tickers.items():
                    yield {
                        "symbol": symbol,
                        "price": ticker.get("last", 0),
                        "bid": ticker.get("bid", 0),
                        "ask": ticker.get("ask", 0),
                        "volume": ticker.get("baseVolume", 0),
                        "timestamp": time.time(),
                    }
            except Exception as e:
                logger.error("WebSocket tick error: %s, reconnecting...", e)
                await asyncio.sleep(1)

    # ─── Helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _map_order_status(ccxt_status: str) -> OrderStatus:
        """Map ccxt order status to our OrderStatus enum."""
        mapping = {
            "open": OrderStatus.PENDING,
            "closed": OrderStatus.FILLED,
            "canceled": OrderStatus.CANCELLED,
            "expired": OrderStatus.CANCELLED,
            "rejected": OrderStatus.REJECTED,
        }
        return mapping.get(ccxt_status, OrderStatus.PENDING)
