import asyncio
import argparse
import csv
from datetime import datetime
import asyncpg
import logging

from quantioa.data.tick_store import TickStoreWriter

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

async def init_timescaledb(db_url: str):
    """Initialize the TimescaleDB hypertable if it doesn't exist."""
    async with asyncpg.create_pool(db_url) as pool:
        async with pool.acquire() as conn:
            # Enable TimescaleDB extension
            await conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE;")
            
            # Create the main table
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS market_ticks (
                    time        TIMESTAMPTZ       NOT NULL,
                    symbol      TEXT              NOT NULL,
                    open        DOUBLE PRECISION,
                    high        DOUBLE PRECISION,
                    low         DOUBLE PRECISION,
                    close       DOUBLE PRECISION  NOT NULL,
                    volume      BIGINT            DEFAULT 0,
                    bid         DOUBLE PRECISION,
                    ask         DOUBLE PRECISION,
                    bid_qty     INTEGER,
                    ask_qty     INTEGER
                );
            """)
            
            # Check if it's already a hypertable
            is_hypertable = await conn.fetchval("""
                SELECT count(*) FROM _timescaledb_catalog.hypertable 
                WHERE table_name = 'market_ticks';
            """)
            
            if not is_hypertable:
                logger.info("Converting market_ticks to TimeScaleDB hypertable...")
                await conn.execute("SELECT create_hypertable('market_ticks', 'time', if_not_exists => TRUE);")
                await conn.execute("CREATE INDEX IF NOT EXISTS idx_ticks_symbol_time ON market_ticks (symbol, time DESC);")
                logger.info("Hypertable created successfully.")


async def process_csv(file_path: str, symbol: str, db_url: str, batch_size: int = 10000):
    """Read historical data from CSV and bulk insert into TimescaleDB."""
    logger.info(f"Connecting to {db_url}")
    await init_timescaledb(db_url)
    
    async with asyncpg.create_pool(db_url) as pool:
        writer = TickStoreWriter(pool)
        batch = []
        count = 0
        
        logger.info(f"Reading {file_path} for symbol {symbol}")
        with open(file_path, mode='r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                # Assume standard OHLCV headers: timestamp, open, high, low, close, volume
                try:
                    # Handle multiple timestamp formats gracefully
                    ts_str = row['timestamp']
                    if ts_str.isdigit():
                        dt = datetime.fromtimestamp(int(ts_str))
                    else:
                        dt = datetime.fromisoformat(ts_str.replace('Z', '+00:00'))
                        
                    tick = {
                        'time': dt,
                        'symbol': symbol,
                        'open': float(row['open']) if row.get('open') else None,
                        'high': float(row['high']) if row.get('high') else None,
                        'low': float(row['low']) if row.get('low') else None,
                        'close': float(row['close']),
                        'volume': int(float(row['volume'])) if row.get('volume') else 0,
                        'bid': float(row['bid']) if row.get('bid') else None,
                        'ask': float(row['ask']) if row.get('ask') else None,
                        'bid_qty': int(row['bid_qty']) if row.get('bid_qty') else None,
                        'ask_qty': int(row['ask_qty']) if row.get('ask_qty') else None,
                    }
                    batch.append(tick)
                    
                    if len(batch) >= batch_size:
                        await writer.bulk_insert_ticks(batch)
                        count += len(batch)
                        logger.info(f"Inserted {count} ticks...")
                        batch = []
                except Exception as e:
                    logger.warning(f"Skipping row due to error: {e} - Row: {row}")
            
            # Insert any remaining records
            if batch:
                await writer.bulk_insert_ticks(batch)
                count += len(batch)
                
        logger.info(f"Finished. Total inserted for {symbol}: {count} ticks.")


def main():
    parser = argparse.ArgumentParser(description="Ingest historical tick/candle data into TimescaleDB.")
    parser.add_argument("--file", required=True, help="Path to CSV file")
    parser.add_argument("--symbol", required=True, help="Trading symbol (e.g. BTC/USDC:USDC)")
    parser.add_argument("--db-url", required=True, help="Postgres connection string")
    parser.add_argument("--batch-size", type=int, default=10000, help="Batch size for inserts")
    
    args = parser.parse_args()
    asyncio.run(process_csv(args.file, args.symbol, args.db_url, args.batch_size))


if __name__ == "__main__":
    main()
