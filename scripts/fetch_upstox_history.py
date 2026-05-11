#!/usr/bin/env python3
"""
Upstox V3 Historical Data Fetcher — Multi-Unit Support

Fetches custom interval historical OHLCV data from the Upstox V3 API.
Supports minutes (1-300), hours (1-5), days, weeks, and months.

For minute intervals (1-15): chunks into 30-day requests.
For minute intervals (16+): chunks into 90-day requests.
For hours: chunks into 90-day requests.
For days: chunks into 1-year requests (10-year max).
For weeks/months: single request (no limit).

Usage:
    export UPSTOX_ACCESS_TOKEN="your_jwt_here"

    # 3-minute NIFTY Index for Q4 2023 bull
    python scripts/fetch_upstox_history.py \\
        --instrument "NSE_INDEX|Nifty 50" --unit minutes --interval 3 \\
        --start 2023-10-01 --end 2023-12-31

    # Daily NIFTY Index for COVID crash
    python scripts/fetch_upstox_history.py \\
        --instrument "NSE_INDEX|Nifty 50" --unit days --interval 1 \\
        --start 2020-02-01 --end 2020-04-30

    # 1-minute NIFTY Futures for Iran war
    python scripts/fetch_upstox_history.py \\
        --instrument "NSE_FO|NIFTY_FUT" --interval 1 \\
        --start 2026-03-01 --end 2026-04-10
"""

import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("upstox_fetcher")

# V3 API endpoint template
UPSTOX_V3_URL = "https://api.upstox.com/v3/historical-candle/{instrument}/{unit}/{interval}/{to_date}/{from_date}"
UPSTOX_V3_URL_NO_FROM = "https://api.upstox.com/v3/historical-candle/{instrument}/{unit}/{interval}/{to_date}"


