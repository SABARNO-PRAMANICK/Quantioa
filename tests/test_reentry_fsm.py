import pytest
from quantioa.engine.reentry_fsm import ReEntryStateMachine, FSMState


def test_reentry_fsm_short_pullback():
    fsm = ReEntryStateMachine(beta_pullback=0.80, max_wait_ticks=30)
    
    # Position closed SHORT at $20,000 with ATR = 100
    # Trigger for short pullback is price bouncing UP to 20,000 + 80 = 20,080
    fsm.on_position_closed(exit_price=20000.0, atr=100.0, direction="SELL")
    assert fsm.state == FSMState.PULLBACK_WAIT
    assert fsm.trigger_price == 20080.0
    
    # Tick 1: price drops to 19,950 (not pulled back yet)
    d1 = fsm.update(current_price=19950.0, high=19960.0, low=19940.0, vwap=20000.0)
    assert d1.action == "WAIT"
    
    # Tick 2: price bounces UP to 20,085 (reaches trigger) with price < VWAP
    d2 = fsm.update(current_price=20085.0, high=20090.0, low=20070.0, vwap=20100.0)
    assert d2.action == "RE_ENTER"
    assert d2.direction == "SELL"
    assert fsm.state == FSMState.IDLE


def test_reentry_fsm_timeout_and_donchian_breakdown():
    fsm = ReEntryStateMachine(beta_pullback=0.80, max_wait_ticks=5, donchian_period=5)
    
    # Short closed at 20,000
    fsm.on_position_closed(exit_price=20000.0, atr=100.0, direction="SELL")
    assert fsm.state == FSMState.PULLBACK_WAIT
    
    # 5 ticks of continued crash without bounce
    for i in range(5):
        p = 20000.0 - (i + 1) * 50.0
        fsm.update(current_price=p, high=p + 10, low=p - 10, vwap=20000.0)
    
    # Should transition to TREND_CONTINUATION_SEARCH on tick 5
    assert fsm.state == FSMState.TREND_CONTINUATION_SEARCH
    
    # Next tick breaks to a new low
    d = fsm.update(current_price=19600.0, high=19650.0, low=19580.0, vwap=20000.0)
    assert d.action == "RE_ENTER"
    assert d.direction == "SELL"
    assert fsm.state == FSMState.IDLE
