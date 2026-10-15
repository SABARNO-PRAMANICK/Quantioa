"""
Comprehensive Test Suite for Phase 3: PaperTradingAdapter v2 Realistic Matching Engine.

Validates institutional-grade simulation guarantees matching Hyperliquid L1 venue mechanics:
1. Live L2 Book-Walk matching across depth levels: P_book = sum(p_i * q_i) / Q.
2. Latency-induced adverse drift: Delta P_drift = Side * kappa * sigma_1s * sqrt(L).
3. Square-root market impact: Impact_bps = Y * sigma_daily * sqrt(Q * P / ADV) * 10000.
4. Taker fee deduction (0.025%) and maker fee rebate (-0.002%).
5. Passive limit order queue-ahead tracking (Q_ahead) and zero fill-on-touch guarantee.
6. Public trade queue consumption and exhaustion.
7. Fill-through condition on trades printing through limit price level.
8. Cancellation factor (phi = 0.50) on unprinted depth reductions.
9. Hyperliquid 1-hour perpetual funding accrual (-Position * OraclePrice * r_1h).
10. Isolated scorecard line items (Realized Alpha vs Funding vs Fees).
"""

from __future__ import annotations

import math
import pytest

from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.models.enums import OrderStatus, OrderType, TradeSide
from quantioa.models.types import Order, PublicTrade


@pytest.fixture
def paper_engine() -> PaperTradingAdapter:
    """Fixture providing PaperTradingAdapter v2 with explicit realistic parameters."""
    return PaperTradingAdapter(
        initial_capital=100_000.0,
        kappa=0.40,
        latency_seconds=0.080,
        impact_y=0.50,
        daily_volatility=0.04,
        default_adv=50_000_000.0,
        phi_cancel=0.50,
        maker_fee_rate=-0.00002,  # -0.002% rebate
        taker_fee_rate=0.00025,   # 0.025% fee
        realistic_matching=True,
    )


# ─── 1. Market Orders: L2 Book-Walk Depth Slippage ─────────────────────────────

@pytest.mark.asyncio
async def test_market_order_l2_book_walk_depth(paper_engine: PaperTradingAdapter):
    """Order walks multiple book levels when top-of-book depth is insufficient."""
    symbol = "BTC/USDC:USDC"
    # Book depth:
    # Ask L1: 1.0 @ 50,000
    # Ask L2: 2.0 @ 50,010
    # Ask L3: 5.0 @ 50,020
    bids = [(49990.0, 5.0), (49980.0, 5.0)]
    asks = [(50000.0, 1.0), (50010.0, 2.0), (50020.0, 5.0)]
    paper_engine.update_order_book(symbol, bids=bids, asks=asks)

    # Buy 3.0 BTC: consumes 1.0 @ 50,000 + 2.0 @ 50,010 -> Weighted P_book = 50,006.6667
    order = Order(symbol=symbol, side=TradeSide.LONG, quantity=3, order_type=OrderType.MARKET)
    resp = await paper_engine.place_order(order)

    expected_p_book = (1.0 * 50000.0 + 2.0 * 50010.0) / 3.0

    assert resp.status == OrderStatus.FILLED
    assert resp.filled_price is not None
    # Executed fill price should be >= expected_p_book due to adverse drift and market impact
    assert resp.filled_price > expected_p_book
    assert len(paper_engine._orders) == 1
    assert paper_engine._orders[0].slippage_bps > 0.0


# ─── 2. Latency Adverse Drift & Square-Root Impact Verification ────────────────