async def fetch_chunk(
    client: httpx.AsyncClient,
    instrument: str,
    unit: str,
    interval: int,
    from_date: str,
    to_date: str,
    token: str,
) -> list:
    """Fetch a single chunk of data."""
    url = UPSTOX_V3_URL.format(
        instrument=instrument,
        unit=unit,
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


def _get_chunk_size(unit: str, interval: int) -> int:
    """Determine the max days per API chunk based on unit and interval.

    From Upstox V3 docs:
      - minutes 1-15: 1 month (30 days)
      - minutes 16+: 1 quarter (90 days)
      - hours: 1 quarter (90 days)
      - days: 1 decade (3650 days)
      - weeks/months: no limit (3650 days)
    """
    if unit == "minutes":
        return 30 if interval <= 15 else 90
    elif unit == "hours":
        return 90
    elif unit in ("days", "weeks", "months"):
        return 365  # 1 year per chunk (conservative within 10-year limit)
    return 30


# ── Pre-built scenario definitions ──────────────────────────────────────────

SCENARIOS = {
    "iran_war": {
        "instrument": "NSE_INDEX|Nifty 50",
        "unit": "minutes",
        "interval": 3,
        "start": "2026-03-01",
        "end": "2026-04-15",
        "description": "Iran War Crisis — NIFTY50 Index 3m",
    },
    "bull_scenario_1": {
        "instrument": "NSE_INDEX|Nifty 50",
        "unit": "minutes",
        "interval": 3,
        "start": "2025-08-01",
        "end": "2025-09-15",
        "description": "Extreme Bull 1 (Aug-Sep 2025) — NIFTY50 Index 3m",
    },
    "bull_scenario_2": {
        "instrument": "NSE_INDEX|Nifty 50",
        "unit": "minutes",
        "interval": 3,
        "start": "2023-11-01",
        "end": "2024-01-15",
        "description": "Extreme Bull 2 (Nov 2023-Jan 2024) — NIFTY50 Index 3m",
    },
    "q4_2023_bull": {
        "instrument": "NSE_INDEX|Nifty 50",
        "unit": "minutes",
        "interval": 3,
        "start": "2023-10-01",
        "end": "2023-12-31",
        "description": "Q4 2023 AI/Tech Rally — NIFTY50 Index 3m",
    },
    "election_2024": {
        "instrument": "NSE_INDEX|Nifty 50",
        "unit": "minutes",
        "interval": 3,
        "start": "2024-11-01",
        "end": "2024-12-31",
        "description": "2024 Election Rally — NIFTY50 Index 3m",
    },
    "bear_2022": {
        "instrument": "NSE_INDEX|Nifty 50",
        "unit": "minutes",
        "interval": 3,
        "start": "2022-06-01",
        "end": "2022-06-15",
        "description": "2022 Rate Hike Bear Market — NIFTY50 Index 3m",
    },
    "covid_crash": {
        "instrument": "NSE_INDEX|Nifty 50",
        "unit": "days",
        "interval": 1,
        "start": "2020-02-01",
        "end": "2020-04-30",
        "description": "COVID Crash — NIFTY50 Index Daily (supplementary)",
    },
    "bull_2021": {
        "instrument": "NSE_INDEX|Nifty 50",
        "unit": "days",
        "interval": 1,
        "start": "2021-01-01",
        "end": "2021-11-30",
        "description": "2021 Post-COVID Bull — NIFTY50 Index Daily (supplementary)",
    },
}


async def main():
    parser = argparse.ArgumentParser(
        description="Fetch Upstox V3 historical data.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Pre-built scenarios (use --scenario):
  iran_war      Mar-Apr 2026, NIFTY 3m (crisis)
  q4_2023_bull  Oct-Dec 2023, NIFTY 3m (bull)
  election_2024 Nov-Dec 2024, NIFTY 3m (bull)
  bear_2022     Jun 2022, NIFTY 3m (bear)
  covid_crash   Feb-Apr 2020, NIFTY daily (supplementary)
  bull_2021     Jan-Nov 2021, NIFTY daily (supplementary)

Example:
  python scripts/fetch_upstox_history.py --scenario q4_2023_bull
  python scripts/fetch_upstox_history.py --scenario all
        """,
    )

    # Scenario mode
    parser.add_argument("--scenario", type=str, help="Pre-built scenario name or 'all'")

    # Manual mode
    parser.add_argument("--instrument", type=str, help="Instrument key e.g., NSE_INDEX|Nifty 50")
    parser.add_argument("--start", type=str, help="Start date YYYY-MM-DD")
    parser.add_argument("--end", type=str, help="End date YYYY-MM-DD")
    parser.add_argument("--unit", type=str, default="minutes",
                        choices=["minutes", "hours", "days", "weeks", "months"],
                        help="Time unit (default: minutes)")
    parser.add_argument("--interval", type=int, default=3, help="Interval within unit (default: 3)")
    parser.add_argument("--outdir", type=str, default="data/upstox", help="Output directory")

    args = parser.parse_args()

    token = os.environ.get("UPSTOX_ACCESS_TOKEN")
    if not token:
        logger.error("UPSTOX_ACCESS_TOKEN environment variable not set.")
        sys.exit(1)

    # Determine which scenarios to fetch
    scenarios_to_run = []

    if args.scenario:
        if args.scenario == "all":
            scenarios_to_run = list(SCENARIOS.items())
        elif args.scenario in SCENARIOS:
            scenarios_to_run = [(args.scenario, SCENARIOS[args.scenario])]
        else:
            logger.error("Unknown scenario: %s. Available: %s", args.scenario, ", ".join(SCENARIOS.keys()))
            sys.exit(1)
    elif args.instrument and args.start and args.end:
        scenarios_to_run = [("custom", {
            "instrument": args.instrument,
            "unit": args.unit,
            "interval": args.interval,
            "start": args.start,
            "end": args.end,
            "description": f"Custom {args.instrument} {args.unit}/{args.interval}",
        })]
    else:
        parser.print_help()
        sys.exit(1)

    for scenario_name, scenario in scenarios_to_run:
        logger.info("=" * 60)
        logger.info("SCENARIO: %s — %s", scenario_name, scenario["description"])
        logger.info("=" * 60)

        instrument = scenario["instrument"]
        unit = scenario["unit"]
        interval = scenario["interval"]
        start_str = scenario["start"]
        end_str = scenario["end"]

        start_dt = datetime.strptime(start_str, "%Y-%m-%d")
        end_dt = datetime.strptime(end_str, "%Y-%m-%d")

        chunk_size = _get_chunk_size(unit, interval)
        chunks = await generate_chunks(start_dt, end_dt, chunk_size)

        logger.info("Calculated %d API calls required for requested date range.", len(chunks))

        all_candles = []

        async with httpx.AsyncClient() as client:
            # Fetch sequentially to respect Upstox rate limits
            for from_date, to_date in chunks:
                candles = await fetch_chunk(client, instrument, unit, interval, from_date, to_date, token)
                if candles:
                    all_candles.extend(candles)
                await asyncio.sleep(0.5)  # Soft rate limiting between chunks

        if not all_candles:
            logger.error("No data fetched for %s. Check instrument key and dates.", scenario_name)
            continue

        # Convert to DataFrame
        df = pd.DataFrame(all_candles, columns=[
            "timestamp", "open", "high", "low", "close", "volume", "open_interest"
        ])

        # Process timestamps ("2025-01-01T00:00:00+05:30" format)
        df['timestamp'] = pd.to_datetime(df['timestamp'])

        # Sort chronologically (Upstox returns descending usually)
        df = df.sort_values("timestamp", ascending=True).reset_index(drop=True)

        # Remove duplicates (overlapping chunk boundaries)
        df = df.drop_duplicates(subset=["timestamp"], keep="first")

        # Save output
        safe_instrument = instrument.replace("|", "_").replace(":", "_").replace(" ", "_")
        out_dir = Path(args.outdir)
        out_dir.mkdir(parents=True, exist_ok=True)

        # Build filename based on unit
        interval_label = f"{interval}{unit[0]}" if unit != "days" else "daily"
        out_filename = f"{safe_instrument}_{interval_label}_{start_str}_to_{end_str}.csv"
        out_path = out_dir / out_filename

        df.to_csv(out_path, index=False)

        logger.info("-" * 50)
        logger.info("FETCH COMPLETE: %s", scenario_name)
        logger.info("-" * 50)
        logger.info(f"Instrument:   {instrument}")
        logger.info(f"Unit:         {unit}/{interval}")
        logger.info(f"Date Range:   {df['timestamp'].iloc[0]} → {df['timestamp'].iloc[-1]}")
        logger.info(f"Total Bars:   {len(df)}")
        logger.info(f"Saved to:     {out_path}")
        logger.info("")


if __name__ == "__main__":
    asyncio.run(main())
