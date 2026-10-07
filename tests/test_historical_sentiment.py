import pytest
from datetime import datetime, timezone
from quantioa.services.backtest.historical_sentiment import (
    HistoricalSentimentTimeline,
    SentimentMilestone,
    SCENARIO_SENTIMENT_TIMELINES,
    get_sentiment_timeline_for_scenario,
)


def test_timeline_milestone_resolution():
    timeline = SCENARIO_SENTIMENT_TIMELINES["ftx_collapse"]
    assert timeline is not None

    # Nov 2, 2022 (Phase 1: -0.15)
    ts_nov2 = datetime(2022, 11, 2, 12, 0, tzinfo=timezone.utc).timestamp()
    s1 = timeline.get_sentiment_at(ts_nov2)
    assert s1["score"] == -0.15
    assert "Alameda" in s1["summary"]

    # Nov 7, 2022 (Phase 2: -0.65)
    ts_nov7 = datetime(2022, 11, 7, 0, 0, tzinfo=timezone.utc).timestamp()
    s2 = timeline.get_sentiment_at(ts_nov7)
    assert s2["score"] == -0.65
    assert "FTT" in s2["summary"]

    # Nov 9, 2022 (Phase 3: -0.95 peak panic)
    ts_nov9 = datetime(2022, 11, 9, 0, 0, tzinfo=timezone.utc).timestamp()
    s3 = timeline.get_sentiment_at(ts_nov9)
    assert s3["score"] == -0.95
    assert "halts withdrawals" in s3["summary"]

    # Nov 11, 2022 (Phase 4: -0.40 capitulation bounce)
    ts_nov11 = datetime(2022, 11, 11, 0, 0, tzinfo=timezone.utc).timestamp()
    s4 = timeline.get_sentiment_at(ts_nov11)
    assert s4["score"] == -0.40
    assert "Chapter 11" in s4["summary"]


def test_etf_approval_timeline():
    timeline = get_sentiment_timeline_for_scenario("etf_approval")
    assert timeline is not None

    # Jan 10, 2024 21:00 UTC (Official omnibus approval)
    ts_approval = datetime(2024, 1, 10, 21, 0, tzinfo=timezone.utc).timestamp()
    s = timeline.get_sentiment_at(ts_approval)
    assert s["score"] == +0.98
    assert "officially approves" in s["summary"]

    # Jan 11, 2024 16:00 UTC (Day 1 GBTC redemption sell-the-news flush)
    ts_dump = datetime(2024, 1, 11, 16, 0, tzinfo=timezone.utc).timestamp()
    s_dump = timeline.get_sentiment_at(ts_dump)
    assert s_dump["score"] == -0.30
    assert "sell-the-news" in s_dump["summary"]


def test_yen_flash_crash_timeline():
    timeline = get_sentiment_timeline_for_scenario("yen_flash_crash")
    assert timeline is not None

    # Aug 5, 2024 Black Monday
    ts_crash = datetime(2024, 8, 5, 12, 0, tzinfo=timezone.utc).timestamp()
    s_crash = timeline.get_sentiment_at(ts_crash)
    assert s_crash["score"] == -0.92

    # Aug 6, 2024 BOJ Dovish pivot
    ts_pivot = datetime(2024, 8, 6, 12, 0, tzinfo=timezone.utc).timestamp()
    s_pivot = timeline.get_sentiment_at(ts_pivot)
    assert s_pivot["score"] == +0.45


@pytest.mark.asyncio
async def test_stream_backtest_emits_dynamic_sentiment_events():
    from quantioa.services.backtest.main import stream_backtest
    import json

    # 15-minute slice across Nov 6 11:55 to 12:10 boundary (CZ liquidation milestone transition)
    response = await stream_backtest(
        capital=100_000.0,
        symbol="BTC/USDT",
        timeframe="1m",
        start_date="2022-11-06 11:55:00",
        end_date="2022-11-06 12:10:00",
        scenario="ftx_collapse",
        throttle_ms=10,
    )

    narrative_logs = []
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
            if event_type == "log" and data_str:
                data = json.loads(data_str)
                msg = data.get("message", "")
                if "Narrative" in msg or "📰" in msg:
                    narrative_logs.append(msg)
        if len(narrative_logs) >= 2:
            break

    assert len(narrative_logs) >= 2, f"Expected at least 2 narrative logs, got {narrative_logs}"
    assert any("Historical Narrative Activated" in log for log in narrative_logs)
    assert any("Breaking Macro Narrative" in log for log in narrative_logs)


