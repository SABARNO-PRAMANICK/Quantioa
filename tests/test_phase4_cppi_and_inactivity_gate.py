"""
Comprehensive Test Suite for Phase 4: CPPI Vault Floor & Inactivity Gate.

Covers:
1. TwoTierVaultEngine CPPI Cushion Exposure Cap:
   - Max Exposure = min(m * Cushion, L_max * Equity).
   - Cushion bounds vs Leverage cap bounds.
   - Floor breach hard stop (Max Exposure = 0).
   - Profit ratchet floor updates adjusting CPPI headroom.
2. Low-Volatility Regime Inactivity Gate (ADX < 20, ATR rank < 30%):
   - Instant closure upon entering chop regime.
   - 6-hour hysteresis recovery timer (21,600s).
   - Reset of recovery timer upon re-entering chop mid-recovery.
   - Successful unlocking after 6 continuous hours of non-chop regime.
3. Strategy Integration:
   - Suppression of new entry signals to HOLD during chop.
   - Preservation of existing position exit signals (invalidation, stop-loss).
"""

import time
import pytest

from quantioa.risk.vault_engine import TwoTierVaultEngine, TradeOutcome
from quantioa.risk.inactivity_gate import InactivityGate, GateStatus
from quantioa.engine.strategy import AITradingStrategy
from quantioa.engine.advisory import AdvisoryCache, AdvisoryState, DegradationLevel
from quantioa.models.types import Tick, Position
from quantioa.models.enums import TradeSide


# ─── 1. CPPI Cushion Exposure Cap Tests ────────────────────────────────────────

def test_cppi_cushion_exposure_cushion_constrained():
    """When cushion is small, m * Cushion constraint is binding."""
    # Equity = $100,000, Floor = $90,000 -> Cushion = $10,000
    # m = 3.5 -> m * Cushion = $35,000
    # L_max = 3.0 -> L_max * Equity = $300,000
    # Expected Max Exposure = min(35000, 300000) = $35,000
    vault = TwoTierVaultEngine(initial_capital=100_000.0, floor_ratio=0.90)
    max_exposure = vault.calculate_cppi_max_exposure(cppi_multiplier=3.5, max_leverage=3.0)
    assert max_exposure == pytest.approx(35_000.0)


def test_cppi_cushion_exposure_leverage_constrained():
    """When cushion is large, L_max * Equity constraint is binding."""
    # Equity = $100,000, Floor = $50,000 -> Cushion = $50,000
    # m = 3.5 -> m * Cushion = $175,000
    # L_max = 1.5 -> L_max * Equity = $150,000
    # Expected Max Exposure = min(175000, 150000) = $150,000
    vault = TwoTierVaultEngine(initial_capital=100_000.0, floor_ratio=0.50)
    max_exposure = vault.calculate_cppi_max_exposure(cppi_multiplier=3.5, max_leverage=1.5)
    assert max_exposure == pytest.approx(150_000.0)


def test_cppi_cushion_floor_breach_zero_exposure():
    """When equity drops to or below vault floor, Max Exposure drops to 0 (hard stop)."""
    vault = TwoTierVaultEngine(initial_capital=100_000.0, floor_ratio=0.85)
    # Floor is 85,000. Loss of $16,000 leaves equity at 84,000 (breached by 1,000)
    outcome = TradeOutcome(trade_id="LOSS-1", realized_pnl=-16_000.0)
    vault.process_trade_close(outcome)

    assert vault.state.total_equity == 84_000.0
    assert vault.state.vault_floor == 85_000.0
    max_exposure = vault.calculate_cppi_max_exposure(cppi_multiplier=3.5, max_leverage=3.0)
    assert max_exposure == 0.0


