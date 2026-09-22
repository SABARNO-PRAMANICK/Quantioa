"""
Abstract base class for exchange adapters.

All exchange integrations (Hyperliquid, dYdX, Paper) implement this interface
so the trading engine can call adapter.place_order() without caring which
exchange is being used.

Crypto pivot: extended with perpetual-specific methods for leverage,
funding rates, mark price, and liquidation price.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from quantioa.models.types import (
    Order,
    OrderBookSnapshot,
    OrderResponse,
    Position,
    Quote,
)


class BrokerAdapter(ABC):
    """Abstract exchange adapter interface.

    Concrete implementations normalize exchange-specific API responses
    into common types (Quote, OrderResponse, Position).
    """

    @abstractmethod
    async def connect(self) -> None:
        """Initialize connection / validate credentials."""
        ...

    @abstractmethod
    async def disconnect(self) -> None:
        """Clean up connections."""
        ...

    @abstractmethod
    async def get_quote(self, symbol: str) -> Quote:
        """Get a live quote for a symbol."""
        ...

    @abstractmethod
    async def get_order_book_snapshot(self, symbol: str) -> OrderBookSnapshot:
        """Get the current order book depth for a symbol."""
        ...

    @abstractmethod
    async def place_order(self, order: Order) -> OrderResponse:
        """Place a buy/sell order. Returns normalized response."""
        ...

    @abstractmethod
    async def cancel_order(self, order_id: str) -> bool:
        """Cancel a pending order. Returns True if successful."""
        ...

    @abstractmethod
    async def get_positions(self) -> list[Position]:
        """Get all open positions."""
        ...

    @abstractmethod
    async def get_account_balance(self) -> float:
        """Get available account balance / margin."""
        ...

    @abstractmethod
    async def get_equity(self) -> float:
        """Get total account equity for portfolio-level risk checks."""
        ...

    @abstractmethod
    async def modify_order(
        self,
        order_id: str,
        quantity: int | None = None,
        price: float | None = None,
        trigger_price: float | None = None,
        order_type: str | None = None,
    ) -> OrderResponse:
        """Modify a pending order. Returns the updated order response."""
        ...

    @abstractmethod
    async def get_order_status(self, order_id: str) -> OrderResponse:
        """Get current status/details of a specific order."""
        ...

    @abstractmethod
    async def get_order_book(self) -> list[OrderResponse]:
        """Get all orders placed today."""
        ...

    @abstractmethod
    async def get_trades(self) -> list[dict]:
        """Get all trades executed today."""
        ...

    # ─── Perpetual-Specific Methods ───────────────────────────────────────

    @abstractmethod
    async def get_mark_price(self, symbol: str) -> float:
        """Get the exchange mark price for a perpetual contract.

        Mark price is used for liquidation calculations and differs
        from the last traded price (index + funding).
        """
        ...

    @abstractmethod
    async def get_funding_rate(self, symbol: str) -> float:
        """Get current funding rate for a perpetual contract.

        Returns the rate as a decimal (e.g., 0.0001 = 0.01%).
        Positive = longs pay shorts, Negative = shorts pay longs.
        """
        ...

    @abstractmethod
    async def set_leverage(self, symbol: str, leverage: int) -> bool:
        """Set leverage for a specific symbol.

        Args:
            symbol: Trading pair (e.g., "BTC/USDC:USDC").
            leverage: Target leverage (1-50x depending on asset).

        Returns:
            True if leverage was set successfully.
        """
        ...

    @abstractmethod
    async def get_liquidation_price(self, symbol: str) -> float | None:
        """Get liquidation price for current position on a symbol.

        Returns None if no position exists.
        """
        ...

    @abstractmethod
    async def set_margin_mode(self, symbol: str, mode: str) -> bool:
        """Set margin mode for a symbol.

        Args:
            symbol: Trading pair.
            mode: "ISOLATED" or "CROSS".

        Returns:
            True if margin mode was set successfully.
        """
        ...
