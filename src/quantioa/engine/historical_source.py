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
    ):
        self.file_path = file_path
        self.symbol = symbol
        self.timestamp_col = timestamp_col
        self.date_format = date_format
        self.start_date = start_date
        self.end_date = end_date
        self._df: pd.DataFrame | None = None

    def _load(self) -> pd.DataFrame:
        """Load and validate the data file."""
        if self.file_path.endswith(".parquet"):
            df = pd.read_parquet(self.file_path)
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

        # Parse timestamp
        ts_col = self.timestamp_col.lower()
        if ts_col in df.columns:
            df[ts_col] = pd.to_datetime(df[ts_col], format=self.date_format)
            df = df.sort_values(ts_col).reset_index(drop=True)
            df["_ts_epoch"] = df[ts_col].astype("int64") / 1e9
        elif "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"], format=self.date_format)
            df = df.sort_values("date").reset_index(drop=True)
            df["_ts_epoch"] = df["date"].astype("int64") / 1e9
        else:
            # No timestamp column — use row index as sequential timestamps
            logger.warning("No timestamp column found; using row index as timestamp.")
            df["_ts_epoch"] = range(len(df))

        # Filter by date if provided
        if self.start_date and "_ts_epoch" in df.columns:
            start_dt = pd.to_datetime(self.start_date)
            start_epoch = start_dt.timestamp()
            df = df[df["_ts_epoch"] >= start_epoch]
            
        if self.end_date and "_ts_epoch" in df.columns:
            end_dt = pd.to_datetime(self.end_date)
            # Add 23:59:59 to the end date if it's just a YYYY-MM-DD
            if " " not in self.end_date and "T" not in self.end_date:
                end_dt += pd.Timedelta(days=1, seconds=-1)
            end_epoch = end_dt.timestamp()
            df = df[df["_ts_epoch"] <= end_epoch]

        logger.info(
            "Loaded %d rows from %s for %s", len(df), self.file_path, self.symbol
        )
        return df

    async def get_events(self) -> AsyncGenerator[MarketEvent, None]:
        """Yield one MarketEvent per OHLCV row, sorted by timestamp."""
        if self._df is None:
            self._df = self._load()

        for _, row in self._df.iterrows():
            yield MarketEvent(
                symbol=self.symbol,
                timestamp=float(row["_ts_epoch"]),
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row.get("volume", 0)),
                is_historical=True,
            )

    def is_live(self) -> bool:
        return False
