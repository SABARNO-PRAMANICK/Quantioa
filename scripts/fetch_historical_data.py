"""
Historical Data Acquisition Crawler.

Downloads 1-minute OHLCV, Funding Rates, and Open Interest data
for the defined Backtest Regimes via ccxt.pro.
"""

import asyncio
import logging
import argparse
import json
import os
from datetime import datetime, timezone
import ccxt.async_support as ccxt

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

SCENARIOS = {
    "ftx_collapse": {
        "start": "2022-11-01T00:00:00Z",
        "end": "2022-11-12T00:00:00Z"
    },
    "etf_rally": {
        "start": "2023-10-01T00:00:00Z",
        "end": "2024-01-12T00:00:00Z"
    },
    "summer_chop": {
        "start": "2023-06-13T00:00:00Z",
        "end": "2023-08-15T00:00:00Z"
    },
    "yen_crash": {
        "start": "2024-07-24T00:00:00Z",
        "end": "2024-08-06T00:00:00Z"
    },
    "meme_mania": {
        "start": "2024-03-01T00:00:00Z",
        "end": "2024-04-01T00:00:00Z"
    }
}

async def fetch_data(scenario_name: str, symbol: str = "BTC/USDT"):
    if scenario_name not in SCENARIOS:
        logger.error("Unknown scenario: %s", scenario_name)
        return
        
    bounds = SCENARIOS[scenario_name]
    start_dt = datetime.strptime(bounds["start"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    end_dt = datetime.strptime(bounds["end"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    
    since = int(start_dt.timestamp() * 1000)
    end_ts = int(end_dt.timestamp() * 1000)
    
    exchange = ccxt.binance({
        'enableRateLimit': True,
        'options': {'defaultType': 'swap'}
    })
    
    logger.info("Fetching %s data for %s from %s to %s", symbol, scenario_name, start_dt, end_dt)
    
    all_ohlcv = []
    
    while since < end_ts:
        try:
            # Binance limit is 1000/1500
            ohlcv = await exchange.fetch_ohlcv(symbol, timeframe='1m', since=since, limit=1000)
            if not ohlcv:
                break
            
            all_ohlcv.extend(ohlcv)
            since = ohlcv[-1][0] + 60000  # increment by 1 minute
            
            if len(all_ohlcv) % 10000 == 0:
                logger.info("Fetched %d candles...", len(all_ohlcv))
                
        except Exception as e:
            logger.error("Error fetching data: %s", e)
            await asyncio.sleep(5)
            
    await exchange.close()
    
    # Save to file
    os.makedirs("data/historical", exist_ok=True)
    safe_symbol = symbol.replace("/", "_")
    filename = f"data/historical/{scenario_name}_{safe_symbol}.json"
    
    with open(filename, 'w') as f:
        json.dump(all_ohlcv, f)
        
    logger.info("Completed fetching and saved %d candles for %s to %s", len(all_ohlcv), scenario_name, filename)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", type=str, default="ftx_collapse", choices=SCENARIOS.keys())
    parser.add_argument("--symbol", type=str, default="BTC/USDT")
    args = parser.parse_args()
    
    asyncio.run(fetch_data(args.scenario, args.symbol))
