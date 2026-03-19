from dataclasses import dataclass, field
from datetime import datetime
from typing import List

from quantioa.models.types import TradeResult
from quantioa.backtest.metrics import QuantitativeMetrics


@dataclass
class BacktestReport:
    """Comprehensive Output of a single backtest run."""
    run_id: str
    strategy_id: str
    symbol: str
    start_time: datetime
    end_time: datetime
    
    # Engine Settings used
    initial_capital: float
    commission_model: str
    
    # Results
    metrics: QuantitativeMetrics
    trades: List[TradeResult] = field(default_factory=list)
    
    # Equity curve snapshot (datetime: float)
    equity_curve: dict[datetime, float] = field(default_factory=dict)
    
    # Cycle attribution
    regime_performance: dict[str, float] = field(default_factory=dict) # e.g. {"MARKUP": 12.5, "DISTRIBUTION": -3.2}

    def to_json(self) -> dict:
        return {
            "run_id": self.run_id,
            "strategy_id": self.strategy_id,
            "symbol": self.symbol,
            "start_time": self.start_time.isoformat(),
            "end_time": self.end_time.isoformat(),
            "metrics": {
                "sharpe": self.metrics.sharpe_ratio,
                "sortino": self.metrics.sortino_ratio,
                "mdd_pct": self.metrics.max_drawdown_pct,
                "win_rate": self.metrics.win_rate_pct,
                "profit_factor": self.metrics.profit_factor,
                "cagr": self.metrics.cagr,
                "total_return": self.metrics.total_return_pct,
                "total_trades": self.metrics.total_trades
            },
            "regime_performance": self.regime_performance
        }
