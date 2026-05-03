import asyncio
import uuid
import pandas as pd
from datetime import datetime
from typing import Dict, Any

from quantioa.engine.trading_loop import TradingLoop
from quantioa.engine.data_source import DataSource
from quantioa.backtest.friction_model import FrictionModel, CommissionModel
from quantioa.backtest.metrics import MetricsCalculator
from quantioa.backtest.report import BacktestReport

import logging
logger = logging.getLogger(__name__)

class BacktestRunner:
    """
    Orchestrates the TradingLoop to process historical data asynchronously.
    """
    def __init__(self, broker_adapter, capital: float = 100_000.0, commission_model: CommissionModel = CommissionModel.INDIA_EQUITY):
        self.broker = broker_adapter
        self.capital = capital
        self.friction_model = FrictionModel(commission_model)
        self.metrics_calculator = MetricsCalculator()

    async def run(self, source: DataSource, strategy_config: Dict[str, Any], redis_url: str = None, user_id: str = "backtest_user", sentiment_preseed: Dict[str, Any] | None = None) -> BacktestReport:
        """
        Executes a full backtest against the provided DataSource.
        
        Args:
            source: Historical data source providing MarketEvents.
            strategy_config: Strategy configuration dict.
            redis_url: Optional Redis URL for AI strategy.
            user_id: User ID for AI strategy.
            sentiment_preseed: Optional dict with pre-seeded sentiment data
                               for the backtest period. If provided, stores
                               in the TradingLoop's SentimentCache so the
                               SentimentReader returns period-appropriate data
                               instead of neutral fallback. Expected keys:
                               score, confidence, summary, headlines, factors,
                               risks, catalysts.
        """
        symbol = strategy_config.get("symbol", "UNKNOWN")
        strategy_id = strategy_config.get("strategy_id", "DEFAULT")
        
        logger.info(f"Initializing Backtest {strategy_id} for {symbol} with ₹{self.capital}")

        # Instantiate unified Event-Driven Engine
        from quantioa.backtest.strategy_config import StrategyConfig
        from quantioa.backtest.strategy_factory import StrategyFactory
        
        config_model = StrategyConfig(**strategy_config)
        strategy = StrategyFactory.create(
            config_model,
            redis_url=redis_url,
            user_id=user_id
        )

        loop = TradingLoop(
            broker=self.broker,
            capital=self.capital,
            symbol=symbol,
            trade_quantity=strategy_config.get("trade_qty", 1),
            strategy=strategy
        )

        # ── Pre-seed sentiment for historical backtesting ──────────────────
        # Injects period-appropriate sentiment into the TradingLoop's cache
        # so the SentimentReader returns contextually correct data instead
        # of defaulting to neutral (score=0.0, available=False).
        if sentiment_preseed:
            await loop.sentiment_cache.connect()
            await loop.sentiment_cache.store(symbol, {
                **sentiment_preseed,
                "source": "backtest_preseed",
                "mode": "historical",
            })
            logger.info(
                "📰 Pre-seeded sentiment: score=%.2f, confidence=%.2f",
                sentiment_preseed.get("score", 0),
                sentiment_preseed.get("confidence", 0),
            )

        # Track equity curve over time
        equity_curve: Dict[datetime, float] = {}

        # The loop process all ticks using the Strategy Engine / Portfolio Manager / Risk Framework
        async for event in source.get_events():
            # Inject friction before tick reaches engine (or adjust fills post-signal)
            # For strict event-driven parity, friction is applied inside the PaperAdapter/BrokerAdapter on fill simulation.
            # But the loop handles everything tick-by-tick identically to live.
            result = await loop.process_tick(event)
            
            # Record Equity (Capital + Unrealized PNL)
            current_equity = loop.risk.current_equity
            equity_curve[datetime.fromtimestamp(event.timestamp)] = current_equity

        logger.info("Tick consumption completed. Processing metrics.")
        
        # Build pandas Series for metrics calculation
        idx = pd.to_datetime(list(equity_curve.keys()))
        s_equity = pd.Series(list(equity_curve.values()), index=idx)
        
        # Re-sample to Daily if data is tick/minute, specifically for Sharpe/Volatility
        if len(s_equity) > 0:
            s_daily_equity = s_equity.resample('D').last().ffill()
        else:
            s_daily_equity = s_equity
            
        # Extract trade results directly from the RiskFramework or Kelly engine
        trades = list(loop.kelly._trades)
        
        # Calculate full Metrics scorecard
        metrics = self.metrics_calculator.compute(trades, s_daily_equity)

        run_id = f"BT-{uuid.uuid4().hex[:8]}"
        report = BacktestReport(
            run_id=run_id,
            strategy_id=strategy_id,
            symbol=symbol,
            start_time=idx[0] if len(idx) > 0 else datetime.now(),
            end_time=idx[-1] if len(idx) > 0 else datetime.now(),
            initial_capital=self.capital,
            commission_model=self.friction_model.commission_model.value,
            metrics=metrics,
            trades=trades,
            equity_curve=equity_curve
        )
        
        logger.info(f"Backtest {run_id} completed. Sharpe: {metrics.sharpe_ratio:.2f}, CAGR: {metrics.cagr:.1f}%")
        return report
