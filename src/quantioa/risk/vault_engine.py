"""
Two-Tier Vault Engine — High-Water Mark (HWM) Protected Treasury & Active Risk Capital.

Implements CPPI (Constant Proportion Portfolio Insurance) and TIPP
(Time-Invariant Protection Portfolio) mechanics for crypto perpetual trading.

Key Mechanisms:
1. Core Capital Vault (Shielded Treasury) V_C(t):
   Protected capital floor F_V(t) that is strictly monotonic non-decreasing.
2. Active Risk Capital ("House Money") V_A(t):
   Capital available for risk allocation: V_A(t) = max(0, E(t) - V_C(t)).
3. Asymmetric Profit Ratchet:
   Sweeps fraction alpha in [0.35, 0.50] of net realized profits permanently into F_V(t).
4. Active Kelly Scaling:
   De-leverages dynamically via hyperbolic tangent as equity approaches floor F_V(t).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
import logging

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TradeOutcome:
    """Outcome of a closed position for vault accounting."""

    trade_id: str
    realized_pnl: float
    execution_fee: float = 0.0
    slippage_cost: float = 0.0
    timestamp: float = 0.0

    @property
    def net_pnl(self) -> float:
        return self.realized_pnl - (self.execution_fee + self.slippage_cost)


@dataclass(frozen=True)
class VaultState:
    """Snapshot of two-tier capital state."""

    total_equity: float
    core_vault: float
    active_capital: float
    vault_floor: float
    peak_equity: float
    base_active_capital: float


class TwoTierVaultEngine:
    """Manages Core Protected Treasury vs Active Risk Capital.

    Attributes:
        alpha: Profit ratchet sweep fraction (default 0.40).
        f_star: Unadjusted base Kelly fraction (default 0.25).
        k: Steepness factor for tanh de-leveraging (default 3.0).
        floor_ratio: Baseline protection floor ratio gamma (default 0.85).
    """

    def __init__(
        self,
        initial_capital: float,
        floor_ratio: float = 0.85,
        sweep_fraction: float = 0.40,
        base_kelly: float = 0.25,
        steepness_k: float = 3.0,
    ) -> None:
        self.alpha = sweep_fraction
        self.f_star = base_kelly
        self.k = steepness_k
        self.initial_capital = initial_capital

        initial_floor = initial_capital * floor_ratio
        initial_active = max(0.0, initial_capital - initial_floor)

        self.state = VaultState(
            total_equity=initial_capital,
            core_vault=initial_floor,
            active_capital=initial_active,
            vault_floor=initial_floor,
            peak_equity=initial_capital,
            base_active_capital=initial_active,
        )
        logger.info(
            "TwoTierVaultEngine initialized: Initial=$%.2f, Floor=$%.2f (%.0f%%), Active=$%.2f",
            initial_capital, initial_floor, floor_ratio * 100, initial_active,
        )

    def sync_equity(self, current_equity: float) -> VaultState:
        """Tick-by-tick mark-to-market synchronization for unrealized equity."""
        new_peak = max(self.state.peak_equity, current_equity)
        # Floor is monotonic non-decreasing, core cannot drop below floor
        new_core = max(self.state.core_vault, self.state.vault_floor)
        new_active = max(0.0, current_equity - new_core)

        self.state = VaultState(
            total_equity=current_equity,
            core_vault=new_core,
            active_capital=new_active,
            vault_floor=self.state.vault_floor,
            peak_equity=new_peak,
            base_active_capital=self.state.base_active_capital,
        )
        return self.state

    def process_trade_close(self, outcome: TradeOutcome) -> VaultState:
        """Process closed trade, ratcheting realized profits into the vault floor."""
        net_gain = outcome.net_pnl
        new_equity = self.state.total_equity + net_gain
        new_peak = max(self.state.peak_equity, new_equity)

        new_floor = self.state.vault_floor
        if net_gain > 0:
            swept_amount = net_gain * self.alpha
            new_floor += swept_amount
            logger.info(
                "🔒 Profit Ratchet: Swept $%.2f (%.0f%% of $%.2f gain) into Vault Floor. New Floor: $%.2f",
                swept_amount, self.alpha * 100, net_gain, new_floor,
            )

        new_core = max(self.state.core_vault, new_floor)
        new_active = max(0.0, new_equity - new_core)

        self.state = VaultState(
            total_equity=new_equity,
            core_vault=new_core,
            active_capital=new_active,
            vault_floor=new_floor,
            peak_equity=new_peak,
            base_active_capital=self.state.base_active_capital,
        )
        return self.state

    def calculate_active_kelly(self) -> float:
        """Calculate dynamic active Kelly fraction based on cushion distance to floor."""
        cushion = self.state.total_equity - self.state.vault_floor
        if cushion <= 0 or self.state.base_active_capital <= 0:
            return 0.0

        x = cushion / self.state.base_active_capital
        g_x = 1.0 if x >= 1.0 else math.tanh(self.k * x)
        return max(0.0, self.f_star * g_x)

    @property
    def vault_floor_distance_pct(self) -> float:
        """Return percentage buffer above vault floor."""
        if self.state.total_equity <= 0:
            return 0.0
        return (self.state.total_equity - self.state.vault_floor) / self.state.total_equity * 100.0

    def calculate_cppi_max_exposure(
        self,
        cppi_multiplier: float = 3.5,
        max_leverage: float = 3.0,
    ) -> float:
        """Calculate maximum aggregate portfolio exposure via CPPI cushion formula.

        Formula: Max Exposure = min(m * Cushion, L_max * Equity)
        where Cushion = max(0, Equity - Vault_Floor).
        If Cushion <= 0, returns 0.0 (capital preservation freeze).
        """
        cushion = max(0.0, self.state.total_equity - self.state.vault_floor)
        if cushion <= 0.0 or self.state.total_equity <= 0.0:
            return 0.0

        cppi_exposure = cppi_multiplier * cushion
        leverage_cap = max_leverage * self.state.total_equity
        return min(cppi_exposure, leverage_cap)

