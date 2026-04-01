
from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import suppress
from contextlib import asynccontextmanager
import time

import uuid
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel
import uvicorn
from aiokafka import AIOKafkaConsumer
import httpx

from quantioa.api.security import get_current_user
from quantioa.db.engine import get_db
from quantioa.db.crud import AuditTrailRepo

from quantioa.config import settings
from quantioa.engine.swarm_orchestrator import SwarmOrchestrator
from quantioa.engine.strategy import AITradingStrategy
from quantioa.indicators.suite import StreamingIndicatorSuite
from quantioa.models.enums import TradeSide
from quantioa.models.types import Tick, Position, Order, TradeProposal
from quantioa.services.sentiment.cache import SentimentCache
from quantioa.services.data.upstox_ws import UpstoxWebSocketClient
from quantioa.portfolio.manager import PortfolioManager

logger = logging.getLogger(__name__)

# --- Global State ---
strategies: dict[str, AITradingStrategy] = {}
indicator_suites: dict[str, StreamingIndicatorSuite] = {}
kafka_consumer: AIOKafkaConsumer | None = None
sentiment_cache: SentimentCache = SentimentCache()
portfolio_manager: PortfolioManager = PortfolioManager()

# Simulated state for position tracking
current_positions: dict[str, float] = {}
available_capital: float = 100_000.0
swarm_ws_client: UpstoxWebSocketClient | None = None
swarm_orchestrator: SwarmOrchestrator | None = None
swarm_orchestrator_task: asyncio.Task | None = None
swarm_ws_task: asyncio.Task | None = None


