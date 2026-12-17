"""
Universe definitions for crypto perpetual trading.
Provides statically grouped assets and dynamic filtering capabilities.
"""

from typing import Dict, List, Set


class Universe:
    """Base class for crypto asset universes."""

    def __init__(self, constituents: Dict[str, str]):
        """
        Args:
            constituents: Mapping of symbol -> sector/category
        """
        self._constituents = constituents
        self._sectors = set(constituents.values())

    @property
    def symbols(self) -> List[str]:
        return list(self._constituents.keys())

    def get_sector(self, symbol: str) -> str:
        """Returns the sector/category for a given symbol, or 'Unknown' if not found."""
        # Try exact match first
        if symbol in self._constituents:
            return self._constituents[symbol]
        # Try base asset extraction (BTC/USDC:USDC -> BTC)
        base = symbol.split("/")[0] if "/" in symbol else symbol
        for sym, sector in self._constituents.items():
            if sym.startswith(base):
                return sector
        return "Unknown"

    def get_symbols_by_sector(self, sector: str) -> List[str]:
        """Returns all symbols belonging to a specific sector/category."""
        return [sym for sym, sec in self._constituents.items() if sec == sector]


# Hyperliquid perpetual universe with sector classification.
# Symbols use ccxt format: BASE/QUOTE:SETTLEMENT
CRYPTO_PERP_ASSETS = {
    # Layer 1 — Core
    "BTC/USDC:USDC": "Layer 1",
    "ETH/USDC:USDC": "Layer 1",

    # Layer 1 — Alt L1
    "SOL/USDC:USDC": "Layer 1 Alt",
    "AVAX/USDC:USDC": "Layer 1 Alt",
    "SUI/USDC:USDC": "Layer 1 Alt",
    "APT/USDC:USDC": "Layer 1 Alt",
    "NEAR/USDC:USDC": "Layer 1 Alt",
    "SEI/USDC:USDC": "Layer 1 Alt",

    # DeFi
    "AAVE/USDC:USDC": "DeFi",
    "UNI/USDC:USDC": "DeFi",
    "MKR/USDC:USDC": "DeFi",
    "LINK/USDC:USDC": "Oracle",
    "SNX/USDC:USDC": "DeFi",

    # Layer 2
    "ARB/USDC:USDC": "Layer 2",
    "OP/USDC:USDC": "Layer 2",
    "MATIC/USDC:USDC": "Layer 2",

    # Meme / High Vol
    "DOGE/USDC:USDC": "Meme",
    "PEPE/USDC:USDC": "Meme",
    "WIF/USDC:USDC": "Meme",

    # Infrastructure
    "FIL/USDC:USDC": "Infrastructure",
    "RENDER/USDC:USDC": "AI/Compute",
    "FET/USDC:USDC": "AI/Compute",
    "TAO/USDC:USDC": "AI/Compute",

    # Tokenized Commodities (Gold)
    "PAXG/USDC:USDC": "Commodities",
}


class CryptoPerpUniverse(Universe):
    """Hyperliquid Perpetual Futures Trading Universe."""
    def __init__(self):
        super().__init__(CRYPTO_PERP_ASSETS)


# Backward compatibility — keep as default universe
class Nifty50Universe(Universe):
    """Legacy alias — maps to CryptoPerpUniverse for backward compatibility."""
    def __init__(self):
        super().__init__(CRYPTO_PERP_ASSETS)
