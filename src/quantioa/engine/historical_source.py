"""
HistoricalDataSource — loads OHLCV data from CSV or Parquet files for backtesting.

Expected CSV schema:
    timestamp,open,high,low,close,volume
    2024-01-02 09:15:00,22100.5,22150.0,22080.0,22145.0,150000

Parquet files are auto-detected by extension.
"""

from __future__ import annotations

import logging
from typing import AsyncGenerator

import pandas as pd

from quantioa.engine.data_source import DataSource
from quantioa.engine.event_types import MarketEvent

logger = logging.getLogger(__name__)


class HistoricalDataSource(DataSource):
    """Loads OHLCV data from CSV/Parquet and yields MarketEvent objects.

    Usage:
        source = HistoricalDataSource("data/NIFTY50_2024.csv", symbol="NIFTY50")
        async for event in source.get_events():
            ...
    """

    def __init__(
        self,
        file_path: str,
        symbol: str,
        timestamp_col: str = "timestamp",
        date_format: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        resample_minutes: int = 1,
    ):
        self.file_path = file_path
        self.symbol = symbol
        self.timestamp_col = timestamp_col
        self.date_format = date_format
        self.start_date = start_date
        self.end_date = end_date
        self.resample_minutes = resample_minutes
        self._df: pd.DataFrame | None = None

    def _load(self) -> pd.DataFrame:
        """Load and validate the data file."""
        if self.file_path.endswith(".parquet"):
            df = pd.read_parquet(self.file_path)
        elif self.file_path.endswith(".json"):
            import json
            with open(self.file_path, "r") as f:
                raw_data = json.load(f)
            df = pd.DataFrame(raw_data, columns=["timestamp_ms", "open", "high", "low", "close", "volume"])
            df["_ts_epoch"] = df["timestamp_ms"] / 1000.0
            self.timestamp_col = "_ts_epoch" # override for json
        else:
            df = pd.read_csv(self.file_path)

        # Normalize column names to lowercase
        df.columns = [c.strip().lower() for c in df.columns]

        # Validate required columns
        required = {"open", "high", "low", "close", "volume"}
        missing = required - set(df.columns)
        if missing:
            raise ValueError(
                f"Missing required columns: {missing}. "
                f"Available: {list(df.columns)}"
            )

        # Remember original row count for resample logging
        original_row_count = len(df)

        # Parse timestamp
        ts_col = self.timestamp_col.lower()
        if self.file_path.endswith(".json"):
            df["timestamp_dt"] = pd.to_datetime(df["_ts_epoch"], unit="s", utc=True)
            ts_col = "timestamp_dt"
        elif ts_col in df.columns:
            df[ts_col] = pd.to_datetime(df[ts_col], format=self.date_format, utc=True)
            df = df.sort_values(ts_col).reset_index(drop=True)
            df["_ts_epoch"] = (df[ts_col] - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
        elif "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"], format=self.date_format, utc=True)
            df = df.sort_values("date").reset_index(drop=True)
            df["_ts_epoch"] = (df["date"] - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
        else:
            # No timestamp column — use row index as sequential timestamps
            logger.warning("No timestamp column found; using row index as timestamp.")
            df["_ts_epoch"] = range(len(df))

        # Resample to larger timeframe if requested (e.g. 1m → 3m)
        if self.resample_minutes > 1 and ts_col in df.columns:
            rule = f"{self.resample_minutes}min"
            df = (
                df.set_index(ts_col)
                .resample(rule)
                .agg({
                    "open":   "first",
                    "high":   "max",
                    "low":    "min",
                    "close":  "last",
                    "volume": "sum",
                })
                .dropna(subset=["close"])  # type: ignore
                .reset_index()
            )
            df.rename(columns={ts_col: ts_col}, inplace=True)  # keep name
            df["_ts_epoch"] = (df[ts_col] - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
            logger.info(
                "Resampled %d 1m bars → %d %dm bars",
                original_row_count, len(df), self.resample_minutes,
            )

        # Filter by date if provided
        if self.start_date and "_ts_epoch" in df.columns:
            start_dt = pd.to_datetime(self.start_date, utc=True)
            start_epoch = (start_dt - pd.Timestamp("1970-01-01", tz="UTC")).total_seconds()
            df = df[df["_ts_epoch"] >= start_epoch] # type: ignore
            
        if self.end_date and "_ts_epoch" in df.columns:
            end_dt = pd.to_datetime(self.end_date, utc=True)
            # Add 23:59:59 to the end date if it's just a YYYY-MM-DD
            if " " not in self.end_date and "T" not in self.end_date:
                end_dt += pd.Timedelta(days=1, seconds=-1)
            end_epoch = (end_dt - pd.Timestamp("1970-01-01", tz="UTC")).total_seconds()
            df = df[df["_ts_epoch"] <= end_epoch] # type: ignore

        logger.info(
            "Loaded %d rows from %s for %s", len(df), self.file_path, self.symbol
        )
        return df # type: ignore

    def get_first_timestamp(self) -> float:
        """Return the first Unix timestamp in the dataset."""
        if self._df is None:
            self._df = self._load()
        if self._df.empty:
            return 0.0
        return float(self._df["_ts_epoch"].iloc[0])

    def get_first_price(self) -> float:
        """Return the first closing price in the dataset.

        Used by the backtest engine to auto-calibrate position quantity to
        the actual instrument price — whether that is a $65 token, a $22,000
        NIFTY futures contract, or any other instrument. Reads from the
        internal DataFrame directly without consuming the async generator.
        """
        if self._df is None:
            self._df = self._load()
        if self._df.empty:
            logger.warning("Empty dataset — returning fallback price 100.0")
            return 100.0
        return float(self._df["close"].iloc[0])

    async def get_events(self) -> AsyncGenerator[MarketEvent, None]:
        """Yield one MarketEvent per OHLCV row, sorted by timestamp."""
        if self._df is None:
            self._df = self._load()

        for _, row in self._df.iterrows():
            raw_vol = float(row.get("volume", 0.0)) # type: ignore
            yield MarketEvent(
                symbol=self.symbol,
                timestamp=float(row["_ts_epoch"]), # type: ignore
                open=float(row["open"]), # type: ignore
                high=float(row["high"]), # type: ignore
                low=float(row["low"]), # type: ignore
                close=float(row["close"]), # type: ignore
                volume=raw_vol if raw_vol > 0 else 1.0,
                is_historical=True,
            )

    def is_live(self) -> bool:
        return False
