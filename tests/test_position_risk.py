import pytest
from quantioa.risk.position_risk import PositionRiskManager


def test_breakeven_ratchet_long():
    mgr = PositionRiskManager()
    # Register LONG at $20,000 with ATR = $100
    sl = mgr.register_position("BTC/USDT", "LONG", entry_price=20000.0, atr=100.0)
    assert sl.stop_price < 20000.0
    initial_stop = sl.stop_price

    # Price rises by +$410 (MFE = 410 >= max(3.5*100=350, min_dist*0.8=400) = 400, price >= be_stop + 0.5*min_dist)
    # Breakeven ratchet should activate
    hit = mgr.update("BTC/USDT", current_price=20410.0, atr=100.0, high=20410.0, low=20000.0)
    assert not hit
    assert sl.breakeven_triggered is True
    # Stop should now be entry + friction >= 20000.0
    assert sl.stop_price >= 20000.0
    assert sl.stop_price > initial_stop


def test_breakeven_ratchet_short():
    mgr = PositionRiskManager()
    # Register SHORT at $20,000 with ATR = $100
    sl = mgr.register_position("BTC/USDT", "SHORT", entry_price=20000.0, atr=100.0)
    assert sl.stop_price > 20000.0
    initial_stop = sl.stop_price

    # Price drops by -$410 (MFE = 410 >= max(3.5*100=350, min_dist*0.8=400) = 400, price <= be_stop - 0.5*min_dist)
    # Breakeven ratchet should activate
    hit = mgr.update("BTC/USDT", current_price=19590.0, atr=100.0, high=20000.0, low=19590.0)
    assert not hit
    assert sl.breakeven_triggered is True
    # Stop should now be entry - friction <= 20000.0
    assert sl.stop_price <= 20000.0
    assert sl.stop_price < initial_stop


def test_scam_wick_invalidation():
    mgr = PositionRiskManager()
    # Register LONG at $20,000 with ATR = $100, stop is around $19,700
    sl = mgr.register_position("BTC/USDT", "LONG", entry_price=20000.0, atr=100.0)
    stop = sl.stop_price

    # Single tick drops deep below stop with low volume (< 1.8 * avg_volume)
    # It should be absorbed as a scam wick on the first tick
    hit_1 = mgr.update(
        "BTC/USDT",
        current_price=stop - 60.0,
        atr=100.0,
        high=20000.0,
        low=stop - 60.0,
        volume=50.0,
        avg_volume=100.0,  # volume 50 < 1.8 * 100 = 180
    )
    assert hit_1 is False  # Wick absorbed!
    assert sl.breach_count == 1

    # If next tick recovers above stop
    hit_2 = mgr.update(
        "BTC/USDT",
        current_price=20000.0,
        atr=100.0,
        high=20000.0,
        low=20000.0,
        volume=50.0,
        avg_volume=100.0,
    )
    assert hit_2 is False
    assert sl.breach_count == 0  # Reset!
