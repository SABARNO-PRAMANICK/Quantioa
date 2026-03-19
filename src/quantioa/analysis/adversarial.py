import random
from typing import AsyncGenerator
import numpy as np

from quantioa.engine.event_types import MarketEvent
from quantioa.engine.data_source import DataSource


class AdversarialDataSourceConfig:
    def __init__(
        self,
        base_source: DataSource,
        noise_std_dev: float = 0.001, # 0.1% gaussian price noise
        volume_spike_prob: float = 0.05, # 5% chance of massive volume spike
        fake_breakout_prob: float = 0.01, # 1% chance of a false breakout (whipsaw)
        latency_ms: float = 0.0
    ):
        self.base_source = base_source
        self.noise_std_dev = noise_std_dev
        self.volume_spike_prob = volume_spike_prob
        self.fake_breakout_prob = fake_breakout_prob
        self.latency_ms = latency_ms


class AdversarialDataSource(DataSource):
    """
    Wraps an existing DataSource and injects deterministic chaos.
    Used for Stress Testing and identifying algorithmic fragility.
    """
    
    def __init__(self, config: AdversarialDataSourceConfig):
        self.config = config
        self._in_fake_breakout = False
        self._fake_breakout_ticks_remaining = 0
        self._breakout_direction = 1

    async def get_events(self) -> AsyncGenerator[MarketEvent, None]:
        async for base_event in self.config.base_source.get_events():
            # 1. Apply Gaussian Noise to Price
            noise = np.random.normal(0, self.config.noise_std_dev * base_event.price)
            corrupted_price = base_event.price + noise
            
            # 2. Volume Spikes (flash crash / manipulation simulation)
            corrupted_volume = base_event.volume
            if random.random() < self.config.volume_spike_prob:
                corrupted_volume = base_event.volume * random.uniform(5, 50) # 5x to 50x spike
                
            # 3. False Breakout Sequences (Whipsaws)
            if not self._in_fake_breakout and random.random() < self.config.fake_breakout_prob:
                self._in_fake_breakout = True
                self._fake_breakout_ticks_remaining = random.randint(3, 10)
                self._breakout_direction = random.choice([-1, 1])
                
            if self._in_fake_breakout:
                # Force price drastically in one direction
                corrupted_price += (self._breakout_direction * base_event.price * 0.005) # 0.5% move per tick
                self._fake_breakout_ticks_remaining -= 1
                
                # At the end, snap back sharply (the whipsaw) in the opposite direction
                if self._fake_breakout_ticks_remaining <= 0:
                    self._in_fake_breakout = False
                    # Next tick will jump back naturally to base_event.price, creating the whipsaw

            yield MarketEvent(
                timestamp=base_event.timestamp,
                symbol=base_event.symbol,
                price=corrupted_price,
                volume=corrupted_volume,
                bid=corrupted_price - 0.05 if corrupted_price else None,
                ask=corrupted_price + 0.05 if corrupted_price else None,
                bid_qty=base_event.bid_qty,
                ask_qty=base_event.ask_qty,
                is_historical=base_event.is_historical
            )

    def is_live(self) -> bool:
        return self.config.base_source.is_live()
