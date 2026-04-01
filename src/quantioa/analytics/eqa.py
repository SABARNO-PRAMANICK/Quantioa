import time
import pandas as pd
import numpy as np
from dataclasses import dataclass
from typing import List

from quantioa.models.types import ExecutionMetrics

@dataclass
class EQAReport:
    total_orders: int
    avg_latency_ms: float
    p99_latency_ms: float
    
    total_slippage_bps: float
    avg_slippage_bps: float
    max_slippage_bps: float
    
    # VWAP/TWAP Benchmarking vs Arrival Price
    execution_shortfall_total: float # PNL difference vs benchmark
    
    # Time block analysis (e.g. morning volatility vs afternoon lull)
    volatility_friction_correlation: float


class ExecutionQualityAnalyzer:
    """
    Latency Benchmarking and Execution Quality Analysis (EQA).
    A core component for High-Frequency / Algorithmic auditing.
    """
    
    def __init__(self):
        self.metrics_history: List[ExecutionMetrics] = []
        
    def record_execution(self, metric: ExecutionMetrics):
        self.metrics_history.append(metric)
        
    def generate_eqa_report(self) -> EQAReport:
        if not self.metrics_history:
            return EQAReport(0, 0, 0, 0, 0, 0, 0, 0)
            
        latencies = np.array([m.broker_latency_ms for m in self.metrics_history])
        slippages = np.array([m.actual_slippage_bps for m in self.metrics_history])
        
        # Latency calculations
        avg_latency = float(np.mean(latencies))
        p99_latency = float(np.percentile(latencies, 99))
        
        # Slippage calculations
        total_slippage = float(np.sum(slippages))
        avg_slippage = float(np.mean(slippages))
        max_slippage = float(np.max(slippages))
        
        # Simplistic Execution Shortfall (Implementation Shortfall = actual vs paper)
        # Assuming predicted_slippage_bps was our alpha's theoretical friction limit
        predicted = np.array([m.predicted_slippage_bps for m in self.metrics_history])
        shortfall = float(np.sum(slippages - predicted))
        
        # Compute volatility-friction correlation from the data
        if len(self.metrics_history) >= 10:
            volatility_proxy = np.array([m.predicted_slippage_bps for m in self.metrics_history])
            if np.std(slippages) > 0 and np.std(volatility_proxy) > 0:
                volatility_friction_corr = float(np.corrcoef(slippages, volatility_proxy)[0, 1])
            else:
                volatility_friction_corr = 0.0
        else:
            volatility_friction_corr = 0.0  # Insufficient data for correlation
        
        return EQAReport(
            total_orders=len(self.metrics_history),
            avg_latency_ms=avg_latency,
            p99_latency_ms=p99_latency,
            total_slippage_bps=total_slippage,
            avg_slippage_bps=avg_slippage,
            max_slippage_bps=max_slippage,
            execution_shortfall_total=shortfall,
            volatility_friction_correlation=volatility_friction_corr
        )
