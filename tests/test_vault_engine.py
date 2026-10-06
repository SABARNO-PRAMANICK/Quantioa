import pytest
from quantioa.risk.vault_engine import TwoTierVaultEngine, TradeOutcome


def test_vault_engine_initialization():
    vault = TwoTierVaultEngine(initial_capital=100_000.0, floor_ratio=0.85, sweep_fraction=0.40)
    assert vault.state.total_equity == 100_000.0
    assert vault.state.vault_floor == 85_000.0
    assert vault.state.core_vault == 85_000.0
    assert vault.state.active_capital == 15_000.0
    assert vault.state.base_active_capital == 15_000.0
    # Cushion is exactly 15,000 / 15,000 = 1.0 -> g(1.0) = 1.0 -> active_kelly = 0.25
    assert vault.calculate_active_kelly() == pytest.approx(0.25, abs=1e-3)


def test_vault_engine_profit_ratchet():
    vault = TwoTierVaultEngine(initial_capital=100_000.0, floor_ratio=0.85, sweep_fraction=0.40)
    
    # Trade 1: +$5,000 profit
    outcome = TradeOutcome(trade_id="T-1", realized_pnl=5_000.0, execution_fee=50.0, slippage_cost=50.0)
    # Net gain = 4,900
    # Swept = 4,900 * 0.40 = 1,960
    # New floor = 85,000 + 1,960 = 86,960
    state = vault.process_trade_close(outcome)
    assert state.total_equity == pytest.approx(104_900.0)
    assert state.vault_floor == pytest.approx(86_960.0)
    assert state.core_vault == pytest.approx(86_960.0)
    assert state.active_capital == pytest.approx(104_900.0 - 86_960.0)


def test_vault_engine_drawdown_floor_protection():
    vault = TwoTierVaultEngine(initial_capital=100_000.0, floor_ratio=0.85, sweep_fraction=0.40)
    
    # Large loss bringing equity near floor
    # Initial floor is 85,000. Loss of $14,000 leaves equity at 86,000 (cushion = 1,000)
    outcome = TradeOutcome(trade_id="T-2", realized_pnl=-14_000.0)
    state = vault.process_trade_close(outcome)
    assert state.total_equity == pytest.approx(86_000.0)
    assert state.vault_floor == pytest.approx(85_000.0)  # Floor did not decrease!
    
    # Active Kelly should be severely throttled near floor
    active_k = vault.calculate_active_kelly()
    assert active_k < 0.10  # Scaled down via tanh
    
    # Total breach down to or below floor shuts off trading
    outcome_breach = TradeOutcome(trade_id="T-3", realized_pnl=-2_000.0)
    vault.process_trade_close(outcome_breach)
    assert vault.calculate_active_kelly() == 0.0