def test_adverse_drift_and_impact_mathematics(paper_engine: PaperTradingAdapter):
    """Verify exact formula values for Delta P_drift and square-root impact."""
    symbol = "BTC/USDC:USDC"
    bids = [(50000.0, 10.0)]
    asks = [(50000.0, 10.0)]
    paper_engine.update_order_book(symbol, bids=bids, asks=asks)

    qty = 2.0
    p_fill_buy, p_book_buy, slip_buy = paper_engine._calculate_book_walk_fill(symbol, "BUY", qty)
    p_fill_sell, p_book_sell, slip_sell = paper_engine._calculate_book_walk_fill(symbol, "SELL", qty)

    # P_book should equal 50,000
    assert p_book_buy == 50000.0
    assert p_book_sell == 50000.0

    # Theoretical Delta P_drift:
    # sigma_1s = (daily_vol / sqrt(86400)) * P_book
    sigma_1s = (0.04 / math.sqrt(86400.0)) * 50000.0
    expected_drift = 0.40 * sigma_1s * math.sqrt(0.080)

    # Theoretical Impact_bps:
    dollar_value = qty * 50000.0
    expected_impact_bps = 0.50 * 0.04 * math.sqrt(dollar_value / 50_000_000.0) * 10000.0
    expected_impact_adj = 50000.0 * (expected_impact_bps / 10000.0)

    expected_fill_buy = 50000.0 + expected_drift + expected_impact_adj
    expected_fill_sell = 50000.0 - expected_drift - expected_impact_adj

    assert math.isclose(p_fill_buy, expected_fill_buy, rel_tol=1e-6)
    assert math.isclose(p_fill_sell, expected_fill_sell, rel_tol=1e-6)
    assert p_fill_buy > 50000.0
    assert p_fill_sell < 50000.0


# ─── 3. Taker Fees Deduction ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_taker_fee_deduction(paper_engine: PaperTradingAdapter):
    """Market orders deduct 0.025% taker fee from cash balance."""
    symbol = "BTC/USDC:USDC"
    paper_engine.update_order_book(symbol, bids=[(50000.0, 10.0)], asks=[(50000.0, 10.0)])

    initial_cash = paper_engine._cash
    order = Order(symbol=symbol, side=TradeSide.LONG, quantity=1, order_type=OrderType.MARKET)
    resp = await paper_engine.place_order(order)

    fill_price = resp.filled_price
    expected_fee = fill_price * 1 * 0.00025

    assert math.isclose(paper_engine._total_fees_paid, expected_fee, rel_tol=1e-5)
    assert math.isclose(paper_engine._cash, initial_cash - expected_fee, rel_tol=1e-5)


# ─── 4. Passive Limit Orders & Queue Ahead (Q_ahead) Tracking ──────────────────

@pytest.mark.asyncio
async def test_passive_limit_order_places_with_queue_ahead(paper_engine: PaperTradingAdapter):
    """Passive limit order joins book, does not fill immediately, and tracks Q_ahead."""
    symbol = "BTC/USDC:USDC"
    # Current best bid is 49,990 (5.0 qty) and best ask is 50,010 (5.0 qty)
    # Depth at 49,980 is 3.5 qty
    bids = [(49990.0, 5.0), (49980.0, 3.5), (49970.0, 10.0)]
    asks = [(50010.0, 5.0), (50020.0, 5.0)]
    paper_engine.update_order_book(symbol, bids=bids, asks=asks)

    # Place buy limit order at 49,980 for 1.0 BTC
    limit_order = Order(
        symbol=symbol,
        side=TradeSide.LONG,
        quantity=1,
        order_type=OrderType.LIMIT,
        price=49980.0,
    )
    resp = await paper_engine.place_order(limit_order)

    assert resp.status == OrderStatus.NEW
    assert resp.order_id in paper_engine._resting_orders

    resting = paper_engine._resting_orders[resp.order_id]
    # Queue ahead includes 5.0 BTC at 49,990 (better price) + 3.5 BTC at 49,980 = 8.5 BTC
    assert resting.queue_ahead == 8.5
    assert resting.is_maker is True


# ─── 5. Zero Fill-On-Touch Guarantee & Trade Consumption ───────────────────────

