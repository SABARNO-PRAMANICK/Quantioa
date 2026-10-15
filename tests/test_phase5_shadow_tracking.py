"""
Comprehensive Test Suite for Phase 5: Shadow-Tracking & Implementation Shortfall (IS).

Validates:
1. Shadow trade recording on executed paper market and limit orders.
2. Calculation of Arrival Implementation Shortfall: IS = Side * (P_fill - M_d) * Q + Fee.
3. Live L2 order book replay at t_decision + 80ms to derive reference book-walk fill (P_ref).
4. Strict pessimism guarantee: Modeled slippage >= Reference book slippage.
5. Calibration engine acceptance: |Mean Slippage Error| < 1.0 bps with >=95% pessimism fraction.
6. Integration with PaperTradingAdapter v2: every execution logs into shadow registry.
"""

from __future__ import annotations

import math
import pytest

from quantioa.engine.shadow_tracker import (
    ImplementationShortfallTracker,
    ShadowTradeRecord,
    CalibrationReport,
)
from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.models.types import Order, OrderBookLevel, OrderBookSnapshot
from quantioa.models.enums import OrderType, TradeSide


# ─── 1. Shadow Recorder & Implementation Shortfall Math ────────────────────────

def test_shadow_recorder_arrival_shortfall_buy():
    """Verify arrival Implementation Shortfall formula for BUY order."""
    tracker = ImplementationShortfallTracker()
    # BUY 2.0 BTC: Arrival mid = 50,000, Modeled fill = 50,012 (12 USD slippage), Fee = 25 USD
    # IS = (+1) * (50,012 - 50,000) * 2.0 + 25.0 = 24.0 + 25.0 = $49.00
    record = tracker.record_paper_trade(
        trade_id="TR-BUY-1",
        symbol="BTC/USDC:USDC",
        side="BUY",
        quantity=2.0,
        arrival_mid_price=50000.0,
        modeled_fill_price=50012.0,
        simulated_slippage_bps=2.4,
        fee_paid=25.0,
    )

    assert record.trade_id == "TR-BUY-1"
    assert record.side == "BUY"
    assert record.implementation_shortfall == pytest.approx(49.0)


def test_shadow_recorder_arrival_shortfall_sell():
    """Verify arrival Implementation Shortfall formula for SELL order."""
    tracker = ImplementationShortfallTracker()
    # SELL 2.0 BTC: Arrival mid = 50,000, Modeled fill = 49,985 (15 USD slippage), Fee = 25 USD
    # IS = (-1) * (49,985 - 50,000) * 2.0 + 25.0 = (-1) * (-15) * 2 + 25 = 30.0 + 25.0 = $55.00
    record = tracker.record_paper_trade(
        trade_id="TR-SELL-1",
        symbol="BTC/USDC:USDC",
        side="SELL",
        quantity=2.0,
        arrival_mid_price=50000.0,
        modeled_fill_price=49985.0,
        simulated_slippage_bps=3.0,
        fee_paid=25.0,
    )

    assert record.trade_id == "TR-SELL-1"
    assert record.side == "SELL"
    assert record.implementation_shortfall == pytest.approx(55.0)


# ─── 2. Reference Book Replay & Pessimism Verification ─────────────────────────

def test_replay_reference_book_pessimism():
    """Replay against actual depth at t + 80ms confirms modeled fill is pessimistic."""
    tracker = ImplementationShortfallTracker()
    # Modeled slippage was 4.0 bps
    tracker.record_paper_trade(
        trade_id="TR-REPLAY-1",
        symbol="BTC/USDC:USDC",
        side="BUY",
        quantity=1.0,
        arrival_mid_price=50000.0,
        modeled_fill_price=50020.0,
        simulated_slippage_bps=4.0,
        fee_paid=12.5,
    )

    # Reference book at t + 80ms had ask level at 50,010 (2.0 bps slippage)
    ref_book = OrderBookSnapshot(
        symbol="BTC/USDC:USDC",
        bids=[OrderBookLevel(price=49990.0, quantity=5.0)],
        asks=[OrderBookLevel(price=50010.0, quantity=2.0)],
        timestamp=100.080,
    )

    replayed = tracker.replay_reference_book("TR-REPLAY-1", ref_book)

    assert replayed is not None
    assert replayed.reference_fill_price == 50010.0
    assert replayed.reference_slippage_bps == pytest.approx(2.0)
    # Modeled (4.0 bps) >= Reference (2.0 bps) -> Pessimistic guarantee holds!
    assert replayed.is_pessimistic is True


# ─── 3. Calibration Engine Acceptance Criterion ────────────────────────────────

def test_calibration_acceptance_criterion():
    """Calibration passes when |Mean Error| < 1.0 bps and >=95% of fills are pessimistic."""
    tracker = ImplementationShortfallTracker(calibration_tolerance_bps=1.0, min_pessimism_threshold=0.95)

    # Simulate 100 executed trades
    for i in range(100):
        tid = f"TR-{i:03d}"
        # Modeled slippage ~ 3.2 bps, Reference slippage ~ 2.8 bps (error = +0.4 bps, within 1.0 bps bound)
        tracker.record_paper_trade(
            trade_id=tid,
            symbol="BTC/USDC:USDC",
            side="BUY",
            quantity=1.0,
            arrival_mid_price=50000.0,
            modeled_fill_price=50016.0,
            simulated_slippage_bps=3.2,
            fee_paid=12.5,
        )
        # Replay against reference book with 2.8 bps
        ref_book = {
            "bids": [[49986.0, 5.0]],
            "asks": [[50014.0, 5.0]],
        }
        tracker.replay_reference_book(tid, ref_book)

    report = tracker.calibrate()

    assert report.total_records == 100
    assert report.replayed_records == 100
    assert report.abs_mean_error_bps < 1.0
    assert report.pessimistic_fraction == 1.0
    assert report.passes_calibration is True


# ─── 4. PaperTradingAdapter v2 Shadow Integration ──────────────────────────────

@pytest.mark.asyncio
async def test_paper_adapter_shadow_integration():
    """Executing orders on PaperTradingAdapter v2 automatically populates shadow registry."""
    adapter = PaperTradingAdapter(initial_capital=100_000.0, realistic_matching=True)
    symbol = "BTC/USDC:USDC"
    adapter.update_order_book(
        symbol,
        bids=[(50000.0, 5.0)],
        asks=[(50000.0, 5.0)],
    )

    # 1. Execute market order
    order = Order(symbol=symbol, side=TradeSide.LONG, quantity=1, order_type=OrderType.MARKET)
    resp = await adapter.place_order(order)

    # Verify shadow record was created
    recent = adapter.shadow_tracker.get_recent_records(1)
    assert len(recent) == 1
    record = recent[0]
    assert record.trade_id == resp.order_id
    assert record.symbol == symbol
    assert record.side == "LONG"
    assert record.quantity == 1.0
    assert record.modeled_fill_price == resp.filled_price
    assert record.fee_paid > 0.0

    # 2. Replay reference book via adapter helper
    ref_snapshot = OrderBookSnapshot(
        symbol=symbol,
        bids=[OrderBookLevel(price=resp.filled_price, quantity=5.0)],
        asks=[OrderBookLevel(price=resp.filled_price, quantity=5.0)],
        timestamp=100.080,
    )
    replayed = adapter.replay_reference_book(resp.order_id, ref_snapshot)
    assert replayed is not None
    assert replayed.reference_fill_price == resp.filled_price

    # 3. Calibrate via adapter helper
    cal_report = adapter.calibrate_shadow_tracking()
    assert cal_report.replayed_records == 1
    assert cal_report.passes_calibration is True
