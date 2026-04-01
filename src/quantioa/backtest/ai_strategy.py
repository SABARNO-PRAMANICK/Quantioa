import logging
import asyncio
from quantioa.backtest.strategy_config import StrategyConfig
from quantioa.backtest.strategy_factory import StrategyBase
from quantioa.engine.event_types import MarketEvent
from quantioa.engine.signal_generator import SignalOutput
from quantioa.models.enums import TradeSide
from quantioa.models.types import DeepDiveTask
from quantioa.engine.worker_agent import execute_deep_dive
from quantioa.portfolio.manager import PortfolioManager

logger = logging.getLogger(__name__)

class AISignalStrategy(StrategyBase):
    def __init__(self, config: StrategyConfig, redis_url: str = None, user_id: str = "backtest_user"):
        super().__init__(config)
        self.redis_url = redis_url
        self.user_id = user_id
        self.pm = PortfolioManager()
        self.params = config.entry_logic.params
        self.min_confidence = self.params.get("min_confidence", 0.5)

    async def on_tick(self, tick: MarketEvent, indicators: dict) -> SignalOutput:
        task = DeepDiveTask(
            symbol=tick.symbol,
            source="backtest",
            priority=1
        )
        
        try:
            import redis.asyncio as aioredis
            redis_client = aioredis.from_url(self.redis_url) if self.redis_url else None
            
            # 1. Run worker agent deep dive
            proposal = await execute_deep_dive(
                task=task,
                worker_id=0,
                redis_client=redis_client,
                memory=None,
                user_id=self.user_id
            )
            
            if redis_client:
                await redis_client.aclose()
                
            if not proposal or proposal.action not in ("BUY", "SELL"):
                return SignalOutput(signal="HOLD", confidence=0.0, strength=0.0, reasoning="No AI conviction or HOLD")
            
            if proposal.confidence < self.min_confidence:
                return SignalOutput(signal="HOLD", confidence=proposal.confidence, strength=0.0, reasoning="Sub-threshold confidence")
                
            # 2. Use PortfolioManager as final LLM conviction filter
            pm_result = await self.pm.evaluate_proposal(proposal, portfolio_state={"total_equity": 100_000, "broker_positions": []})
            
            if pm_result["approved"]:
                signal_side = TradeSide.LONG if proposal.action == "BUY" else TradeSide.SHORT
                return SignalOutput(
                    signal=signal_side,
                    confidence=proposal.confidence,
                    strength=0.8,
                    reasoning=pm_result["reason"]
                )
            else:
                return SignalOutput(
                    signal="HOLD", 
                    confidence=0.0, 
                    strength=0.0, 
                    reasoning=f"PM Rejected: {pm_result['reason']}"
                )
                
        except Exception as e:
            logger.error(f"AISignalStrategy error: {e}")
            return SignalOutput(signal="HOLD", confidence=0.0, strength=0.0, reasoning="Error executing AI deep dive")