def test_cppi_exposure_adjusts_with_profit_ratchet():
    """Profits swept into the vault floor raise the floor while expanding cushion."""
    vault = TwoTierVaultEngine(initial_capital=100_000.0, floor_ratio=0.85, sweep_fraction=0.50)
    # Floor = 85,000, Cushion = 15,000
    # Trade profit = +$20,000
    # Swept = 10,000 -> New Floor = 95,000, New Equity = 120,000 -> New Cushion = 25,000
    outcome = TradeOutcome(trade_id="WIN-1", realized_pnl=20_000.0)
    vault.process_trade_close(outcome)

    assert vault.state.vault_floor == 95_000.0
    assert vault.state.total_equity == 120_000.0
    # m = 3.0 -> m * 25,000 = 75,000 vs L_max * 120,000 = 360,000
    max_exposure = vault.calculate_cppi_max_exposure(cppi_multiplier=3.0, max_leverage=3.0)
    assert max_exposure == pytest.approx(75_000.0)


# ─── 2. Inactivity Gate & 6-Hour Hysteresis Tests ──────────────────────────────

def test_inactivity_gate_healthy_market():
    """Healthy market (high ADX and ATR rank) permits entries immediately."""
    gate = InactivityGate(adx_threshold=20.0, atr_rank_threshold=30.0)
    status = gate.evaluate(adx=28.5, atr_rank=55.0, timestamp=1000.0)

    assert status.is_entry_allowed is True
    assert status.is_chop is False
    assert status.recovery_seconds_remaining == 0.0


def test_inactivity_gate_instant_closure_on_chop():
    """Chop regime (ADX < 20 AND ATR rank < 30%) instantly freezes entries."""
    gate = InactivityGate(adx_threshold=20.0, atr_rank_threshold=30.0)
    # ADX = 16.0 < 20, ATR rank = 22% < 30% -> Chop!
    status = gate.evaluate(adx=16.0, atr_rank=22.0, timestamp=1000.0)

    assert status.is_entry_allowed is False
    assert status.is_chop is True
    assert gate.is_entry_allowed() is False
    assert "Entries frozen" in status.reason


def test_inactivity_gate_6_hour_hysteresis_lifecycle():
    """Test 6-hour hysteresis: recovery window, interruption reset, and completion."""
    gate = InactivityGate(
        adx_threshold=20.0,
        atr_rank_threshold=30.0,
        hysteresis_seconds=21600.0,  # 6 hours
    )

    t0 = 100_000.0
    # 1. Chop detected at t0 -> Gate closes
    status_0 = gate.evaluate(adx=15.0, atr_rank=18.0, timestamp=t0)
    assert status_0.is_entry_allowed is False

    # 2. Market conditions improve at t0 + 1 hour (3600s) -> Recovery clock starts
    t1 = t0 + 3600.0
    status_1 = gate.evaluate(adx=25.0, atr_rank=50.0, timestamp=t1)
    assert status_1.is_entry_allowed is False  # Still locked!
    assert status_1.recovery_seconds_remaining == pytest.approx(21600.0, abs=1.0)

    # 3. 3 hours later (t1 + 10800s = 3 hours elapsed out of 6) -> Still in recovery
    t2 = t1 + 10800.0
    status_2 = gate.evaluate(adx=24.0, atr_rank=48.0, timestamp=t2)
    assert status_2.is_entry_allowed is False
    assert status_2.recovery_seconds_remaining == pytest.approx(10800.0, abs=1.0)

    # 4. Chop returns at t2 + 1800s! -> Immediate reset of recovery clock
    t3 = t2 + 1800.0
    status_3 = gate.evaluate(adx=17.0, atr_rank=20.0, timestamp=t3)
    assert status_3.is_entry_allowed is False
    assert status_3.is_chop is True
    assert gate._recovery_start_time is None

    # 5. Market improves again at t3 + 3600s -> New recovery clock starts from 0
    t4 = t3 + 3600.0
    status_4 = gate.evaluate(adx=30.0, atr_rank=65.0, timestamp=t4)
    assert status_4.is_entry_allowed is False
    assert status_4.recovery_seconds_remaining == pytest.approx(21600.0, abs=1.0)

    # 6. Exactly 6 hours (21600s) pass with continuous healthy conditions -> Gate unlocks!
    t5 = t4 + 21600.0
    status_5 = gate.evaluate(adx=32.0, atr_rank=70.0, timestamp=t5)
    assert status_5.is_entry_allowed is True
    assert status_5.recovery_seconds_remaining == 0.0
    assert gate.is_entry_allowed() is True


