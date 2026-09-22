"""
Sub-Account Manager — per-user API Wallet authorization on Hyperliquid.

Handles the lifecycle of user sub-account connections:
1. User connects wallet → creates Hyperliquid sub-account
2. User authorizes our API Wallet to trade their sub-account
3. Our engine trades their sub-account via CryptoAdapter(sub_account_address=...)
4. User can revoke access anytime

Non-custodial: We never hold user funds. The API Wallet can trade
but CANNOT withdraw — enforced at the Hyperliquid protocol level.
"""

from __future__ import annotations

import logging
from typing import Any

from quantioa.broker.crypto_adapter import CryptoAdapter
from quantioa.config import settings

logger = logging.getLogger(__name__)


class SubAccountManager:
    """Manages per-user CryptoAdapter instances for sub-account trading.

    Each connected user gets their own CryptoAdapter routed to their
    Hyperliquid sub-account. This manager maintains the pool of active
    connections and handles lifecycle operations.

    Usage::

        manager = SubAccountManager()

        # When user connects and authorizes
        adapter = await manager.connect_user(
            user_id="0xabc...",
            sub_account_address="0xdef...",
        )

        # Trade on user's behalf
        await adapter.place_order(order)

        # When user disconnects
        await manager.disconnect_user("0xabc...")
    """

    def __init__(self) -> None:
        self._adapters: dict[str, CryptoAdapter] = {}

    @property
    def active_users(self) -> list[str]:
        """List of currently connected user IDs."""
        return list(self._adapters.keys())

    @property
    def user_count(self) -> int:
        """Number of active user connections."""
        return len(self._adapters)

    async def connect_user(
        self,
        user_id: str,
        sub_account_address: str,
    ) -> CryptoAdapter:
        """Create and connect a CryptoAdapter for a user's sub-account.

        Args:
            user_id: User's wallet address (0x...).
            sub_account_address: User's Hyperliquid sub-account address.

        Returns:
            Connected CryptoAdapter instance routed to user's sub-account.

        Raises:
            ConnectionError: If connection to Hyperliquid fails.
        """
        # Disconnect existing connection if any
        if user_id in self._adapters:
            logger.info("Reconnecting user %s (replacing existing connection)", user_id)
            await self.disconnect_user(user_id)

        adapter = CryptoAdapter(
            user_id=user_id,
            sub_account_address=sub_account_address,
        )

        await adapter.connect()
        self._adapters[user_id] = adapter

        logger.info(
            "User connected: %s → sub_account=%s (total active: %d)",
            user_id,
            sub_account_address,
            self.user_count,
        )
        return adapter

    async def disconnect_user(self, user_id: str) -> None:
        """Disconnect and remove a user's adapter.

        Args:
            user_id: User's wallet address.
        """
        adapter = self._adapters.pop(user_id, None)
        if adapter:
            await adapter.disconnect()
            logger.info(
                "User disconnected: %s (total active: %d)",
                user_id,
                self.user_count,
            )

    def get_adapter(self, user_id: str) -> CryptoAdapter | None:
        """Get the active adapter for a user.

        Returns None if user is not connected.
        """
        return self._adapters.get(user_id)

    async def disconnect_all(self) -> None:
        """Disconnect all active user connections (graceful shutdown)."""
        user_ids = list(self._adapters.keys())
        for user_id in user_ids:
            await self.disconnect_user(user_id)
        logger.info("All user connections closed")

    async def setup_user_account(
        self,
        user_id: str,
        sub_account_address: str,
        leverage: int | None = None,
        margin_mode: str | None = None,
        symbols: list[str] | None = None,
    ) -> CryptoAdapter:
        """Connect a user and configure their sub-account for trading.

        Convenience method that connects + sets leverage/margin mode for
        all target symbols in one call.

        Args:
            user_id: User's wallet address.
            sub_account_address: User's Hyperliquid sub-account.
            leverage: Default leverage to set (defaults to config value).
            margin_mode: "ISOLATED" or "CROSS" (defaults to config value).
            symbols: List of symbols to configure (e.g., ["BTC/USDC:USDC"]).

        Returns:
            Configured CryptoAdapter instance.
        """
        adapter = await self.connect_user(user_id, sub_account_address)

        lev = leverage or settings.hyperliquid_default_leverage
        mode = margin_mode or settings.hyperliquid_margin_type
        target_symbols = symbols or ["BTC/USDC:USDC", "ETH/USDC:USDC"]

        for symbol in target_symbols:
            try:
                await adapter.set_margin_mode(symbol, mode)
                await adapter.set_leverage(symbol, lev)
                logger.info(
                    "Configured %s for user %s: %s margin, %dx leverage",
                    symbol, user_id, mode, lev,
                )
            except Exception as e:
                logger.warning(
                    "Failed to configure %s for user %s: %s",
                    symbol, user_id, e,
                )

        return adapter

    def get_status(self) -> dict[str, Any]:
        """Get manager status for monitoring/dashboard."""
        return {
            "active_users": self.user_count,
            "user_ids": self.active_users,
            "exchange": "HYPERLIQUID",
            "network": "mainnet" if settings.hyperliquid_mainnet else "testnet",
        }
