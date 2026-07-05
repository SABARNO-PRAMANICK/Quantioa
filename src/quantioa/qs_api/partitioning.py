from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CapitalState:
    """Represents the partitioned state of the total portfolio wealth."""

    principal_core: float
    active_cushion: float
    total_wealth: float
    locked_profit_fraction: float


class MultiAgentCapitalPartitioner:
    """
    Module 1: Multi-Agent Capital Partitioning (PGA & PEA)

    Instantiates two conceptual agents:
    - Principal Guardian Agent (PGA): Controls the Principal Preservation Core ($P_t$) and holds veto power.
    - Profit Explorer Agent (PEA): Manages the Active Profit Cushion ($C_t$) to trade aggressively.
    """

    def __init__(self, initial_capital: float = 100000.0, locked_profit_fraction: float = 0.5):
        """
        Args:
            initial_capital: The base capital that must be strictly preserved.
            locked_profit_fraction: The percentage of accrued profit that is locked into the principal core.
        """
        self.initial_capital = initial_capital
        self.locked_profit_fraction = locked_profit_fraction

    def get_state(self, current_total_capital: float) -> CapitalState:
        """
        Dynamically partitions the capital into the PGA core and PEA cushion.
        """
        total_profit = max(0.0, current_total_capital - self.initial_capital)
        active_cushion = total_profit * (1.0 - self.locked_profit_fraction)

        return CapitalState(
            principal_core=self.initial_capital + (total_profit * self.locked_profit_fraction),
            active_cushion=active_cushion,
            total_wealth=current_total_capital,
            locked_profit_fraction=self.locked_profit_fraction,
        )
