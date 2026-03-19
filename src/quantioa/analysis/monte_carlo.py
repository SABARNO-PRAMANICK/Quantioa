import numpy as np
import pandas as pd
from typing import List
from dataclasses import dataclass

from quantioa.models.types import TradeResult

@dataclass
class MonteCarloResult:
    simulations: int
    median_ending_equity: float
    var_95: float       # Value at Risk 95% (worst 5% equity vs starting)
    cvar_95: float      # Conditional VaR 95% (Expected Shortfall)
    probability_of_ruin: float # % of paths hitting zero
    probability_profit: float  # % of paths > initial capital
    max_drawdown_95th: float   # The 95th percentile worst Max DD

class MonteCarloSimulator:
    """
    Simulates thousands of alternative realities by resampling trade distributions.
    Provides probabilistic framing to point-estimate backtest results.
    """
    
    def __init__(self, num_simulations: int = 5000):
        self.num_simulations = num_simulations
        
    def run_simulation(self, trades: List[TradeResult], initial_capital: float) -> MonteCarloResult:
        """
        Runs a Monte Carlo simulation using sampling with replacement 
        from empirical trade P&L distributions.
        """
        if not trades:
            return MonteCarloResult(self.num_simulations, initial_capital, 0, 0, 0, 0, 0)
            
        trade_pnls = np.array([t.pnl for t in trades])
        num_trades = len(trade_pnls)
        
        # Dimensions: (num_simulations, num_trades)
        # Randomly sample trade returns with replacement
        simulated_paths = np.random.choice(trade_pnls, size=(self.num_simulations, num_trades), replace=True)
        
        # Calculate cumulative equity paths
        # Add initial capital as the starting column
        starting_equity = np.full((self.num_simulations, 1), initial_capital)
        equity_paths = starting_equity + np.cumsum(simulated_paths, axis=1)
        
        # Bound at zero (can't lose more than everything)
        equity_paths = np.maximum(equity_paths, 0.0)
        
        # Final Ending Equities
        ending_equities = equity_paths[:, -1]
        median_ending_equity = float(np.median(ending_equities))
        
        # Calculate VaR and CVaR at 95% confidence
        # Sort ending equities ascending (worst cases first)
        sorted_equities = np.sort(ending_equities)
        
        # The 5th percentile index
        var_idx = int(self.num_simulations * 0.05)
        var_95_equity = sorted_equities[var_idx]
        
        # VaR is typically expressed as the AMOUNT lost
        var_95 = initial_capital - var_95_equity
        
        # CVaR is the average of the worst 5%
        cvar_95_equity = np.mean(sorted_equities[:var_idx]) if var_idx > 0 else var_95_equity
        cvar_95 = initial_capital - cvar_95_equity
        
        # Probabilities
        ruined_paths = np.sum(ending_equities <= 0)
        prob_ruin = (ruined_paths / self.num_simulations) * 100
        
        profitable_paths = np.sum(ending_equities > initial_capital)
        prob_profit = (profitable_paths / self.num_simulations) * 100
        
        # Drawdowns per path
        rolling_maxes = np.maximum.accumulate(equity_paths, axis=1)
        drawdowns = (rolling_maxes - equity_paths) / np.maximum(rolling_maxes, 1e-8)
        max_drawdowns = np.max(drawdowns, axis=1)
        
        # The 95th percentile worst Max DD (i.e. top 5% highest numbers)
        max_drawdown_95th = float(np.percentile(max_drawdowns, 95)) * 100
        
        return MonteCarloResult(
            simulations=self.num_simulations,
            median_ending_equity=median_ending_equity,
            var_95=max(0, var_95),
            cvar_95=max(0, cvar_95),
            probability_of_ruin=float(prob_ruin),
            probability_profit=float(prob_profit),
            max_drawdown_95th=max_drawdown_95th
        )
