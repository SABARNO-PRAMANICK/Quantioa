#!/usr/bin/env python3
"""
Upstox V3 Historical Data Fetcher

Fetches custom interval historical OHLCV data from the Upstox V3 API.
Since Upstox limits 1-minute to 15-minute data to 1 month per API call,
this script chunks large date ranges into 30-day discrete requests,
merges the JSON responses natively, and saves a contiguous CSV/Parquet file.

Usage:
    export UPSTOX_ACCESS_TOKEN="your_jwt_here"
    python scripts/fetch_upstox_history.py --instrument "NSE_EQ|INE848E01016" --start 2024-01-01 --end 2024-12-31 --interval 1
"""

import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("upstox_fetcher")

# V3 API endpoint
UPSTOX_V3_URL = "https://api.upstox.com/v3/historical-candle/{instrument}/minutes/{interval}/{to_date}/{from_date}"


async def fetch_chunk(client: httpx.AsyncClient, instrument: str, interval: int, from_date: str, to_date: str, token: str) -> list:
    """Fetch a single chunk of data."""
    url = UPSTOX_V3_URL.format(
        instrument=instrument,
        interval=interval,
        to_date=to_date,
        from_date=from_date
    )
    
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}"
    }

    try:
        response = await client.get(url, headers=headers, timeout=30.0)
        
        if response.status_code == 429:
            logger.warning("Rate limit hit fetching %s to %s. Sleeping 5s...", from_date, to_date)
            await asyncio.sleep(5)
            # Simple retry once
            response = await client.get(url, headers=headers, timeout=30.0)
            
        response.raise_for_status()
        data = response.json()
        
        if data.get("status") == "success" and "data" in data and "candles" in data["data"]:
            candles = data["data"]["candles"]
            logger.info("Fetched %d candles for %s -> %s", len(candles), from_date, to_date)
            return candles
        else:
            logger.error("Unexpected response payload: %s", data)
            return []
            
    except httpx.HTTPError as e:
        logger.error("HTTP error fetching chunk %s to %s: %s", from_date, to_date, e)
        return []


async def generate_chunks(start_date: datetime, end_date: datetime, max_days: int = 30) -> list[tuple[str, str]]:
    """Break a date range into smaller chunks."""
    chunks = []
    current_start = start_date
    
    while current_start < end_date:
        current_end = min(current_start + timedelta(days=max_days - 1), end_date)
        chunks.append((
            current_start.strftime("%Y-%m-%d"),
            current_end.strftime("%Y-%m-%d")
        ))
        current_start = current_end + timedelta(days=1)
        
    return chunks


async def main():
    parser = argparse.ArgumentParser(description="Fetch Upstox V3 historical data.")
    parser.add_argument("--instrument", type=str, required=True, help="Instrument key e.g., NSE_EQ|INE848E01016")
    parser.add_argument("--start", type=str, required=True, help="Start date YYYY-MM-DD")
    parser.add_argument("--end", type=str, required=True, help="End date YYYY-MM-DD")
    parser.add_argument("--interval", type=int, default=1, choices=[1, 2, 3, 5, 10, 15, 30, 60], help="Minute interval (1-60)")
    parser.add_argument("--outdir", type=str, default="data/upstox", help="Output directory")
    
    args = parser.parse_args()
    
    token = os.environ.get("UPSTOX_ACCESS_TOKEN")
    if not token:
        logger.error("UPSTOX_ACCESS_TOKEN environment variable not set.")
        sys.exit(1)
        
    start_dt = datetime.strptime(args.start, "%Y-%m-%d")
    end_dt = datetime.strptime(args.end, "%Y-%m-%d")
    
    # Upstox restrict 1-15 min bars to 1 month per call
    # > 15 min bars allow 1 quarter per call
    chunk_size = 30 if args.interval <= 15 else 90
    chunks = await generate_chunks(start_dt, end_dt, chunk_size)
    
    logger.info("Calculated %d API calls required for requested date range.", len(chunks))
    
    all_candles = []
    
    async with httpx.AsyncClient() as client:
        # Fetch sequentially to respect Upstox rate limits
        for from_date, to_date in chunks:
            candles = await fetch_chunk(client, args.instrument, args.interval, from_date, to_date, token)
            if candles:
                all_candles.extend(candles)
            await asyncio.sleep(0.5)  # Soft rate limiting between chunks
            
    if not all_candles:
        logger.error("No data fetched. Check instrument key and dates.")
        sys.exit(1)
        
    # Convert to DataFrame
    df = pd.DataFrame(all_candles, columns=[
        "timestamp", "open", "high", "low", "close", "volume", "open_interest"
    ])
    
    # Process timestamps ("2025-01-01T00:00:00+05:30" format)
    df['timestamp'] = pd.to_datetime(df['timestamp'])
    
    # Sort chronologically (Upstox returns descending usually)
    df = df.sort_values("timestamp", ascending=True).reset_index(drop=True)
    
    # Save output
    safe_instrument = args.instrument.replace("|", "_").replace(":", "_")
    out_dir = Path(args.outdir)
    out_dir.mkdir(parents=True, exist_ok=True)
    
    out_filename = f"{safe_instrument}_{args.interval}m_{args.start}_to_{args.end}.csv"
    out_path = out_dir / out_filename
    
    df.to_csv(out_path, index=False)
    
    logger.info("=" * 50)
    logger.info("FETCH COMPLETE")
    logger.info("=" * 50)
    logger.info(f"Instrument:   {args.instrument}")
    logger.info(f"Interval:     {args.interval}m")
    logger.info(f"Date Range:   {df['timestamp'].iloc[0]} → {df['timestamp'].iloc[-1]}")
    logger.info(f"Total Bars:   {len(df)}")
    logger.info(f"Saved to:     {out_path}")
    

if __name__ == "__main__":
    asyncio.run(main())
