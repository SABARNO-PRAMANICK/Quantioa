"""End-to-End integration test for Backtest Streaming with Trajectory Dataset Generation.

Validates that running stream_backtest over a historical regime:
1. Ingests tick events
2. Builds sliding candle windows & indicator states
3. Captures AI deliberations
4. Commits Parquet and JSONL datasets
5. Delivers dataset summary in the final SSE status payload
"""

import json
from pathlib import Path
import pytest
from unittest.mock import AsyncMock, patch

from quantioa.services.backtest.main import stream_backtest


@pytest.mark.asyncio
async def test_stream_backtest_generates_trajectory_dataset():
    # Run a fast 75-candle slice of FTX collapse (warmup + AI triggers)
    response = await stream_backtest(
        capital=100_000.0,
        symbol="BTC/USDT",
        timeframe="1m",
        start_date="2022-11-01 00:00:00",
        end_date="2022-11-01 01:15:00",  # ~75 minutes = 75 bars
        scenario="ftx_collapse",
        throttle_ms=10,  # Fast 10ms throttling
    )

    events = []
    final_status = None

    async for chunk in response.body_iterator:
        for line in chunk.split("\n\n"):
            if not line.strip():
                continue
            lines = line.strip().split("\n")
            event_type = ""
            data_str = ""
            for l in lines:
                if l.startswith("event: "):
                    event_type = l[7:].strip()
                elif l.startswith("data: "):
                    data_str = l[6:].strip()
            if event_type and data_str:
                data = json.loads(data_str)
                events.append((event_type, data))
                if event_type == "status" and data.get("message") == "Backtest Complete":
                    final_status = data

    assert len(events) > 50
    assert final_status is not None, "Did not receive final Backtest Complete status event"
    stats = final_status.get("stats", {})
    assert stats.get("ticks_processed", 0) >= 70

    # Verify trajectory dataset was created and registered in stats
    dataset_summary = stats.get("dataset")
    assert dataset_summary is not None, "Dataset summary missing in stats"
    assert dataset_summary.get("saved") is True
    assert dataset_summary.get("scenario") == "ftx_collapse"
    assert dataset_summary.get("run_number") is not None

    parquet_path = Path(dataset_summary["parquet_path"])
    jsonl_path = Path(dataset_summary["jsonl_path"])
    assert parquet_path.exists(), f"Parquet dataset does not exist: {parquet_path}"
    assert jsonl_path.exists(), f"JSONL dataset does not exist: {jsonl_path}"
    assert parquet_path.stat().st_size > 0
    assert parquet_path.parent.name == "ftx_collapse"
    assert parquet_path.parent.parent.name == "datasets"
    assert parquet_path.name.startswith("ftx_collapse_run_")
    assert parquet_path.name.endswith(".parquet")
