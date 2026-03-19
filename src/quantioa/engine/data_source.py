import asyncio
from abc import ABC, abstractmethod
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
    Subscribes to live WebSocket streams (e.g., Upstox) and yields events.
    In a real implementation, this would connect to the broker WS and yield ticks.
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
    """
    Generates synthetic market data utilizing Monte Carlo or predefined shock models.
    """
    def __init__(self, scenario_config: dict):
        self.config = scenario_config

    async def get_events(self) -> AsyncGenerator[MarketEvent, None]:
        # Implementation would generate mathematical ticks
        # Placeholder for adversarial generation
        yield MarketEvent(symbol="MOCK", price=100.0, is_historical=True)

    def is_live(self) -> bool:
        return False
