import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import List

from quantioa.models.types import TradeResult


@dataclass
class QuantitativeMetrics:
    """Institutional Grade Performance Metrics Scorecard."""
    
    # Return Metrics
    cagr: float = 0.0                   # Compound Annual Growth Rate
    total_return_pct: float = 0.0
    alpha_jensen: float = 0.0
    beta: float = 0.0
    
    # Risk Metrics
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    max_drawdown_pct: float = 0.0
    calmar_ratio: float = 0.0
    risk_of_ruin_pct: float = 0.0
    
    # Trade Metrics
    win_rate_pct: float = 0.0
    profit_factor: float = 0.0
    expectancy: float = 0.0
    avg_win_loss_ratio: float = 0.0
    total_trades: int = 0
    max_consecutive_losses: int = 0


class MetricsCalculator:
    """
    Computes Sharpe, Sortino, MDD, Profit Factor, Alpha, Beta, etc.
    """
    
    def __init__(self, risk_free_rate_pct: float = 6.5):
        # Default RFR based on 91-day Indian T-Bill
        self.risk_free_rate = risk_free_rate_pct / 100.0
        
    def compute(self, trades: List[TradeResult], equity_curve: pd.Series, benchmark_returns: pd.Series | None = None) -> QuantitativeMetrics:
        """
        Compute full metrics suite given trade history and daily/tick equity curve.
        equity_curve index must be datetime.
        """
        metrics = QuantitativeMetrics()
        metrics.total_trades = len(trades)
        
        if metrics.total_trades == 0 or len(equity_curve) < 2:
            return metrics
            
        # 1. Trade Metrics
        winning_trades = [t for t in trades if t.is_winner]
        losing_trades = [t for t in trades if not t.is_winner]
        
        gross_profit = sum(t.pnl for t in winning_trades)
        gross_loss = abs(sum(t.pnl for t in losing_trades))
        
        metrics.win_rate_pct = len(winning_trades) / metrics.total_trades * 100
        metrics.profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else float('inf')
        
        avg_win = np.mean([t.pnl for t in winning_trades]) if winning_trades else 0
        avg_loss = abs(np.mean([t.pnl for t in losing_trades])) if losing_trades else 0
        metrics.avg_win_loss_ratio = (avg_win / avg_loss) if avg_loss > 0 else float('inf')
        
        metrics.expectancy = (metrics.win_rate_pct/100 * avg_win) - ((1 - metrics.win_rate_pct/100) * avg_loss)
        
        # Consecutive Losers
        max_losers = 0
        current_losers = 0
        for t in trades:
            if not t.is_winner:
                current_losers += 1
                max_losers = max(max_losers, current_losers)
            else:
                current_losers = 0
        metrics.max_consecutive_losses = max_losers
        
        # 2. Risk Metrics (from Equity Curve)
        # Assuming equity_curve is daily for standard Sharpe calculation
        daily_returns = equity_curve.pct_change().dropna()
        if len(daily_returns) == 0:
            return metrics
            
        annual_factor = 252 # trading days
        
        annualized_return = (daily_returns.mean() * annual_factor)
        annualized_vol = (daily_returns.std() * np.sqrt(annual_factor))
        
        metrics.total_return_pct = ((equity_curve.iloc[-1] / equity_curve.iloc[0]) - 1) * 100
        metrics.cagr = annualized_return * 100
        
        # Sharpe = (Rp - Rf) / Vol
        if annualized_vol > 0:
            metrics.sharpe_ratio = (annualized_return - self.risk_free_rate) / annualized_vol
        
        # Sortino = (Rp - Rf) / DownsideVol
        downside_returns = daily_returns[daily_returns < 0]
        if len(downside_returns) > 0:
            downside_vol = (downside_returns.std() * np.sqrt(annual_factor))
            if downside_vol > 0:
                metrics.sortino_ratio = (annualized_return - self.risk_free_rate) / downside_vol
                
        # Drawdown
        rolling_max = equity_curve.cummax()
        drawdown = equity_curve / rolling_max - 1.0
        metrics.max_drawdown_pct = abs(drawdown.min()) * 100
        
        # Calmar = CAGR / MaxDD
        if metrics.max_drawdown_pct > 0:
            metrics.calmar_ratio = metrics.cagr / metrics.max_drawdown_pct
            
        # Risk of Ruin
        equity = equity_curve.iloc[0]
        edge = (metrics.win_rate_pct / 100.0) - (0.5)
        if edge > 0:
            # Assuming discrete fixed risk units for simplified formula: P = ((1-e)/(1+e))^units
            # Very rough heuristic if strict risk management rules are known
            risk_per_trade = 0.01 # 1% default assumption
            units = equity / (equity * risk_per_trade)
            prob = ((1 - edge) / (1 + edge)) ** units
            metrics.risk_of_ruin_pct = prob * 100
        else:
            metrics.risk_of_ruin_pct = 100.0
            
        # 3. Alpha / Beta
        if benchmark_returns is not None and len(benchmark_returns) == len(daily_returns):
            cov_matrix = np.cov(daily_returns, benchmark_returns)
            var_bench = np.var(benchmark_returns)
            
            if var_bench > 0:
                metrics.beta = cov_matrix[0, 1] / var_bench
                bench_annual_return = benchmark_returns.mean() * annual_factor
                # Alpha (Jensen's) = Rp - [Rf + Beta * (Rm - Rf)]
                metrics.alpha_jensen = annualized_return - (self.risk_free_rate + metrics.beta * (bench_annual_return - self.risk_free_rate))
                
        return metrics
