from dataclasses import dataclass
from datetime import datetime, timedelta
import logging

from quantioa.backtest.runner import BacktestRunner
from quantioa.backtest.report import BacktestReport
from quantioa.engine.data_source import DataSource

logger = logging.getLogger(__name__)

@dataclass
class WindowResult:
    is_report: BacktestReport  # In-Sample results
    oos_report: BacktestReport # Out-of-Sample results
    performance_decay_ratio: float # (OOS Sharpe / IS Sharpe)


class WalkForwardValidator:
    """
    Prevents Optimization Bias (Curve Fitting) by running In-Sample (IS)
    optimization windows and sliding an Out-Of-Sample (OOS) validation window.
    """
    
    def __init__(
        self, 
        runner: BacktestRunner,
        window_size_days: int = 180, 
        oos_size_days: int = 30
    ):
        self.runner = runner
        self.window_size_days = window_size_days
        self.oos_size_days = oos_size_days
        
    async def validate(
        self, 
        data_source_factory, 
        strategy_configs: list[dict],
        start_date: datetime,
        end_date: datetime
    ) -> list[WindowResult]:
        """
        Executes Sliding Window Walk-Forward Analysis.
        For each step:
        1. Find best param set on IS window.
        2. Run best param set on OOS window.
        3. Check performance decay ratio.
        """
        results = []
        current_date = start_date
        
        while current_date + timedelta(days=self.window_size_days + self.oos_size_days) <= end_date:
            is_start = current_date
            is_end = is_start + timedelta(days=self.window_size_days)
            oos_start = is_end
            oos_end = oos_start + timedelta(days=self.oos_size_days)
            
            logger.info(f"--- Walk-Forward Step ---")
            logger.info(f"IS Window:  {is_start.date()} to {is_end.date()}")
            logger.info(f"OOS Window: {oos_start.date()} to {oos_end.date()}")
            
            # Step 1: Optimize on In-Sample (IS)
            best_sharpe = -float('inf')
            best_config = None
            best_is_report = None
            
            # Note: data_source_factory is a callable returning a fresh DataSource for the date range
            for config in strategy_configs:
                is_source = data_source_factory(is_start, is_end)
                report = await self.runner.run(is_source, config)
                
                if report.metrics.sharpe_ratio > best_sharpe:
                    best_sharpe = report.metrics.sharpe_ratio
                    best_config = config
                    best_is_report = report
                    
            if not best_config or not best_is_report:
                logger.warning("No profitable configurations found in IS.")
                current_date += timedelta(days=self.oos_size_days) # Slide forward
                continue
                
            # Step 2: Validate the locked parameters on Out-of-Sample (OOS)
            oos_source = data_source_factory(oos_start, oos_end)
            oos_report = await self.runner.run(oos_source, best_config)
            
            # Step 3: Calculate Overfitting / Performance Decay
            is_metric = best_is_report.metrics.sharpe_ratio
            oos_metric = oos_report.metrics.sharpe_ratio
            
            decay_ratio = 0.0
            if is_metric > 0:
                decay_ratio = oos_metric / is_metric
                
            if decay_ratio < 0.5:
                logger.warning(f"SEVERE OVERFITTING DETECTED: Decay Ratio {decay_ratio:.2f}")
            else:
                logger.info(f"Robustness Validated: Decay Ratio {decay_ratio:.2f}")
                
            results.append(WindowResult(
                is_report=best_is_report,
                oos_report=oos_report,
                performance_decay_ratio=decay_ratio
            ))
            
            # Slide window forward by OOS length
            current_date += timedelta(days=self.oos_size_days)
            
        return results