@pytest.mark.asyncio
async def test_zero_fill_on_touch_and_queue_consumption(paper_engine: PaperTradingAdapter):
    """Public trade at limit price reduces Q_ahead, but does NOT fill until Q_ahead <= 0."""
    symbol = "BTC/USDC:USDC"
    bids = [(49980.0, 4.0)]
    asks = [(50010.0, 5.0)]
    paper_engine.update_order_book(symbol, bids=bids, asks=asks)

    # Place buy limit at 49,980 (Q_ahead = 4.0)
    limit_order = Order(
        symbol=symbol,
        side=TradeSide.LONG,
        quantity=1,
        order_type=OrderType.LIMIT,
        price=49980.0,
    )
    resp = await paper_engine.place_order(limit_order)
    order_id = resp.order_id

    # Trade prints at 49,980 for 2.0 BTC (Partial consumption of queue ahead)
    trade_1 = PublicTrade(
        symbol=symbol,
        price=49980.0,
        quantity=2.0,
        side="sell",
        timestamp=100.0,
    )
    paper_engine.on_public_trade(trade_1)

    # Order should STILL be open (NOT filled on touch!)
    assert order_id in paper_engine._resting_orders
    resting = paper_engine._resting_orders[order_id]
    assert math.isclose(resting.queue_ahead, 2.0, rel_tol=1e-5)

    # Trade prints another 2.5 BTC at 49,980 (Exhausts remaining 2.0 queue ahead!)
    trade_2 = PublicTrade(
        symbol=symbol,
        price=49980.0,
        quantity=2.5,
        side="sell",
        timestamp=101.0,
    )
    paper_engine.on_public_trade(trade_2)

    # Now the order should be FILLED as maker with maker rebate!
    assert order_id not in paper_engine._resting_orders
    filled_order = next(o for o in paper_engine._orders if o.order_id == order_id)
    assert filled_order.status == "FILLED"
    assert filled_order.is_maker is True
    # Maker rebate = -0.002% -> fee_paid is negative
    expected_rebate = 49980.0 * 1 * (-0.00002)
    assert math.isclose(filled_order.fee_paid, expected_rebate, rel_tol=1e-5)


# ─── 6. Fill-Through Condition (Print Through Limit Price) ─────────────────────

@pytest.mark.asyncio
async def test_fill_through_condition(paper_engine: PaperTradingAdapter):
    """When a trade prints THROUGH our price level, order fills immediately."""
    symbol = "BTC/USDC:USDC"
    bids = [(49980.0, 10.0)]
    asks = [(50010.0, 5.0)]
    paper_engine.update_order_book(symbol, bids=bids, asks=asks)

    # Place buy limit at 49,980 with large Q_ahead = 10.0
    limit_order = Order(
        symbol=symbol,
        side=TradeSide.LONG,
        quantity=1,
        order_type=OrderType.LIMIT,
        price=49980.0,
    )
    resp = await paper_engine.place_order(limit_order)
    order_id = resp.order_id

    # Trade prints at 49,970 (10 points BELOW our limit price -> print through!)
    trade_through = PublicTrade(
        symbol=symbol,
        price=49970.0,
        quantity=0.1,
        side="sell",
        timestamp=105.0,
    )
    paper_engine.on_public_trade(trade_through)

    # Immediate fill guaranteed regardless of queue ahead
    assert order_id not in paper_engine._resting_orders
    filled = next(o for o in paper_engine._orders if o.order_id == order_id)
    assert filled.status == "FILLED"
    assert filled.price == 49980.0


# ─── 7. Cancellation Factor (phi = 0.50) ──────────────────────────────────────