async def _swarm_broker_executor(proposal: TradeProposal) -> bool:
    """Execute a swarm proposal via existing broker execution path."""
    capital_per_trade = float(os.environ.get("SWARM_CAPITAL_PER_TRADE", "10000"))
    try:
        await _execute_trade(
            symbol=proposal.symbol,
            side=proposal.action,
            capital_allocation=capital_per_trade,
            current_price=proposal.entry_price,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("Swarm broker executor failed for %s: %s", proposal.symbol, exc)
        return False

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and Shutdown logic."""
    global kafka_consumer, swarm_ws_client, swarm_orchestrator
    global swarm_orchestrator_task, swarm_ws_task
    
    # 1. Connect to Sentiment Cache
    await sentiment_cache.connect()
    
    # 2. Initialize Strategies (Example: NIFTY50)
    # in a real app, these might be started dynamically via API
    strategies["NIFTY50"] = AITradingStrategy("NIFTY50", cache=sentiment_cache)
    await strategies["NIFTY50"].initialize()
    
    # 3. Start Kafka Consumer
    loop = asyncio.get_event_loop()
    kafka_consumer = AIOKafkaConsumer(
        "market_data",
        bootstrap_servers=settings.kafka_bootstrap_servers.split(","),
        loop=loop,
        value_deserializer=lambda x: json.loads(x.decode('utf-8'))
    )
    await kafka_consumer.start()
    logger.info("Trading Engine started. Listening for ticks...")

    # Start the tick processing loop in background
    asyncio.create_task(process_ticks())

    # 4. Optional Phase-8 swarm startup (guarded to avoid accidental boot).
    swarm_enabled = os.environ.get("SWARM_ENABLED", "false").lower() in {
        "1", "true", "yes", "on"
    }
    if swarm_enabled:
        swarm_symbols_env = os.environ.get("SWARM_SYMBOLS", "")
        swarm_symbols = [
            s.strip() for s in swarm_symbols_env.split(",") if s.strip()
        ] or list(strategies.keys())

        api_key = os.environ.get("UPSTOX_API_KEY", "")
        access_token = os.environ.get("UPSTOX_ACCESS_TOKEN", "")

        if not api_key or not access_token:
            logger.warning(
                "SWARM_ENABLED=true but Upstox credentials are missing; "
                "swarm startup skipped"
            )
        elif not swarm_symbols:
            logger.warning("SWARM_ENABLED=true but no symbols resolved; swarm startup skipped")
        else:
            swarm_ws_client = UpstoxWebSocketClient(
                api_key=api_key,
                access_token=access_token,
            )
            swarm_ws_client.subscribe(swarm_symbols)
            swarm_ws_task = asyncio.create_task(swarm_ws_client.connect_and_listen())

            swarm_orchestrator = SwarmOrchestrator(
                redis_url=settings.redis_url,
                ws_client=swarm_ws_client,
                user_id=os.environ.get("SWARM_USER_ID", "system"),
                symbols=swarm_symbols,
                broker_executor=_swarm_broker_executor,
                portfolio_manager=portfolio_manager,
            )
            swarm_orchestrator_task = asyncio.create_task(swarm_orchestrator.start())
            logger.info("SwarmOrchestrator started for symbols=%s", swarm_symbols)

    yield

    # Shutdown
    if swarm_orchestrator:
        await swarm_orchestrator.stop()

    if swarm_orchestrator_task and not swarm_orchestrator_task.done():
        swarm_orchestrator_task.cancel()
        with suppress(asyncio.CancelledError):
            await swarm_orchestrator_task

    if swarm_ws_task and not swarm_ws_task.done():
        swarm_ws_task.cancel()
        with suppress(asyncio.CancelledError):
            await swarm_ws_task

    if kafka_consumer:
        await kafka_consumer.stop()
    logger.info("Trading Engine stopped.")


app = FastAPI(title="Quantioa Trading Engine", version="0.1.0", lifespan=lifespan)

async def _execute_trade(symbol: str, side: str, capital_allocation: float, current_price: float):
    # Determine quantity based on live market price
    if current_price <= 0:
        logger.error("Invalid current price for %s: %s", symbol, current_price)
        return
        
    qty = max(int(capital_allocation / current_price), 1)
    
    order = Order(
        symbol=symbol,
        side=TradeSide.LONG if side == "BUY" else TradeSide.SHORT,
        quantity=qty
    )
    
    headers = {
        "broker_type": "UPSTOX",
        "user_id": "system_user"  # In multi-tenant, this comes from context
    }
    
    # We use the docker compose internal hostname: quantioa-broker
    # Note: If running locally outside docker, use localhost:8007
    url = "http://quantioa-broker:8000/orders"
    broker_host = os.environ.get("BROKER_SERVICE_URL", url)
    
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                broker_host,
                json=order.__dict__,
                headers=headers
            )
            resp.raise_for_status()
            logger.info("Successfully executed %s order via broker for %s", side, symbol)
    except Exception as e:
        logger.error("Failed to execute %s order for %s: %s", side, symbol, e)


async def process_ticks():
    """Consume ticks from Kafka and feed them to strategies."""
    if not kafka_consumer:
        return

    try:
        async for msg in kafka_consumer:
            data = msg.value
            symbol = data.get("symbol")
            
            # --- Latency Tracking ---
            t1_ns = time.time_ns()
            t0_ns = data.get("_t0_kafka_in_ns", t1_ns)
            latency_ms = (t1_ns - t0_ns) / 1_000_000.0
            
            if latency_ms > 25.0:
                logger.warning("High Latency Detected for %s: %.2f ms (Budget: <25ms)", symbol, latency_ms)
            else:
                logger.debug("Tick Latency for %s: %.2f ms", symbol, latency_ms)
            
            if symbol in strategies:
                strategy = strategies[symbol]
                
                # Convert raw dict to Tick object (simplified)
                tick = Tick(
                    timestamp=data.get("timestamp", 0),
                    symbol=symbol,
                    open=data.get("open", 0),
                    high=data.get("high", 0),
                    low=data.get("low", 0),
                    close=data.get("close", 0),
                    volume=data.get("volume", 0)
                )
                
                # Compute real indicators from tick
                if symbol not in indicator_suites:
                    indicator_suites[symbol] = StreamingIndicatorSuite()
                snapshot = indicator_suites[symbol].update(tick)
                indicators = {
                    "rsi": snapshot.rsi,
                    "macd_hist": snapshot.macd_hist,
                    "macd_line": snapshot.macd_line,
                    "macd_signal": snapshot.macd_signal,
                    "ema_9": snapshot.ema_9,
                    "ema_21": snapshot.ema_21,
                    "ema_55": snapshot.ema_55,
                    "sma_20": snapshot.sma_20,
                    "atr": snapshot.atr,
                    "obv": snapshot.obv,
                    "vwap": snapshot.vwap,
                }
                position = None  # Populated from broker adapter in live mode

                # Update rolling correlation price history
                if tick.close > 0:
                    portfolio_manager.update_price_history(symbol, tick.close)

                # Execute Strategy Logic
                decision = await strategy.on_tick(tick, indicators, position)
                
                signal = decision["signal"]
                if signal in ("BUY", "SELL"):
                    logger.info("TRADE DETECTED: %s %s", signal, symbol)
                    
                    if signal == "BUY":
                        allowed = portfolio_manager.is_trade_allowed(symbol, list(current_positions.keys()))
                        if allowed:
                            allocated = portfolio_manager.allocate_capital(
                                symbol=symbol, 
                                total_equity=available_capital, 
                                current_positions=current_positions
                            )
                            if allocated > 0:
                                logger.info("Portfolio Manager ALLOWED BUY %s: Allocated ₹%.2f", symbol, allocated)
                                current_positions[symbol] = current_positions.get(symbol, 0.0) + allocated
                                await _execute_trade(symbol, "BUY", allocated, tick.close)
                            else:
                                logger.info("Portfolio Manager REJECTED BUY %s: Allocation limits reached", symbol)
                        else:
                            logger.info("Portfolio Manager REJECTED BUY %s: High correlation or limit breach", symbol)
                    
                    elif signal == "SELL":
                        if symbol in current_positions:
                            logger.info("Portfolio Manager CLOSING POSITION %s", symbol)
                            allocated_amount = current_positions[symbol]
                            del current_positions[symbol]
                            await _execute_trade(symbol, "SELL", allocated_amount, tick.close)

                # Periodic Drift Check
                rebalance_actions = portfolio_manager.check_rebalance_needs(available_capital, current_positions)
                for action in rebalance_actions:
                    logger.info("REBALANCE REQUIRED for %s: Reduce exposure by ₹%.2f (%s)", 
                                action["symbol"], action["amount_to_reduce"], action["reason"])

    except Exception as e:
        logger.error("Tick processing error: %s", e)

@app.get("/health")
async def health():
    return {"status": "healthy", "service": "trading-engine"}

# ── Strategy Registry ────────────────────────────────────────────────────────
# Demo seed data — serves as the initial strategy list for MVP demos.
# In production, replace with a StrategyRepo.list_by_user(db, user_id) query
# that loads strategy configs and metrics from PostgreSQL.

_strategy_registry = [
    {
        "id": "mean-rev",
        "name": "Mean Reversion",
        "type": "Statistical Arbitrage",
        "status": "ACTIVE",
        "winRate": 0.0,
        "sharpe": 0.0,
        "trades": 0,
        "capitalAllocated": 250000,
        "maxDrawdown": 0.0,
        "description": "Identifies overbought/oversold extremities in NIFTY 50 constituents.",
        "lastSignal": None,
        "lastSignalTime": None,
    },
    {
        "id": "momentum",
        "name": "Momentum Breakout",
        "type": "Trend Following",
        "status": "ACTIVE",
        "winRate": 0.0,
        "sharpe": 0.0,
        "trades": 0,
        "capitalAllocated": 150000,
        "maxDrawdown": 0.0,
        "description": "Capitalizes on strong directional trends post-consolidation.",
        "lastSignal": None,
        "lastSignalTime": None,
    },
    {
        "id": "sentiment",
        "name": "News Sentiment Analyst",
        "type": "NLP Driven",
        "status": "PAUSED",
        "winRate": 0.0,
        "sharpe": 0.0,
        "trades": 0,
        "capitalAllocated": 100000,
        "maxDrawdown": 0.0,
        "description": "Trades based on Perplexity AI aggregate sentiment scoring.",
        "lastSignal": None,
        "lastSignalTime": None,
    }
]


@app.get("/strategies")
async def list_strategies():
    """List out the AI trading strategies with metrics."""
    return _strategy_registry


class StrategyConfigRequest(BaseModel):
    """Validated input for strategy configuration changes."""
    action: str  # "pause" or "resume"
    max_position_size: float | None = None
    stop_loss_pct: float | None = None


@app.post("/strategies/{strategy_id}/config")
async def configure_strategy(
    strategy_id: str,
    body: StrategyConfigRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Pause, resume, or update a strategy's runtime configuration.

    Requires JWT authentication.
    """
    action = body.action.lower().strip()

    if action not in ("pause", "resume"):
        raise HTTPException(status_code=400, detail="action must be 'pause' or 'resume'")

    target = None
    for strat in _strategy_registry:
        if strat["id"] == strategy_id:
            target = strat
            break

    if target is None:
        raise HTTPException(status_code=404, detail=f"Strategy '{strategy_id}' not found")

    new_status = "ACTIVE" if action == "resume" else "PAUSED"
    target["status"] = new_status

    if body.max_position_size is not None:
        target["capitalAllocated"] = body.max_position_size
    if body.stop_loss_pct is not None:
        target["maxDrawdown"] = body.stop_loss_pct

    logger.info(
        "Strategy %s → %s (user=%s, action=%s)",
        strategy_id, new_status, user.get("sub", "unknown"), action,
    )

    try:
        user_uuid = uuid.UUID(user.get("sub"))
        await AuditTrailRepo.log_action(
            db,
            user_id=user_uuid,
            action="STRATEGY_CONFIG_UPDATE",
            resource_type="STRATEGY",
            resource_id=strategy_id,
            details={
                "action": action,
                "new_status": new_status,
                "strategy_name": target["name"],
                "max_position_size": body.max_position_size,
                "stop_loss_pct": body.stop_loss_pct
            },
            ip_address="api_request"
        )
        await db.commit()
    except Exception as e:
        logger.error("Failed to log SEBI audit trail: %s", e)

    return {"id": strategy_id, "status": new_status, "action": action}


if __name__ == "__main__":
    uvicorn.run("quantioa.services.trading.main:app", host="0.0.0.0", port=8002, reload=True)
