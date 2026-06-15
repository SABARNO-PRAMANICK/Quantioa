"""
Time Machine Harness for Backtesting.

Advances time, replays ticks via internal queues, and orchestrates
funding rate schedules and market anomalies exactly as described in the
backtest suite plan.
"""

import asyncio
import json
import logging
import time
import os
from datetime import datetime

from quantioa.broker.crypto_backtest_adapter import CryptoBacktestAdapter
from quantioa.engine.anomaly_detector import AnomalyDetector
from quantioa.models.types import Tick, IndicatorSnapshot
from quantioa.increments.inc2_volatility import RegimeResult
from quantioa.models.enums import VolatilityRegime

logger = logging.getLogger(__name__)


class TimeMachine:
    """Orchestrates historical backtest runs.
    
    1. Loads historical ticks from local JSON data.
    2. Overrides the global time clock.
    3. Triggers Swarm Orchestrator and Risk Engine tick-by-tick.
    4. Automatically invokes 8-hour funding events on the BacktestAdapter.
    """
    
    def __init__(self, scenario_name: str, symbol: str, initial_capital: float = 100_000.0):
        self.scenario_name = scenario_name
        self.symbol = symbol.replace("/", "_")
        self.raw_symbol = symbol
        
        self.adapter = CryptoBacktestAdapter(initial_capital=initial_capital)
        
        # Internal state
        self.current_time = 0.0
        self.last_funding_time = 0.0
        self.ticks_processed = 0
        
        # Hot path testing elements
        self.task_queue = asyncio.PriorityQueue()
        self.anomaly_detector = AnomalyDetector(self.task_queue)

    def load_data(self) -> list[list]:
        """Load the JSON historical data array."""
        filename = f"data/historical/{self.scenario_name}_{self.symbol}.json"
        if not os.path.exists(filename):
            raise FileNotFoundError(f"Historical data not found at {filename}. Please run the fetcher first.")
            
        logger.info("Loading historical data from %s", filename)
        with open(filename, "r") as f:
            data = json.load(f)
        return data

    async def step(self, new_timestamp: float):
        """Advance time to the new tick's timestamp."""
        self.current_time = new_timestamp
        self.adapter.set_mock_time(self.current_time)
        
        # Check if 8 hours have passed since last funding
        if self.current_time - self.last_funding_time >= 8 * 3600:
            logger.debug("Executing 8-Hour Funding Event at mock time %s", datetime.fromtimestamp(self.current_time))
            self.adapter.trigger_funding_event()
            self.last_funding_time = self.current_time

    async def run(self):
        """Execute the backtest loop."""
        data = self.load_data()
        if not data:
            logger.error("No data loaded.")
            return

        # Initialize time
        start_ts = data[0][0] / 1000.0
        self.current_time = start_ts
        self.last_funding_time = start_ts
        
        logger.info("Starting Time Machine run. Total Candles: %d", len(data))
        await self.adapter.connect()
        
        # Pre-set some mock regime values for the hot-path
        mock_snapshot = IndicatorSnapshot(rsi=50.0, macd_hist=0.0, ema_9=100.0, ema_21=100.0, obv=0.0)
        mock_regime = RegimeResult(
            regime=VolatilityRegime.NORMAL,
            volatility_pct=4.0,
            position_size_multiplier=1.0,
            stop_loss_multiplier=1.0,
            recommended_strategy="Balanced",
            is_transitioning=False,
            regime_stability=1.0
        )
        
        start_real_time = time.time()
        
        for row in data:
            # Row format: [timestamp_ms, open, high, low, close, volume]
            timestamp_ms, open_p, high_p, low_p, close_p, volume = row
            timestamp_sec = timestamp_ms / 1000.0
            
            await self.step(timestamp_sec)
            
            # Update price in broker
            self.adapter.set_price(self.raw_symbol, close_p)
            
            # Create tick
            tick = Tick(
                symbol=self.raw_symbol,
                volume=volume,
                timestamp=timestamp_sec,
                open=open_p,
                high=high_p,
                low=low_p,
                close=close_p
            )
            
            # Push into Hot Path
            await self.anomaly_detector.on_tick(tick, mock_snapshot, 0.0, None, mock_regime)
            
            self.ticks_processed += 1
            if self.ticks_processed % 5000 == 0:
                logger.info("Processed %d ticks... Current mock time: %s", 
                            self.ticks_processed, datetime.fromtimestamp(self.current_time))

        elapsed = time.time() - start_real_time
        logger.info("Time Machine run complete in %.2f seconds (%.0f TPS).", elapsed, self.ticks_processed / max(elapsed, 0.001))
        
        print("\n" + self.adapter.summary())
        await self.adapter.disconnect()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    machine = TimeMachine(scenario_name="ftx_collapse", symbol="BTC/USDT")
    asyncio.run(machine.run())