@pytest.mark.asyncio
async def test_cancellation_factor_decay(paper_engine: PaperTradingAdapter):
    """Unprinted depth reduction reduces Q_ahead by 50% (phi = 0.50)."""
    symbol = "BTC/USDC:USDC"
    bids = [(49980.0, 10.0)]
    asks = [(50010.0, 5.0)]
    paper_engine.update_order_book(symbol, bids=bids, asks=asks)

    limit_order = Order(
        symbol=symbol,
        side=TradeSide.LONG,
        quantity=1,
        order_type=OrderType.LIMIT,
        price=49980.0,
    )
    resp = await paper_engine.place_order(limit_order)
    order_id = resp.order_id
    assert paper_engine._resting_orders[order_id].queue_ahead == 10.0

    # Book updates: depth at 49,980 drops from 10.0 to 4.0 without any public trades!
    # Depth reduction = 6.0 BTC.
    # Expected Q_ahead reduction = 6.0 * phi_cancel (0.50) = 3.0 BTC.
    # New Q_ahead = 10.0 - 3.0 = 7.0 BTC.
    new_bids = [(49980.0, 4.0)]
    paper_engine.update_order_book(symbol, bids=new_bids, asks=asks)

    resting = paper_engine._resting_orders[order_id]
    assert math.isclose(resting.queue_ahead, 7.0, rel_tol=1e-5)


# ─── 8. Hyperliquid 1-Hour Perpetual Funding Accrual ───────────────────────────

def test_hourly_funding_accrual_long_and_short(paper_engine: PaperTradingAdapter):
    """Test 1h funding formula: Funding = - Position * OraclePrice * r_1h."""
    symbol = "BTC/USDC:USDC"
    oracle_px = 60000.0
    funding_rate_1h = 0.00015  # 0.015% per hour (positive: longs pay shorts)

    # 1. Open LONG position of 2.0 BTC
    paper_engine._update_position_ledger(symbol, "LONG", 2.0, 60000.0)

    # Apply 1h funding
    initial_cash = paper_engine._cash
    # Expected payment = - 2.0 * 60,000 * 0.00015 = - $18.00 (cash decreases)
    funding_pmt = paper_engine.apply_hourly_funding(
        symbol,
        oracle_price=oracle_px,
        funding_rate_1h=funding_rate_1h,
    )

    assert math.isclose(funding_pmt, -18.0, rel_tol=1e-5)
    assert math.isclose(paper_engine._cash, initial_cash - 18.0, rel_tol=1e-5)
    assert math.isclose(paper_engine._accrued_funding, -18.0, rel_tol=1e-5)
    assert len(paper_engine._funding_ledger) == 1
    assert paper_engine._funding_ledger[0]["funding_payment"] == -18.0

    # 2. Reverse position to SHORT of 2.0 BTC
    paper_engine._positions[symbol].side = "SHORT"
    funding_pmt_short = paper_engine.apply_hourly_funding(
        symbol,
        oracle_price=oracle_px,
        funding_rate_1h=funding_rate_1h,
    )
    # For SHORT, payment = - (-1.0) * 2.0 * 60,000 * 0.00015 = + $18.00 (cash increases)
    assert math.isclose(funding_pmt_short, 18.0, rel_tol=1e-5)
    assert math.isclose(paper_engine._accrued_funding, 0.0, abs_tol=1e-5)


# ─── 9. Isolated Scorecard & Summary ──────────────────────────────────────────

def test_isolated_scorecard_summary(paper_engine: PaperTradingAdapter):
    """Scorecard clearly differentiates alpha P&L from funding and fees."""
    symbol = "BTC/USDC:USDC"
    paper_engine._realized_pnl = 500.0
    paper_engine._accrued_funding = -25.0
    paper_engine._total_fees_paid = 15.0
    paper_engine._cash = 100_000.0 + 500.0 - 25.0 - 15.0

    summary_str = paper_engine.summary()

    assert "Paper Trading Summary (Scorecard v2)" in summary_str
    assert "Realized Alpha P&L: $500.00" in summary_str
    assert "Accrued Funding   : $-25.00" in summary_str
    assert "Total Fees Paid   : $15.00" in summary_str
    assert "$100,460.00" in summary_str  # Net cash
