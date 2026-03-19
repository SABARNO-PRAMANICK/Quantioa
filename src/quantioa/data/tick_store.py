import asyncio
import asyncpg
from typing import AsyncGenerator
from datetime import datetime

from quantioa.engine.event_types import MarketEvent
from quantioa.engine.data_source import DataSource


class HistoricalDataSource(DataSource):
    """
    Reads historical ticks from TimescaleDB sequentially using an async server-side cursor.
    This prevents loading entire years of tick data into memory at once.
    """

    def __init__(self, db_pool: asyncpg.Pool, symbol: str, start_time: datetime, end_time: datetime):
        self.db_pool = db_pool
        self.symbol = symbol
        self.start_time = start_time
        self.end_time = end_time

    async def get_events(self) -> AsyncGenerator[MarketEvent, None]:
        async with self.db_pool.acquire() as conn:
            # Use a transaction for server-side cursor
            async with conn.transaction():
                query = """
                    SELECT 
                        time, symbol, open, high, low, close, volume,
                        bid, ask, bid_qty, ask_qty
                    FROM market_ticks
                    WHERE symbol = $1
                      AND time >= $2
                      AND time <= $3
                    ORDER BY time ASC
                """
                
                # We use iterate() for a server-side cursor
                # default fetch size is 50 records per network trip
                async for record in conn.cursor(query, self.symbol, self.start_time, self.end_time):
                    yield MarketEvent(
                        timestamp=record['time'].timestamp(),
                        symbol=record['symbol'],
                        price=record['close'], # Use close price as the print price
                        volume=record['volume'],
                        bid=record['bid'],
                        ask=record['ask'],
                        bid_qty=record['bid_qty'],
                        ask_qty=record['ask_qty'],
                        is_historical=True
                    )

    def is_live(self) -> bool:
        return False


class TickStoreWriter:
    """
    Fast async bulk-writer for inserting ticks into TimescaleDB using copy_records_to_table.
    """
    def __init__(self, db_pool: asyncpg.Pool):
        self.db_pool = db_pool

    async def bulk_insert_ticks(self, ticks: list[dict]):
        """
        ticks should be a list of dicts matching the market_ticks table schema.
        Expected keys: time (datetime), symbol (str), open, high, low, close, volume, bid, ask, bid_qty, ask_qty
        """
        if not ticks:
            return

        records = [
            (
                t['time'], t['symbol'], t.get('open'), t.get('high'), t.get('low'),
                t['close'], t.get('volume', 0), t.get('bid'), t.get('ask'),
                t.get('bid_qty'), t.get('ask_qty')
            )
            for t in ticks
        ]

        async with self.db_pool.acquire() as conn:
            await conn.copy_records_to_table(
                'market_ticks',
                records=records,
                columns=[
                    'time', 'symbol', 'open', 'high', 'low', 'close', 'volume',
                    'bid', 'ask', 'bid_qty', 'ask_qty'
                ]
            )
