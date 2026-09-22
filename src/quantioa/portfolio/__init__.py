"""
Portfolio Multi-Asset Allocation Engine
Handles symbol selection, position sizing, correlation guards, and rebalancing.
"""

from .universe import CryptoPerpUniverse, Nifty50Universe  # Nifty50Universe is backward-compatible alias
from .correlation import CorrelationGuard
from .allocator import AssetAllocator
from .rebalancer import PortfolioRebalancer
from .manager import PortfolioManager

__all__ = [
    "CryptoPerpUniverse",
    "Nifty50Universe",  # backward-compatible alias
    "CorrelationGuard",
    "AssetAllocator",
    "PortfolioRebalancer",
    "PortfolioManager"
]
