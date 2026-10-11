"""
Broker Factory — creates broker adapters based on configuration.

Crypto pivot: supports Hyperliquid (Phase 1) and dYdX (Phase 2).
Per-user sub-account model via API Wallet authorization.
"""

from __future__ import annotations

from quantioa.broker.base import BrokerAdapter
from quantioa.broker.crypto_adapter import CryptoAdapter
from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.models.enums import BrokerType


def get_broker_adapter(
    user_id: str,
    broker_type: BrokerType | str,
) -> BrokerAdapter:
    """Create a broker adapter instance for the given exchange.

    Args:
        user_id: The user ID (wallet address or internal ID).
        broker_type: Enum or string (HYPERLIQUID, DYDX, PAPER).

    Returns:
        Instance of BrokerAdapter.

    Raises:
        ValueError: If broker_type is unknown.
    """
    if isinstance(broker_type, str):
        try:
            broker_type = BrokerType(broker_type.upper())
        except ValueError:
            raise ValueError(f"Unknown broker type: {broker_type}")

    if broker_type == BrokerType.HYPERLIQUID:
        return CryptoAdapter(user_id=user_id)

    if broker_type == BrokerType.PAPER:
        return PaperTradingAdapter(user_id=user_id, realistic_matching=True)

    if broker_type == BrokerType.DYDX:
        raise NotImplementedError("dYdX adapter not yet implemented")

    raise ValueError(f"Unsupported broker type: {broker_type}")
