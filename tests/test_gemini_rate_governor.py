"""
Unit tests for the GeminiRateGovernor institutional rate limiter.

Verifies:
1. Exactly 1 Gemini call per 1m candle interval.
2. Max 2 anomaly calls per 1m window.
3. Minimum 25-second cooldown gap between anomaly calls.
4. Early anomaly calls before 1m are valid.
5. Anomaly clashing with 1m candle awards the valid flag to the 1m call.
"""

import pytest
from quantioa.risk.rate_governor import GeminiRateGovernor, RateGovernorDecision


def test_initial_candle_hit():
    gov = GeminiRateGovernor()
    dec = gov.evaluate(symbol="BTC", now_ts=1000.0, anomaly_detected=False)
    assert dec.should_execute is True
    assert dec.valid_flag is True
    assert dec.trigger_source == "1M_CANDLE_CLOSE"


def test_sub_ms_ticks_without_anomaly_suppressed():
    gov = GeminiRateGovernor()
    # Initial 1m candle
    gov.evaluate(symbol="BTC", now_ts=1000.0, anomaly_detected=False)

    # 10 sub-ms ticks arriving over the next 20 seconds without anomaly
    for i in range(10):
        dec = gov.evaluate(symbol="BTC", now_ts=1000.0 + (i * 2.0), anomaly_detected=False)
        assert dec.should_execute is False
        assert dec.valid_flag is False


def test_early_anomaly_call_valid_under_quota():
    gov = GeminiRateGovernor()
    gov.evaluate(symbol="BTC", now_ts=1000.0, anomaly_detected=False)

    # Early anomaly at second 15
    dec1 = gov.evaluate(symbol="BTC", now_ts=1015.0, anomaly_detected=True, anomaly_detail="AZTE_SHOCK")
    assert dec1.should_execute is True
    assert dec1.valid_flag is True
    assert "ANOMALY_INTERRUPT" in dec1.trigger_source
    assert dec1.calls_in_window == 1


def test_anomaly_cooldown_gap_enforced():
    gov = GeminiRateGovernor()
    gov.evaluate(symbol="BTC", now_ts=1000.0, anomaly_detected=False)

    # Anomaly 1 at second 15 -> approved
    dec1 = gov.evaluate(symbol="BTC", now_ts=1015.0, anomaly_detected=True)
    assert dec1.should_execute is True

    # Anomaly 2 at second 25 (gap = 10s < 25s) -> rate-limited!
    dec2 = gov.evaluate(symbol="BTC", now_ts=1025.0, anomaly_detected=True)
    assert dec2.should_execute is False
    assert dec2.valid_flag is False
    assert dec2.trigger_source == "ANOMALY_RATE_LIMITED"
    assert dec2.cooldown_remaining == pytest.approx(15.0)

    # Anomaly 2 at second 41 (gap = 26s >= 25s) -> approved!
    dec3 = gov.evaluate(symbol="BTC", now_ts=1041.0, anomaly_detected=True)
    assert dec3.should_execute is True
    assert dec3.valid_flag is True
    assert dec3.calls_in_window == 2


def test_max_two_anomaly_calls_per_minute_enforced():
    gov = GeminiRateGovernor()
    gov.evaluate(symbol="BTC", now_ts=1000.0, anomaly_detected=False)

    # Call 1 at second 10 (gap inf >= 25s) -> OK (1/2)
    dec1 = gov.evaluate(symbol="BTC", now_ts=1010.0, anomaly_detected=True)
    assert dec1.should_execute is True

    # Call 2 at second 36 (gap 26s >= 25s) -> OK (2/2)
    dec2 = gov.evaluate(symbol="BTC", now_ts=1036.0, anomaly_detected=True)
    assert dec2.should_execute is True

    # Call 3 attempt at second 50 (gap 14s < 25s and calls=2) -> BLOCKED
    dec3 = gov.evaluate(symbol="BTC", now_ts=1050.0, anomaly_detected=True)
    assert dec3.should_execute is False
    assert dec3.valid_flag is False


def test_anomaly_clashes_with_1m_call_awards_1m_valid_flag():
    gov = GeminiRateGovernor()
    # Initial 1m candle at t=1000
    gov.evaluate(symbol="BTC", now_ts=1000.0, anomaly_detected=False)

    # Anomaly at t=1057 (time_since_1m = 57s >= 55s -> within 5s clash window)
    dec = gov.evaluate(symbol="BTC", now_ts=1057.0, anomaly_detected=True, anomaly_detail="SPREAD_BLOWOUT")
    assert dec.should_execute is True
    assert dec.valid_flag is True
    assert dec.is_clash_promoted is True
    assert "1M_CANDLE_CLOSE" in dec.trigger_source

    # Verify that the 1m timer was reset so no duplicate call fires at t=1060
    dec_60 = gov.evaluate(symbol="BTC", now_ts=1060.0, anomaly_detected=False)
    assert dec_60.should_execute is False  # Only 3 seconds passed since promoted 1m call


def test_regular_1m_candle_close_every_60s():
    gov = GeminiRateGovernor()
    dec0 = gov.evaluate(symbol="BTC", now_ts=1000.0, anomaly_detected=False)
    assert dec0.should_execute is True

    # At t=1060 (60s later)
    dec1 = gov.evaluate(symbol="BTC", now_ts=1060.0, anomaly_detected=False)
    assert dec1.should_execute is True
    assert dec1.valid_flag is True
    assert dec1.trigger_source == "1M_CANDLE_CLOSE"

    # At t=1120 (another 60s later)
    dec2 = gov.evaluate(symbol="BTC", now_ts=1120.0, anomaly_detected=False)
    assert dec2.should_execute is True
    assert dec2.valid_flag is True