# ─── 3. Strategy Integration Tests ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_strategy_inactivity_gate_blocks_new_entry():
    """When inactivity gate is active, new BUY/SELL entry signals are suppressed to HOLD."""
    advisory_cache = AdvisoryCache()
    # Cache a fresh LONG_ONLY advisory
    adv = AdvisoryState(
        symbol="BTC/USDC:USDC",
        bias="LONG_ONLY",
        confidence=0.88,
        invalidation_price=60000.0,
        sentiment_score=0.75,
        timestamp=time.time(),
    )
    await advisory_cache.set_advisory(adv)

    gate = InactivityGate()
    # Force gate into chop
    gate.evaluate(adx=14.0, atr_rank=15.0, timestamp=100.0)

    strategy = AITradingStrategy(
        symbol="BTC/USDC:USDC",
        advisory_cache=advisory_cache,
        decoupled_mode=True,
        inactivity_gate=gate,
    )

    tick = Tick(
        timestamp=100.0,
        symbol="BTC/USDC:USDC",
        open=65000.0,
        high=65100.0,
        low=64950.0,
        close=65050.0,
        volume=100.0,
    )
    # Local indicators would normally trigger BUY for LONG_ONLY bias (RSI 55 < 70, EMA9 > EMA21)
    indicators = {
        "rsi": 55.0,
        "ema_9": 65100.0,
        "ema_21": 65000.0,
        "macd_hist": 10.0,
        "adx": 14.0,       # Chop
        "atr_rank": 15.0,  # Chop
    }

    # Position is None (Flat) -> Trying to enter
    decision = await strategy.on_tick(tick, indicators, position=None)

    assert decision["signal"] == "HOLD"
    assert "Inactivity Gate Active" in decision["reasoning"]


@pytest.mark.asyncio
async def test_strategy_inactivity_gate_allows_position_exit():
    """Existing open positions are allowed to exit/stop out even if inactivity gate is active."""
    advisory_cache = AdvisoryCache()
    adv = AdvisoryState(
        symbol="BTC/USDC:USDC",
        bias="LONG_ONLY",
        confidence=0.85,
        invalidation_price=64000.0,
        sentiment_score=0.70,
        timestamp=time.time(),
    )
    await advisory_cache.set_advisory(adv)

    gate = InactivityGate()
    gate.evaluate(adx=14.0, atr_rank=15.0, timestamp=100.0)

    strategy = AITradingStrategy(
        symbol="BTC/USDC:USDC",
        advisory_cache=advisory_cache,
        decoupled_mode=True,
        inactivity_gate=gate,
    )

    # Tick breaches invalidation price: close 63,900 <= 64,000
    tick = Tick(
        timestamp=100.0,
        symbol="BTC/USDC:USDC",
        open=64100.0,
        high=64200.0,
        low=63800.0,
        close=63900.0,
        volume=100.0,
    )
    indicators = {"rsi": 30.0, "adx": 14.0, "atr_rank": 15.0}

    # Active LONG position
    active_pos = Position(
        id="P-1",
        symbol="BTC/USDC:USDC",
        side=TradeSide.LONG,
        quantity=1,
        entry_price=65000.0,
    )

    decision = await strategy.on_tick(tick, indicators, position=active_pos)

    # Invalidation exit MUST NOT be blocked by inactivity gate!
    assert decision["signal"] == "SELL"
    assert "invalidation level breached" in decision["reasoning"]
