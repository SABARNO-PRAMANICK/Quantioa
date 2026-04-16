#!/usr/bin/env python3
"""
Upstox NIFTY50 Futures Historical Data Fetcher

Unlike the equity ETF fetcher, NIFTY50 futures contracts expire monthly.
This script:
  1. Downloads Upstox's public NSE instrument master (no auth needed)
  2. Finds the relevant NIFTY monthly futures contract for each month in range
  3. Fetches 1-minute OHLCV from the expired-instruments API for each contract
  4. Stitches all months into one contiguous CSV for backtesting

Usage:
    export UPSTOX_ACCESS_TOKEN="your_live_jwt_token"
    uv run python scripts/fetch_nifty_futures.py \\
        --start 2024-10-01 --end 2024-12-31 --interval 1

Token source:
    After OAuth flow in the app → docker exec quantioa-api-gateway env | grep ACCESS_TOKEN
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import io
import json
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
logger = logging.getLogger("nifty_futures_fetcher")

# ── Upstox API endpoints ────────────────────────────────────────────────────
# The per-segment files (NSE_FO.json.gz) have intermittent 403s.
# The complete.json.gz is always public and contains all segments.
INSTRUMENTS_CDN_URLS = [
    "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz",
    "https://assets.upstox.com/market-quote/instruments/exchange/NSE_FO.json.gz",
    "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz",
]
EXPIRED_CANDLE_URL = (
    "https://api.upstox.com/v2/historical-candle"
    "/{instrument_key}/{interval}"
)
EXPIRED_HISTORICAL_URL = (
    "https://api.upstox.com/v2/historical-candle"
    "/{instrument_key}/minutes/{interval}/{to_date}/{from_date}"
)
LIVE_CANDLE_URL = (
    "https://api.upstox.com/v3/historical-candle"
    "/{instrument_key}/minutes/{interval}/{to_date}/{from_date}"
)


# ── Step 1: Instrument Discovery ────────────────────────────────────────────

async def download_nse_fo_instruments(token: str) -> pd.DataFrame:
    """Download and parse the NSE F&O instrument master from Upstox CDN.

    Tries multiple public CDN URLs in order, then falls back to the
    authenticated API endpoint if all CDN URLs return 403/404.
    """
    async with httpx.AsyncClient(timeout=120.0) as client:

        # Try CDN URLs first (no auth needed)
        for url in INSTRUMENTS_CDN_URLS:
            try:
                logger.info("Trying instrument master URL: %s", url)
                resp = await client.get(url)
                if resp.status_code == 200:
                    logger.info("Downloaded instrument master (%d bytes)", len(resp.content))
                    break
                logger.warning("HTTP %d from %s — trying next URL...", resp.status_code, url)
            except Exception as e:
                logger.warning("Request failed for %s: %s", url, e)
        else:
            # All CDN URLs failed — try authenticated API endpoint
            logger.info("CDN unavailable. Trying authenticated Upstox API...")
            auth_url = "https://api.upstox.com/v2/market-credit/instruments/master"
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            resp = await client.get(auth_url, headers=headers, timeout=60.0)
            resp.raise_for_status()
            logger.info("Instrument master fetched via authenticated API (%d bytes)", len(resp.content))

    # Parse: gzip JSON (CDN) or plain JSON (authenticated API)
    content = resp.content
    try:
        with gzip.open(io.BytesIO(content)) as f:
            instruments = json.load(f)
    except Exception:
        # Not gzipped — try plain JSON
        instruments = resp.json()
        if isinstance(instruments, dict) and "data" in instruments:
            instruments = instruments["data"]

    df = pd.DataFrame(instruments)
    logger.info("Instrument master loaded: %d total rows", len(df))
    return df


def find_nifty_contracts(df: pd.DataFrame, target_months: list[str]) -> list[dict]:
    """
    Filter instrument master for NIFTY monthly futures contracts.

    Returns a list of dicts:
        key, symbol, expiry (pd.Timestamp), lot_size, month (str YYYY-MM)
    """
    df.columns = [c.lower() for c in df.columns]

    # Detect symbol column name (Upstox uses 'trading_symbol' in current master)
    sym_col = "trading_symbol" if "trading_symbol" in df.columns else "tradingsymbol"

    mask = (
        (df["name"] == "NIFTY") &
        (df["segment"].str.upper() == "NSE_FO") &
        (df["instrument_type"].str.upper() == "FUT")
    )
    nifty_fut = df[mask].copy()

    # Upstox stores expiry as epoch milliseconds (not nanoseconds)
    nifty_fut["expiry"] = pd.to_datetime(nifty_fut["expiry"], unit="ms", errors="coerce")
    nifty_fut = nifty_fut.dropna(subset=["expiry"]).sort_values("expiry")
    logger.info("Found %d NIFTY FUT contracts in instrument master", len(nifty_fut))
    for _, r in nifty_fut.iterrows():
        logger.info("  Contract: %s  expiry=%s  key=%s", r[sym_col], r["expiry"].date(), r["instrument_key"])

    selected = []
    for month_str in target_months:
        month_dt = pd.Timestamp(month_str + "-01")
        # Near-month contract: expiry falls within the same calendar month
        match = nifty_fut[
            (nifty_fut["expiry"].dt.year == month_dt.year) &
            (nifty_fut["expiry"].dt.month == month_dt.month)
        ]
        if match.empty:
            # Fall back: use the next available contract that hasn't yet expired
            # at the start of this month
            match = nifty_fut[nifty_fut["expiry"] >= month_dt].head(1)

        if match.empty:
            logger.warning("No NIFTY FUT contract found for %s", month_str)
            continue

        row = match.iloc[0]
        lot_size = int(row.get("lot_size", 75))
        selected.append({
            "key": row["instrument_key"],
            "symbol": row[sym_col],
            "expiry": row["expiry"],
            "lot_size": lot_size,
            "month": month_str,
        })
        logger.info(
            "  ✅ Mapped %s → %s  expiry=%s  lot=%d",
            month_str, row[sym_col], row["expiry"].strftime("%Y-%m-%d"), lot_size,
        )

    return selected



# ── Step 2: Data Fetching ────────────────────────────────────────────────────

async def fetch_chunk(
    client: httpx.AsyncClient,
    instrument_key: str,
    interval: int,
    from_date: str,
    to_date: str,
    token: str,
    is_expired: bool,
) -> list:
    """Fetch a single date-range chunk of OHLCV candles."""
    encoded_key = instrument_key.replace("|", "%7C")

    if is_expired:
        url = EXPIRED_HISTORICAL_URL.format(
            instrument_key=encoded_key,
            interval=interval,
            to_date=to_date,
            from_date=from_date,
        )
    else:
        url = LIVE_CANDLE_URL.format(
            instrument_key=encoded_key,
            interval=interval,
            to_date=to_date,
            from_date=from_date,
        )

    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }

    for attempt in range(3):
        try:
            resp = await client.get(url, headers=headers, timeout=45.0)

            if resp.status_code == 429:
                wait = 10 * (attempt + 1)
                logger.warning("Rate limit hit. Sleeping %ds...", wait)
                await asyncio.sleep(wait)
                continue

            if resp.status_code == 404:
                logger.warning("No data for %s [%s→%s] (404)", instrument_key, from_date, to_date)
                return []

            resp.raise_for_status()
            data = resp.json()

            # V2 expired endpoint returns data.candles; V3 live same structure
            candles = (
                data.get("data", {}).get("candles", [])
                or data.get("candles", [])
            )
            logger.info(
                "    Fetched %4d candles  %s → %s",
                len(candles), from_date, to_date,
            )
            return candles

        except httpx.HTTPStatusError as e:
            logger.error("HTTP %d on attempt %d: %s", e.response.status_code, attempt + 1, e)
        except Exception as e:
            logger.error("Error on attempt %d: %s", attempt + 1, e)

        await asyncio.sleep(2 ** attempt)

    return []


def generate_chunks(
    start: datetime,
    end: datetime,
    max_days: int = 29,
) -> list[tuple[str, str]]:
    """Split a date range into ≤max_days chunks (Upstox 1m limit = 1 month)."""
    chunks = []
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=max_days - 1), end)
        chunks.append((
            cursor.strftime("%Y-%m-%d"),
            chunk_end.strftime("%Y-%m-%d"),
        ))
        cursor = chunk_end + timedelta(days=1)
    return chunks


# ── Step 3: Main Orchestrator ────────────────────────────────────────────────

async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch NIFTY50 Futures 1-minute historical data from Upstox."
    )
    parser.add_argument("--start",    required=True, help="Start date YYYY-MM-DD")
    parser.add_argument("--end",      required=True, help="End date YYYY-MM-DD")
    parser.add_argument("--interval", default=1, type=int,
                        choices=[1, 3, 5, 15], help="Minute interval")
    parser.add_argument("--outdir",   default="data/upstox", help="Output directory")
    args = parser.parse_args()

    token = os.environ.get("UPSTOX_ACCESS_TOKEN")
    if not token:
        logger.error(
            "UPSTOX_ACCESS_TOKEN not set.\n"
            "  1. Run the app and complete Upstox OAuth.\n"
            "  2. docker exec quantioa-api-gateway env | grep UPSTOX_ACCESS_TOKEN\n"
            "  3. export UPSTOX_ACCESS_TOKEN=<value>"
        )
        sys.exit(1)

    start_dt = datetime.strptime(args.start, "%Y-%m-%d")
    end_dt   = datetime.strptime(args.end,   "%Y-%m-%d")

    # Build month list (YYYY-MM) for the full date range
    months: list[str] = []
    cursor = start_dt.replace(day=1)
    while cursor <= end_dt:
        months.append(cursor.strftime("%Y-%m"))
        # Advance to next month
        cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)

    logger.info("Target months: %s", months)

    # ── Download instrument master & find contracts ──────────────────────────
    try:
        inst_df = await download_nse_fo_instruments(token)
    except Exception as e:
        logger.error("Failed to download instrument master: %s", e)
        sys.exit(1)

    contracts = find_nifty_contracts(inst_df, months)
    if not contracts:
        logger.error(
            "No NIFTY FUT contracts found for the given date range.\n"
            "This can happen if the instrument master doesn't cover expired contracts.\n"
            "Try fetching for more recent months, or check Upstox instrument file."
        )
        sys.exit(1)

    # ── Fetch OHLCV for each contract ────────────────────────────────────────
    all_rows: list[list] = []
    today = datetime.now()

    async with httpx.AsyncClient() as client:
        for contract in contracts:
            expiry: pd.Timestamp = contract["expiry"]
            is_expired = expiry < pd.Timestamp(today)

            # Window = [global_start, min(global_end, contract_expiry)]
            # For active (non-expired) contracts, the contract covers the whole
            # requested range — don't clamp to expiry-month start.
            c_start = start_dt
            c_end   = min(end_dt, expiry.to_pydatetime().replace(tzinfo=None))

            logger.info(
                "Fetching %s  [%s → %s]  expired=%s",
                contract["symbol"],
                c_start.strftime("%Y-%m-%d"),
                c_end.strftime("%Y-%m-%d"),
                is_expired,
            )

            chunks = generate_chunks(c_start, c_end, max_days=29)
            for from_date, to_date in chunks:
                candles = await fetch_chunk(
                    client,
                    contract["key"],
                    args.interval,
                    from_date,
                    to_date,
                    token,
                    is_expired=is_expired,
                )
                all_rows.extend(candles)
                await asyncio.sleep(0.6)       # soft rate-limiting

    if not all_rows:
        logger.error(
            "No data was fetched. Possible causes:\n"
            "  - Access token expired (get a fresh token after OAuth)\n"
            "  - Contracts are too old / instrument keys changed\n"
            "  - Upstox expired-instruments API requires paid plan"
        )
        sys.exit(1)

    # ── Build and clean DataFrame ─────────────────────────────────────────────
    df = pd.DataFrame(
        all_rows,
        columns=["timestamp", "open", "high", "low", "close", "volume", "open_interest"],
    )
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = (
        df.sort_values("timestamp")
          .drop_duplicates("timestamp")
          .reset_index(drop=True)
    )

    # Filter to market hours only (9:15 – 15:30 IST)
    df["time_ist"] = df["timestamp"].dt.tz_convert("Asia/Kolkata").dt.time
    import datetime as dt_mod
    market_open  = dt_mod.time(9, 15)
    market_close = dt_mod.time(15, 30)
    df = df[(df["time_ist"] >= market_open) & (df["time_ist"] <= market_close)]
    df = df.drop(columns=["time_ist"]).reset_index(drop=True)

    # ── Save output ──────────────────────────────────────────────────────────
    out_dir = Path(args.outdir)
    out_dir.mkdir(parents=True, exist_ok=True)

    safe_start = args.start.replace("-", "")
    safe_end   = args.end.replace("-", "")
    filename   = f"NSE_FO_NIFTY_FUT_{args.interval}m_{safe_start}_to_{safe_end}.csv"
    out_path   = out_dir / filename

    df.to_csv(out_path, index=False)

    # ── Summary ──────────────────────────────────────────────────────────────
    logger.info("=" * 65)
    logger.info("NIFTY FUTURES FETCH COMPLETE")
    logger.info("=" * 65)
    logger.info("Contracts fetched  : %d  (%s)", len(contracts),
                ", ".join(c["symbol"] for c in contracts))
    logger.info("Total bars         : %d", len(df))
    logger.info("Price range        : ₹%.0f – ₹%.0f",
                df["close"].min(), df["close"].max())
    logger.info("Date range         : %s → %s",
                df["timestamp"].iloc[0], df["timestamp"].iloc[-1])
    logger.info("Lot size           : %d units", contracts[0]["lot_size"])
    logger.info(
        "1-lot value at avg : ₹%.0f",
        df["close"].mean() * contracts[0]["lot_size"],
    )
    logger.info("Saved to           : %s", out_path)
    logger.info("=" * 65)
    logger.info("Next step:")
    logger.info("  docker compose up -d --build backtest-service")
    logger.info("  # Then run backtest from http://localhost:3000")


if __name__ == "__main__":
    asyncio.run(main())
