import asyncio
from quantioa.services.backtest.main import stream_backtest
import json
import logging

logging.getLogger().setLevel(logging.CRITICAL)

async def run():
    trades = []
    async for event in stream_backtest(
        capital=10_000_000.0,
        symbol='NIFTY50',
        timeframe='3m',
        start_date='2025-08-01',
        end_date='2025-09-15',
        throttle_ms=0
    ):
        if 'trade' in event:
            trades.append(event.strip())
        elif 'scorecard' in event.lower():
            pass
    
    for t in trades:
        print(t)

asyncio.run(run())
