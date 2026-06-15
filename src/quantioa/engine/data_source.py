import asyncio
import math
import random
import time
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from typing import AsyncGenerator

from quantioa.engine.event_types import MarketEvent


class DataSource(ABC):
    """Abstract base class for all market data ingestion."""

    @abstractmethod
    async def get_events(self) -> AsyncGenerator[MarketEvent, None]:
        """Yield market events sequentially."""
        pass
    
    @abstractmethod
    def is_live(self) -> bool:
        """Returns True if the source is live/streaming, False if historical/batch."""
        pass


class LiveDataSource(DataSource):
    """
    Subscribes to live WebSocket streams (e.g., Hyperliquid via ccxt.pro) and yields events.
    In a real implementation, this connects to the exchange WS and yields ticks.
    """
    def __init__(self, symbols: list[str]):
        self.symbols = symbols
        self.queue: asyncio.Queue[MarketEvent] = asyncio.Queue()

    async def get_events(self) -> AsyncGenerator[MarketEvent, None]:
        # Implementation will pull from WebSocket buffer
        while True:
            event = await self.queue.get()
            yield event

    def is_live(self) -> bool:
        return True

    async def push_event(self, event: MarketEvent):
        """Called by the underlying WebSocket callback."""
        await self.queue.put(event)


class SyntheticDataSource(DataSource):
    """Generates synthetic OHLCV market data via Geometric Brownian Motion.

    Produces realistic intraday candles for backtesting without real data.

    Config keys:
        symbol: str         — ticker name (default: "SYNTHETIC")
        num_ticks: int      — number of candles to generate (default: 1000)
        initial_price: float — starting close price (default: 100.0)
        volatility: float   — annualized vol as fraction (default: 0.02)
        drift: float        — per-step drift (default: 0.0001)
        start_time: str     — ISO datetime start (default: "2024-01-02 00:00:00")
        interval_seconds: int — seconds between candles (default: 60)
    """

    def __init__(self, scenario_config: dict):
        self.symbol = scenario_config.get("symbol", "SYNTHETIC")
        self.num_ticks = scenario_config.get("num_ticks", 1000)
        self.initial_price = scenario_config.get("initial_price", 100.0)
        self.volatility = scenario_config.get("volatility", 0.03)  # 3% daily vol for crypto
        self.drift = scenario_config.get("drift", 0.0001)
        self.start_time = datetime.fromisoformat(
            scenario_config.get("start_time", "2024-01-02 00:00:00")
        )
        self.interval_seconds = scenario_config.get("interval_seconds", 60)

    async def get_events(self) -> AsyncGenerator[MarketEvent, None]:
        """Generate N synthetic OHLCV candles using GBM."""
        prev_close = self.initial_price
        mu = self.drift
        sigma = self.volatility
        dt = 1.0  # normalized time step

        for i in range(self.num_ticks):
            # GBM step: S(t+1) = S(t) * exp((mu - sigma²/2)*dt + sigma*sqrt(dt)*Z)
            z = random.gauss(0, 1)
            close = prev_close * math.exp((mu - 0.5 * sigma ** 2) * dt + sigma * math.sqrt(dt) * z)
            close = round(close, 2)

            # Derive OHLC from close
            open_price = round(prev_close, 2)
            intra_vol = abs(random.gauss(0, sigma * 0.5))
            high = round(max(open_price, close) * (1 + intra_vol), 2)
            low = round(min(open_price, close) * (1 - intra_vol), 2)

            # Log-normal volume
            volume = round(abs(random.lognormvariate(10, 1)))

            ts = self.start_time + timedelta(seconds=i * self.interval_seconds)

            yield MarketEvent(
                symbol=self.symbol,
                timestamp=ts.timestamp(),
                open=open_price,
                high=high,
                low=low,
                close=close,
                volume=float(volume),
                is_historical=True,
            )

            prev_close = close

    def is_live(self) -> bool:
        return False


def get_historical_source_class():
    """Lazy import to avoid circular dependency."""
    from quantioa.engine.historical_source import HistoricalDataSource
    return HistoricalDataSource

