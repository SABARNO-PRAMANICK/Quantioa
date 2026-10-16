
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
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel
import uvicorn
from aiokafka import AIOKafkaConsumer
import httpx

from quantioa.api.security import get_current_user
from quantioa.db.engine import get_db
from quantioa.db.crud import AuditTrailRepo

import orjson
from fastapi.responses import StreamingResponse
from quantioa.config import settings
from quantioa.engine.advisory import AdvisoryCache, AdvisoryState, DegradationLevel
from quantioa.engine.advisory_supervisor import AIAdvisorySupervisor
from quantioa.engine.swarm_orchestrator import SwarmOrchestrator
from quantioa.engine.strategy import AITradingStrategy
from quantioa.indicators.suite import StreamingIndicatorSuite
from quantioa.models.enums import TradeSide, OrderType
from quantioa.models.types import Tick, Position, Order, TradeProposal
from quantioa.services.sentiment.cache import SentimentCache
from quantioa.broker.crypto_adapter import CryptoAdapter
from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.portfolio.manager import PortfolioManager
from quantioa.risk.vault_engine import TwoTierVaultEngine, TradeOutcome
from quantioa.risk.inactivity_gate import InactivityGate, GateStatus
from quantioa.engine.shadow_tracker import CalibrationReport
from quantioa.qs_api.snn_filter import AdaptiveZScoreTrigger
from quantioa.risk.rate_governor import GeminiRateGovernor, RateGovernorDecision
from collections import deque
from pathlib import Path
from quantioa.telemetry.collector import TrajectoryCollector
from quantioa.telemetry.schema import (
    QuantioaTrajectoryRecord,
    MarketSnapshot,
    LLMInteraction,
    MultiAgentDeliberation,
    TradeExecution,
)

logger = logging.getLogger(__name__)

# --- Global State ---
strategies: dict[str, AITradingStrategy] = {}
indicator_suites: dict[str, StreamingIndicatorSuite] = {}
kafka_consumer: AIOKafkaConsumer | None = None
sentiment_cache: SentimentCache = SentimentCache()
portfolio_manager: PortfolioManager = PortfolioManager()
advisory_cache: AdvisoryCache = AdvisoryCache()
advisory_supervisor: AIAdvisorySupervisor | None = None
_trading_redis_client = None

# Phase 4 Two-Tier Vault Engine & Inactivity Gate
vault_engine: TwoTierVaultEngine = TwoTierVaultEngine(
    initial_capital=float(os.environ.get("INITIAL_CAPITAL", "100000.0")),
    floor_ratio=float(os.environ.get("VAULT_FLOOR_RATIO", "0.85")),
    sweep_fraction=float(os.environ.get("VAULT_SWEEP_FRACTION", "0.40")),
)
inactivity_gate: InactivityGate = InactivityGate()

# Phase 3 & 5 Realistic Paper Trading Adapter & Shadow IS Tracker
paper_adapter: PaperTradingAdapter = PaperTradingAdapter(
    initial_capital=float(os.environ.get("INITIAL_CAPITAL", "100000.0")),
    realistic_matching=True,
)

# Simulated state for position tracking
current_positions: dict[str, float] = {}
available_capital: float = 100_000.0  # USDC
swarm_ws_client = None  # CryptoAdapter instance
swarm_orchestrator: SwarmOrchestrator | None = None
swarm_orchestrator_task: asyncio.Task | None = None
swarm_ws_task: asyncio.Task | None = None

# Live Market Data & AI Reasoning streaming telemetry buffers
recent_incoming_ticks: deque = deque(maxlen=30)
recent_ai_deliberations: deque = deque(maxlen=50)
order_book_bbo: dict[str, dict[str, Any]] = {}

# Rolling per-symbol tick history powering the terminal candle charts
symbol_tick_history: dict[str, deque] = {}
SYMBOL_TICK_HISTORY_MAXLEN = 1200

# Tracked perpetual symbols (dashboard universe)
TRACKED_SYMBOLS = ["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC"]

# Short-lived in-process cache for the aggregated news feed widget
_news_cache: dict[str, object] = {"ts": 0.0, "payload": None}
NEWS_CACHE_TTL_SECONDS = 90.0

# Active Live Paper Trading Session & Dataset Collector
active_live_collector: TrajectoryCollector | None = None
last_trajectory_record_ts: dict[str, float] = {}
azte_filters: dict[str, AdaptiveZScoreTrigger] = {}
last_1m_candle_ts: dict[str, float] = {}
gemini_governor: GeminiRateGovernor = GeminiRateGovernor()
live_session_info: dict[str, Any] = {
    "is_active": False,
    "session_id": None,
    "scenario_name": "live_paper",
    "started_at": None,
    "events_count": 0,
    "trades_count": 0,
    "last_summary": None,
}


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
    global advisory_supervisor, _trading_redis_client
    
    # 1. Connect to Sentiment Cache & Advisory Cache
    await sentiment_cache.connect()
    try:
        import redis.asyncio as aioredis
        _trading_redis_client = aioredis.from_url(settings.redis_url, decode_responses=True)
        advisory_cache._redis = _trading_redis_client
    except Exception as e:
        logger.warning("Could not connect AdvisoryCache to Redis: %s", e)

    # 2. Start Asynchronous AI Advisory Supervisor (Phase 0 Decoupled Loop)
    tracked_symbols = ["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC"]
    sync_interval = float(os.environ.get("ADVISORY_SYNC_INTERVAL", "60.0"))
    advisory_supervisor = AIAdvisorySupervisor(
        symbols=tracked_symbols,
        advisory_cache=advisory_cache,
        sync_interval_seconds=sync_interval,
    )

    def get_live_indicators(sym: str) -> dict[str, float]:
        suite = indicator_suites.get(sym)
        if suite and hasattr(suite, "last_snapshot") and suite.last_snapshot:
            snap = suite.last_snapshot
            return {
                "rsi": snap.rsi,
                "macd_hist": snap.macd_hist,
                "macd_line": snap.macd_line,
                "macd_signal": snap.macd_signal,
                "ema_9": snap.ema_9,
                "ema_21": snap.ema_21,
                "ema_55": snap.ema_55,
                "sma_20": snap.sma_20,
                "atr": snap.atr,
                "adx": snap.adx,
                "atr_rank": snap.atr_rank,
                "price": snap.price,
                "market_regime": "BULLISH" if snap.ema_9 > snap.ema_21 else "BEARISH" if snap.ema_9 < snap.ema_21 else "NEUTRAL",
            }
        return {}

    advisory_supervisor.set_indicator_getter(get_live_indicators)
    await advisory_supervisor.start()

    # 3. Initialize Strategies for all tracked symbols in Decoupled Mode (<1ms hot path)
    for sym in tracked_symbols:
        strategies[sym] = AITradingStrategy(
            sym,
            cache=sentiment_cache,
            advisory_cache=advisory_cache,
            decoupled_mode=True,
            supervisor=advisory_supervisor,
        )
        await strategies[sym].initialize()
    
    # 4. Start Kafka Consumer with high-speed orjson binary deserialization
    loop = asyncio.get_event_loop()
    try:
        kafka_consumer = AIOKafkaConsumer(
            "market_data",
            bootstrap_servers=settings.kafka_bootstrap_servers,
            loop=loop,
            value_deserializer=orjson.loads,
        )
        await kafka_consumer.start()
        logger.info("Trading Engine started. Listening for ticks in decoupled hot-path mode...")
        asyncio.create_task(process_ticks())
    except Exception as e:
        logger.warning("Kafka consumer could not start (%s); running in standalone/test mode", e)

    # 5. Optional Phase-8 swarm startup (guarded to avoid accidental boot).
    swarm_enabled = os.environ.get("SWARM_ENABLED", "false").lower() in {
        "1", "true", "yes", "on"
    }
    if swarm_enabled:
        swarm_symbols_env = os.environ.get("SWARM_SYMBOLS", "")
        swarm_symbols = [
            s.strip() for s in swarm_symbols_env.split(",") if s.strip()
        ] or list(strategies.keys())

        if not swarm_symbols:
            logger.warning("SWARM_ENABLED=true but no symbols resolved; swarm startup skipped")
        else:
            swarm_orchestrator = SwarmOrchestrator(
                redis_url=settings.redis_url,
                ws_client=None,
                user_id=os.environ.get("SWARM_USER_ID", "system"),
                symbols=swarm_symbols,
                broker_executor=_swarm_broker_executor,
                portfolio_manager=portfolio_manager,
            )
            swarm_orchestrator_task = asyncio.create_task(swarm_orchestrator.start())
            logger.info("SwarmOrchestrator started for symbols=%s", swarm_symbols)

    yield

    # Shutdown
    if advisory_supervisor:
        await advisory_supervisor.stop()
    if _trading_redis_client:
        await _trading_redis_client.aclose()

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
        return None
        
    qty = max(float(capital_allocation / current_price), 0.001)
    
    order = Order(
        symbol=symbol,
        side=TradeSide.LONG if side in ("BUY", "LONG") else TradeSide.SHORT,
        quantity=qty,
        price=current_price,
    )
    
    # 1. Local PaperTradingAdapter execution (Phase 3 & 5 realistic matching + shadow tracking)
    resp = None
    try:
        resp = await paper_adapter.place_order(order)
        logger.info(
            "PaperAdapter executed %s %s: qty=%.4f, fill_px=%.2f, fee=$%.2f",
            side, symbol, qty, resp.filled_price, getattr(resp, "fee", 0.0),
        )
        if active_live_collector:
            live_session_info["trades_count"] += 1
            try:
                active_live_collector.record_order_execution(
                    trade_id=getattr(resp, "order_id", str(uuid.uuid4())),
                    side=side,
                    entry_price=resp.filled_price,
                    position_size_usd=capital_allocation,
                    quantity=qty,
                    kelly_fraction=vault_engine.state.active_kelly,
                )
            except Exception as ce:
                logger.debug("Failed recording trade in collector: %s", ce)
    except Exception as pe:
        logger.warning("PaperAdapter execution failed: %s", pe)

    # 2. Optionally forward to external broker service
    use_external_broker = os.environ.get("FORWARD_TO_BROKER_SERVICE", "false").lower() in ("1", "true", "yes")
    if use_external_broker:
        headers = {
            "broker_type": os.environ.get("BROKER_TYPE", "HYPERLIQUID"),
            "user_id": "system_user",
        }
        url = "http://quantioa-broker:8000/orders"
        broker_host = os.environ.get("BROKER_SERVICE_URL", url)
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                http_resp = await client.post(
                    broker_host,
                    json=order.__dict__,
                    headers=headers,
                )
                http_resp.raise_for_status()
                logger.info("Successfully executed %s order via broker service for %s", side, symbol)
        except Exception as e:
            logger.error("Failed to execute %s order via broker service for %s: %s", side, symbol, e)

    return resp


async def process_ticks():
    """Consume market events from Kafka and feed them to strategies, vault, and adapter."""
    if not kafka_consumer:
        return

    try:
        async for msg in kafka_consumer:
            data = msg.value or {}
            event_type = data.get("event_type", "tick")
            symbol = data.get("symbol")
            if not symbol:
                continue

            # Route L2 Order Book events to PaperTradingAdapter
            if event_type == "order_book" or ("bids" in data and "asks" in data and event_type != "tick"):
                bids = data.get("bids", [])
                asks = data.get("asks", [])
                ts = data.get("timestamp") or time.time()
                paper_adapter.update_order_book(symbol, bids, asks, timestamp=ts)
                order_book_bbo[symbol] = {
                    "bids": bids[:5],
                    "asks": asks[:5],
                    "best_bid": bids[0][0] if bids else None,
                    "best_ask": asks[0][0] if asks else None,
                    "timestamp": ts,
                }
                continue

            # Route Public Trade events to PaperTradingAdapter
            if event_type == "trade" or ("price" in data and "side" in data and "quantity" in data and event_type != "tick"):
                paper_adapter.on_public_trade(data)
                continue

            # --- Latency Tracking ---
            t1_ns = time.time_ns()
            t0_ns = data.get("_t0_kafka_in_ns", data.get("_t1_ingest_ns", t1_ns))
            latency_ms = (t1_ns - t0_ns) / 1_000_000.0

            if latency_ms > 25.0:
                logger.warning("High Latency Detected for %s: %.2f ms (Budget: <25ms)", symbol, latency_ms)
            else:
                logger.debug("Tick Latency for %s: %.2f ms", symbol, latency_ms)

            # Build full Tick
            tick = Tick(
                timestamp=data.get("timestamp", 0),
                symbol=symbol,
                open=data.get("open", 0.0),
                high=data.get("high", 0.0),
                low=data.get("low", 0.0),
                close=data.get("close", 0.0),
                volume=data.get("volume", 0.0),
                bid=data.get("bid"),
                ask=data.get("ask"),
                mark_price=data.get("mark_price", data.get("close", 0.0)),
                oracle_price=data.get("oracle_price", data.get("close", 0.0)),
                funding_rate_1h=data.get("funding_rate_1h", 0.0),
            )

            # If bid or ask is not in tick, derive best bid/ask from order_book_bbo
            ob_entry = order_book_bbo.get(symbol, {})
            effective_bid = tick.bid or ob_entry.get("best_bid") or (tick.close * 0.99995)
            effective_ask = tick.ask or ob_entry.get("best_ask") or (tick.close * 1.00005)

            # Update paper adapter ticker
            paper_adapter.update_ticker(
                symbol,
                bid=effective_bid,
                ask=effective_ask,
                mark_price=tick.mark_price or tick.close,
                funding_rate_1h=tick.funding_rate_1h or 0.0,
            )

            # Buffer incoming live data stream
            spread_bps = round(((effective_ask - effective_bid) / tick.close) * 10000, 2) if tick.close > 0 else 0.4
            recent_incoming_ticks.append({
                "timestamp": tick.timestamp or time.time(),
                "symbol": symbol,
                "price": tick.close,
                "bid": round(effective_bid, 2),
                "ask": round(effective_ask, 2),
                "spread_bps": spread_bps,
                "funding_rate_1h": tick.funding_rate_1h,
                "volume": tick.volume,
                "latency_ms": round(latency_ms, 2),
            })

            # Maintain a deeper per-symbol buffer for candle aggregation
            hist = symbol_tick_history.get(symbol)
            if hist is None:
                hist = deque(maxlen=SYMBOL_TICK_HISTORY_MAXLEN)
                symbol_tick_history[symbol] = hist
            hist.append({
                "timestamp": tick.timestamp or time.time(),
                "price": tick.close,
                "volume": tick.volume,
            })

            if active_live_collector:
                active_live_collector.on_tick(tick, tick.timestamp or time.time())
                live_session_info["events_count"] += 1

            if symbol in strategies:
                strategy = strategies[symbol]

                # Compute real streaming indicators from tick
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
                    "adx": snapshot.adx,
                    "atr_rank": snapshot.atr_rank,
                    "obv": snapshot.obv,
                    "vwap": snapshot.vwap,
                }

                # Evaluate Phase 4 Inactivity Gate
                gate_status = inactivity_gate.evaluate(
                    adx=snapshot.adx,
                    atr_rank=snapshot.atr_rank,
                    timestamp=tick.timestamp or time.time(),
                )

                # Sync Phase 4 TwoTierVaultEngine equity
                current_equity = await paper_adapter.get_equity()
                vault_engine.sync_equity(current_equity)
                cppi_max_exposure = vault_engine.calculate_cppi_max_exposure(
                    cppi_multiplier=3.5,
                    max_leverage=3.0,
                )

                # Position tracking
                adapter_pos = paper_adapter._positions.get(symbol)
                position = None
                if adapter_pos:
                    side_enum = TradeSide.LONG if adapter_pos.side in ("LONG", "BUY") else TradeSide.SHORT
                    position = Position(
                        id=f"POS-{symbol}",
                        symbol=symbol,
                        side=side_enum,
                        quantity=int(adapter_pos.quantity),
                        entry_price=adapter_pos.entry_price,
                        current_price=tick.close,
                    )

                # Update rolling correlation price history
                if tick.close > 0:
                    portfolio_manager.update_price_history(symbol, tick.close)

                # --- Dual-Trigger PM Anomaly & 1m Candle Gate ---
                # Sub-ms ticks continuously pass through PM risk gates, orderbook updates, and AZTE anomaly filter.
                if symbol not in azte_filters:
                    azte_filters[symbol] = AdaptiveZScoreTrigger(window_size=60, z_threshold=2.0, return_threshold=0.003)
                azte_anomaly = azte_filters[symbol].update_and_check(tick.close)
                spread_anomaly = (spread_bps > 15.0)

                # Emergency risk gates: Level 4 circuit breaker active or catastrophic position drawdown > 5%
                emergency_risk_breach = advisory_cache.is_emergency_defense_active
                position_risk_breach = False
                if adapter_pos and tick.close > 0:
                    unrealized_pnl = adapter_pos.unrealized_pnl(tick.close)
                    if unrealized_pnl < -(current_equity * 0.05):
                        position_risk_breach = True

                anomaly_detected = azte_anomaly or spread_anomaly or emergency_risk_breach or position_risk_breach

                now_ts = tick.timestamp or time.time()

                anomaly_detail = ""
                if azte_anomaly:
                    anomaly_detail = "AZTE_VOLATILITY_SHOCK"
                elif spread_anomaly:
                    anomaly_detail = f"SPREAD_BLOWOUT_{spread_bps:.1f}BPS"
                elif position_risk_breach:
                    anomaly_detail = "POSITION_STOP_LOSS_BREACH"
                elif emergency_risk_breach:
                    anomaly_detail = "EMERGENCY_CIRCUIT_BREAKER"

                # Institutional Gemini Rate Governor & Clash Arbiter:
                # 1) Exactly 1 Gemini API call every 1m
                # 2) Max 2 anomaly calls in 1m, minimum 25s gap (only if anomaly detected)
                # 3) If an anomaly clashes with the 1m call (within 5s), the 1m call gets the valid flag
                # 4) Early anomaly decisions before 1m are valid
                gov_decision = gemini_governor.evaluate(
                    symbol=symbol,
                    now_ts=now_ts,
                    anomaly_detected=anomaly_detected,
                    anomaly_detail=anomaly_detail,
                )

                if not gov_decision.should_execute:
                    # Sub-ms tick processed and PM gates satisfied without burning Gemini API quota
                    continue

                trigger_source = gov_decision.trigger_source
                valid_flag = gov_decision.valid_flag

                # Refresh background advisory if supervisor active
                if advisory_supervisor:
                    advisory_supervisor.trigger_breakout_advisory(symbol)

                # Execute Strategy Logic (Decoupled Hot Path <1ms)
                t_dec_0 = time.perf_counter()
                decision = await strategy.on_tick(tick, indicators, position)
                dec_ms = (time.perf_counter() - t_dec_0) * 1000.0

                signal = decision["signal"]
                risk_mult = float(decision.get("risk_multiplier", 1.0))
                deg_level = decision.get("degradation_level", "UNKNOWN")

                raw_reasoning = str(decision.get("reasoning", ""))
                if anomaly_detected or gov_decision.is_clash_promoted:
                    reasoning = f"[{trigger_source}] {raw_reasoning}"
                    if (position_risk_breach or emergency_risk_breach) and signal == "HOLD":
                        signal = "SELL"
                        reasoning += " -> PM Risk Gate enacted emergency defensive liquidation."
                else:
                    reasoning = raw_reasoning

                # Buffer real-time AI reasoning deliberation
                deliberation_entry = {
                    "timestamp": now_ts,
                    "symbol": symbol,
                    "signal": signal,
                    "confidence": round(float(decision.get("confidence", 0.5)), 2),
                    "reasoning": reasoning,
                    "sentiment_score": float(decision.get("sentiment_score", 0.0)),
                    "degradation_level": deg_level,
                    "risk_multiplier": risk_mult,
                    "latency_ms": round(dec_ms, 2),
                    "advisory_age_sec": round(float(decision.get("advisory_age_sec", 0.0)), 1),
                    "trigger_source": trigger_source,
                    "valid_flag": valid_flag,
                    "azte_anomaly": azte_anomaly,
                    "is_clash_promoted": gov_decision.is_clash_promoted,
                }
                recent_ai_deliberations.append(deliberation_entry)

                if active_live_collector:
                    last_trajectory_record_ts[symbol] = now_ts
                    try:
                        traj = QuantioaTrajectoryRecord(
                            session_id=active_live_collector.session_id,
                            scenario_name="live_paper",
                            symbol=symbol,
                            timeframe="1m",
                            market_snapshot=MarketSnapshot(
                                current_price=tick.close,
                                indicators=indicators,
                                microstructure={
                                    "bid": effective_bid,
                                    "ask": effective_ask,
                                    "spread_bps": spread_bps,
                                    "funding_rate_1h": tick.funding_rate_1h,
                                    "latency_ms": latency_ms,
                                    "trigger_source": trigger_source,
                                    "valid_flag": valid_flag,
                                },
                                macro_sentiment={"sentiment_score": deliberation_entry["sentiment_score"]},
                                previous_candles_window=active_live_collector.get_recent_candles(),
                            ),
                            llm_interaction=LLMInteraction(
                                agent_role="advisory_agent",
                                deployed_model="decoupled_ai_advisory",
                                route_id=deg_level,
                                latency_ms=int(dec_ms),
                                raw_response_text=deliberation_entry["reasoning"],
                                extracted_cot_reasoning=deliberation_entry["reasoning"],
                            ),
                            multi_agent_deliberation=MultiAgentDeliberation(
                                technical_proposed_signal=signal,
                                technical_confidence=deliberation_entry["confidence"],
                                risk_multiplier=risk_mult,
                                azte_anomaly_detected=azte_anomaly,
                                final_pm_decision=signal,
                            ),
                            trade_execution=TradeExecution(
                                order_placed=(signal in ("BUY", "SELL", "LONG", "SHORT")),
                                side=signal,
                                entry_price=tick.close,
                            ),
                        )
                        active_live_collector._records[traj.trajectory_id] = traj
                    except Exception as exc:
                        logger.debug("Failed recording trajectory record: %s", exc)

                logger.debug(
                    "Hot-path decision for %s in %.2fms: %s (Trigger: %s, Degradation: %s, RiskMult: %.2f)",
                    symbol, dec_ms, signal, trigger_source, deg_level, risk_mult,
                )

                if signal in ("BUY", "SELL", "LONG", "SHORT"):
                    logger.info("TRADE DETECTED: %s %s (Degradation: %s, RiskMult: %.2f)", signal, symbol, deg_level, risk_mult)

                    if signal in ("BUY", "LONG"):
                        # Phase 4 Inactivity Gate check: Block entries in low-vol chop
                        if not gate_status.is_entry_allowed:
                            logger.info(
                                "⛔ INACTIVITY GATE BLOCKED BUY %s: %s (ADX=%.1f, ATR rank=%.1f%%)",
                                symbol, gate_status.reason, snapshot.adx, snapshot.atr_rank,
                            )
                        else:
                            allowed = portfolio_manager.is_trade_allowed(symbol, list(current_positions.keys()))
                            if allowed:
                                base_allocated = portfolio_manager.allocate_capital(
                                    symbol=symbol,
                                    total_equity=current_equity,
                                    current_positions=current_positions,
                                )
                                # Scale exposure dynamically via degradation ladder and CPPI cushion
                                scaled_allocated = base_allocated * risk_mult
                                allocated = min(scaled_allocated, cppi_max_exposure)

                                if allocated > 0:
                                    logger.info(
                                        "Portfolio Manager ALLOWED BUY %s: Allocated $%.2f (Base: $%.2f, Mult: %.2f, CPPI Cap: $%.2f)",
                                        symbol, allocated, base_allocated, risk_mult, cppi_max_exposure,
                                    )
                                    current_positions[symbol] = current_positions.get(symbol, 0.0) + allocated
                                    await _execute_trade(symbol, "BUY", allocated, tick.close)
                                else:
                                    logger.info("Portfolio Manager REJECTED BUY %s: CPPI cushion or allocation limit reached ($%.2f)", symbol, allocated)
                            else:
                                logger.info("Portfolio Manager REJECTED BUY %s: High correlation or limit breach", symbol)

                    elif signal in ("SELL", "SHORT"):
                        # Exits are NEVER blocked by Inactivity Gate (capital preservation)
                        if symbol in current_positions or adapter_pos is not None:
                            logger.info("Portfolio Manager CLOSING POSITION %s", symbol)
                            allocated_amount = current_positions.pop(symbol, current_equity * 0.1)
                            exec_resp = await _execute_trade(symbol, "SELL", allocated_amount, tick.close)

                            # Ratchet realized profit into TwoTierVaultEngine floor
                            if adapter_pos:
                                cur_px = tick.close if tick.close > 0 else adapter_pos.entry_price
                                realized_pnl = adapter_pos.unrealized_pnl(cur_px)
                                fee = getattr(exec_resp, "fee", 0.0) if exec_resp else 0.0
                                outcome = TradeOutcome(
                                    trade_id=str(uuid.uuid4()),
                                    realized_pnl=realized_pnl,
                                    execution_fee=fee,
                                    timestamp=time.time(),
                                )
                                vault_engine.process_trade_close(outcome)
                                logger.info(
                                    "Vault ratchet after trade close: Floor=$%.2f, Active=$%.2f, Total=$%.2f",
                                    vault_engine.state.vault_floor, vault_engine.state.active_capital, vault_engine.state.total_equity,
                                )

                # Periodic Drift Check
                rebalance_actions = portfolio_manager.check_rebalance_needs(current_equity, current_positions)
                for action in rebalance_actions:
                    logger.info("REBALANCE REQUIRED for %s: Reduce exposure by $%.2f (%s)", 
                                action["symbol"], action["amount_to_reduce"], action["reason"])

    except Exception as e:
        logger.error("Tick processing error: %s", e)

@app.get("/health")
async def health():
    return {"status": "healthy", "service": "trading-engine"}


@app.get("/advisory/{symbol:path}")
async def get_advisory_state(symbol: str):
    """Inspect the current multi-agent advisory state and degradation level."""
    advisory, level, risk_mult = await advisory_cache.get_advisory(symbol)
    now = time.time()
    return {
        "symbol": symbol,
        "degradation_level": level.value,
        "effective_risk_multiplier": risk_mult,
        "advisory": advisory.to_dict() if advisory else None,
        "advisory_age_seconds": (now - advisory.timestamp) if advisory else None,
        "emergency_defense_active": advisory_cache.is_emergency_defense_active,
    }


class EmergencyDefenseRequest(BaseModel):
    enabled: bool


@app.post("/emergency/defense")
async def toggle_emergency_defense(req: EmergencyDefenseRequest):
    """Toggle Level 4 Emergency Defense circuit breaker."""
    advisory_cache.set_emergency_defense(req.enabled)
    return {
        "status": "success",
        "emergency_defense_active": advisory_cache.is_emergency_defense_active,
    }


@app.get("/supervisor/status")
async def supervisor_status():
    """Telemetry endpoint for AI Advisory Supervisor."""
    if advisory_supervisor:
        return advisory_supervisor.status
    return {"status": "not_running"}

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
        "description": "Identifies overbought/oversold extremities in crypto perpetual pairs.",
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
        logger.error("Failed to log compliance audit trail: %s", e)

    return {"id": strategy_id, "status": new_status, "action": action}


def _book_snapshot(symbol: str) -> dict:
    """Real L2 snapshot derived from the live BBO buffer (empty lists when no feed)."""
    bbo = order_book_bbo.get(symbol) or {}
    return {
        "symbol": symbol,
        "bids": [{"price": float(b[0]), "size": float(b[1])} for b in (bbo.get("bids") or [])[:5]],
        "asks": [{"price": float(a[0]), "size": float(a[1])} for a in (bbo.get("asks") or [])[:5]],
    }


async def get_telemetry_snapshot() -> dict:
    """Consolidated telemetry snapshot for Phase 6 Mission Control."""
    current_eq = await paper_adapter.get_equity()
    vault_engine.sync_equity(current_eq)
    vault_st = vault_engine.state
    cushion = max(0.0, vault_st.total_equity - vault_st.vault_floor)
    cppi_exposure = vault_engine.calculate_cppi_max_exposure()
    active_kelly = vault_engine.calculate_active_kelly()

    # Positions
    positions = await paper_adapter.get_positions()
    pos_data = [
        {
            "id": p.id,
            "symbol": p.symbol,
            "side": p.side.value if hasattr(p.side, "value") else str(p.side),
            "quantity": p.quantity,
            "entry_price": p.entry_price,
            "current_price": p.current_price,
            "unrealized_pnl": p.unrealized_pnl,
            "funding_accrued": p.funding_accrued,
        }
        for p in positions
    ]

    # Degradation ladders
    deg_map = {}
    for s in list(strategies.keys()):
        _, lvl, _ = await advisory_cache.get_advisory(s)
        deg_map[s] = lvl.value

    # Recent trades & calibration
    cal_report = paper_adapter.calibrate_shadow_tracking()
    recent_shadow = [
        {
            "trade_id": r.trade_id,
            "symbol": r.symbol,
            "side": r.side,
            "quantity": r.quantity,
            "simulated_slippage_bps": r.simulated_slippage_bps,
            "reference_slippage_bps": r.reference_slippage_bps,
            "implementation_shortfall": r.implementation_shortfall,
            "is_pessimistic": r.is_pessimistic,
        }
        for r in paper_adapter.shadow_tracker.get_recent_records(10)
    ]

    # Discover saved datasets in datasets/live_paper/
    saved_datasets = []
    dataset_dir = Path("datasets/live_paper")
    if dataset_dir.exists():
        for f in sorted(dataset_dir.glob("*.parquet"), key=os.path.getmtime, reverse=True):
            try:
                saved_datasets.append({
                    "filename": f.name,
                    "parquet_path": str(f),
                    "jsonl_path": str(f.with_suffix(".jsonl")),
                    "size_kb": round(f.stat().st_size / 1024, 1),
                    "created_at": f.stat().st_mtime,
                })
            except Exception:
                pass

    # Live buffers only — empty means the feed has not delivered yet (no synthetic data).
    display_ticks = list(recent_incoming_ticks)
    display_deliberations = list(recent_ai_deliberations)

    return {
        "vault": {
            "total_equity": round(vault_st.total_equity, 2),
            "vault_floor": round(vault_st.vault_floor, 2),
            "active_capital": round(vault_st.active_capital, 2),
            "peak_equity": round(vault_st.peak_equity, 2),
            "cushion": round(cushion, 2),
            "floor_buffer_pct": round(vault_engine.vault_floor_distance_pct, 2),
            "active_kelly": round(active_kelly, 4),
            "cppi_max_exposure": round(cppi_exposure, 2),
        },
        "inactivity_gate": {
            "is_entry_allowed": inactivity_gate._is_entry_allowed,
            "is_chop": inactivity_gate._chop_detected,
            "adx_threshold": inactivity_gate.adx_threshold,
            "atr_rank_threshold": inactivity_gate.atr_rank_threshold,
            "recovery_seconds_remaining": round(
                max(
                    0.0,
                    inactivity_gate.hysteresis_seconds
                    - ((time.time() - inactivity_gate._recovery_start_time) if inactivity_gate._recovery_start_time else 0.0),
                ),
                1,
            ),
        },
        "advisory": {
            "emergency_defense_active": advisory_cache.is_emergency_defense_active,
            "degradation_levels": deg_map,
            "supervisor": advisory_supervisor.status if advisory_supervisor else {"status": "offline"},
        },
        "incoming_data": {
            "recent_ticks": display_ticks,
            "order_book": _book_snapshot("BTC/USDC:USDC"),
            "order_books": {s: _book_snapshot(s) for s in TRACKED_SYMBOLS},
            "indicators": {
                s: strat.indicators for s, strat in strategies.items() if hasattr(strat, "indicators") and strat.indicators
            },
            "latest_prices": {s: paper_adapter._prices.get(s) for s in TRACKED_SYMBOLS},
            "order_book_bbo": order_book_bbo,
            "stream_active": bool(display_ticks),
        },
        "ai_reasoning": {
            "recent_deliberations": display_deliberations,
            "latest_deliberation": display_deliberations[-1] if display_deliberations else None,
        },
        "session": {
            **live_session_info,
            "elapsed_seconds": round(time.time() - live_session_info["started_at"], 1) if (live_session_info["is_active"] and live_session_info["started_at"]) else 0.0,
        },
        "saved_datasets": saved_datasets,
        "positions": pos_data,
        "execution": {
            "resting_orders_count": len(paper_adapter._resting_orders),
            "trades_count": len(getattr(paper_adapter, "_trade_history", paper_adapter._orders)),
            "shadow_calibration": {
                "total_records": cal_report.total_records,
                "replayed_records": cal_report.replayed_records,
                "mean_slippage_modeled_bps": cal_report.mean_slippage_modeled_bps,
                "mean_slippage_ref_bps": cal_report.mean_slippage_ref_bps,
                "mean_error_bps": cal_report.mean_error_bps,
                "abs_mean_error_bps": cal_report.abs_mean_error_bps,
                "pessimistic_fraction": cal_report.pessimistic_fraction,
                "passes_calibration": cal_report.passes_calibration,
                "total_shortfall_usd": cal_report.total_shortfall_usd,
            },
            "recent_shadow_trades": recent_shadow,
        },
        "timestamp": time.time(),
    }


@app.post("/api/telemetry/session/start")
@app.post("/telemetry/session/start")
@app.post("/session/start")
async def start_session():
    """Start live paper trading session and trajectory recording."""
    global active_live_collector, live_session_info, last_1m_candle_ts, azte_filters
    last_1m_candle_ts.clear()
    azte_filters.clear()
    gemini_governor.reset()
    equity = await paper_adapter.get_equity()
    active_live_collector = TrajectoryCollector(
        scenario_name="live_paper",
        symbol="BTC/USDC:USDC",
        initial_capital=equity,
    )
    live_session_info = {
        "is_active": True,
        "session_id": active_live_collector.session_id,
        "scenario_name": "live_paper",
        "started_at": time.time(),
        "events_count": 0,
        "trades_count": 0,
        "last_summary": None,
    }
    logger.info("🟢 LIVE PAPER TRADING SESSION STARTED: %s", active_live_collector.session_id)
    return {"status": "started", "session": live_session_info}


@app.post("/api/telemetry/session/stop")
@app.post("/telemetry/session/stop")
@app.post("/session/stop")
async def stop_session():
    """Stop live paper trading session, commit datasets to datasets/live_paper/."""
    global active_live_collector, live_session_info, last_1m_candle_ts, azte_filters
    if not active_live_collector:
        return {"status": "not_running", "saved": False, "message": "No active session"}

    summary = active_live_collector.finalize_and_save(output_base_dir="datasets")
    live_session_info["is_active"] = False
    live_session_info["last_summary"] = summary
    active_live_collector = None
    last_1m_candle_ts.clear()
    azte_filters.clear()
    gemini_governor.reset()
    logger.info("🛑 LIVE PAPER TRADING SESSION STOPPED & COMMITTED: %s", summary)
    return {"status": "stopped", "summary": summary}


@app.get("/api/telemetry/datasets")
@app.get("/telemetry/datasets")
@app.get("/datasets")
async def list_datasets():
    """List all saved live paper trading dataset runs in datasets/live_paper/."""
    datasets = []
    dataset_dir = Path("datasets/live_paper")
    if dataset_dir.exists():
        for f in sorted(dataset_dir.glob("*.parquet"), key=os.path.getmtime, reverse=True):
            try:
                datasets.append({
                    "filename": f.name,
                    "parquet_path": str(f),
                    "jsonl_path": str(f.with_suffix(".jsonl")),
                    "size_kb": round(f.stat().st_size / 1024, 1),
                    "created_at": f.stat().st_mtime,
                })
            except Exception:
                pass
    return {"datasets": datasets}


@app.get("/api/telemetry/datasets/{filename:path}")
@app.get("/telemetry/datasets/{filename:path}")
@app.get("/datasets/{filename:path}")
async def get_dataset_details(filename: str):
    """Retrieve full trajectory run details and records for ex-post analysis."""
    dataset_dir = Path("datasets/live_paper")
    base_name = Path(filename).stem
    jsonl_file = dataset_dir / f"{base_name}.jsonl"
    parquet_file = dataset_dir / f"{base_name}.parquet"
    
    if not jsonl_file.exists() and not parquet_file.exists():
        raise HTTPException(status_code=404, detail=f"Dataset {filename} not found")

    records = []
    trades = []
    if jsonl_file.exists():
        try:
            with open(jsonl_file, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line)
                        trade_data = rec.get("trade_execution") or {}
                        records.append({
                            "trajectory_id": rec.get("trajectory_id", ""),
                            "timestamp_iso": rec.get("timestamp_iso", ""),
                            "symbol": rec.get("symbol", ""),
                            "price": rec.get("market_snapshot", {}).get("current_price", 0.0),
                            "indicators": rec.get("market_snapshot", {}).get("indicators", {}),
                            "ai_reasoning": rec.get("llm_interaction", {}).get("extracted_cot_reasoning", ""),
                            "signal": rec.get("multi_agent_deliberation", {}).get("final_pm_decision", "HOLD"),
                            "confidence": rec.get("multi_agent_deliberation", {}).get("technical_confidence", 0.5),
                            "risk_multiplier": rec.get("multi_agent_deliberation", {}).get("risk_multiplier", 1.0),
                            "order_placed": trade_data.get("order_placed", False),
                            "trade_side": trade_data.get("side", ""),
                            "trade_qty": trade_data.get("quantity", 0.0),
                        })
                        if trade_data.get("order_placed"):
                            trades.append(trade_data)
                    except Exception:
                        pass
        except Exception as e:
            logger.warning("Error reading JSONL dataset %s: %s", jsonl_file, e)

    stat = parquet_file.stat() if parquet_file.exists() else jsonl_file.stat()
    return {
        "filename": filename,
        "size_kb": round(stat.st_size / 1024, 1),
        "created_at": stat.st_mtime,
        "total_records": len(records),
        "total_trades": len(trades),
        "records": records[:100],  # Return up to 100 recent trajectory steps for full inspection
        "trades": trades,
    }


class AdvisoryEvalRequest(BaseModel):
    symbol: str = "BTC/USDC:USDC"


@app.post("/api/telemetry/advisory/evaluate")
@app.post("/telemetry/advisory/evaluate")
@app.post("/advisory/evaluate")
async def trigger_advisory_evaluation(req: AdvisoryEvalRequest):
    """Trigger immediate live multi-agent AI deliberation for a symbol."""
    if not advisory_supervisor:
        raise HTTPException(status_code=503, detail="Advisory supervisor not running")

    advisory = await advisory_supervisor.evaluate_now(req.symbol)
    if not advisory:
        raise HTTPException(status_code=500, detail="AI inference evaluation failed")

    return {
        "status": "success",
        "symbol": req.symbol,
        "advisory": advisory.to_dict(),
    }


class ManualPaperOrderRequest(BaseModel):
    symbol: str = "BTC/USDC:USDC"
    side: str = "BUY"
    amount_usd: float = 0.0
    quantity: float = 0.0


@app.post("/api/telemetry/order/manual")
@app.post("/telemetry/order/manual")
@app.post("/order/manual")
async def execute_manual_paper_trade(req: ManualPaperOrderRequest):
    """Interactively place a simulated paper trade to test execution and vault mechanics."""
    cur_px = paper_adapter._prices.get(req.symbol)
    if not cur_px:
        tick = next(
            (t for t in reversed(recent_incoming_ticks) if t.get("symbol") == req.symbol), None
        )
        cur_px = tick["price"] if tick else None
    if not cur_px or cur_px <= 0:
        raise HTTPException(
            status_code=503,
            detail=f"No live price for {req.symbol} yet — cannot simulate an order.",
        )
    amt = req.amount_usd
    if amt <= 0.0 and req.quantity > 0.0:
        amt = req.quantity * cur_px
    if amt <= 0.0:
        amt = 2500.0

    exec_resp = await _execute_trade(req.symbol, req.side.upper(), amt, cur_px)
    if not exec_resp:
        raise HTTPException(status_code=400, detail="Trade execution rejected")

    return {
        "status": "executed",
        "symbol": req.symbol,
        "side": req.side.upper(),
        "amount_usd": amt,
        "filled_price": exec_resp.filled_price,
        "fee": getattr(exec_resp, "fee", 0.0),
    }


@app.get("/api/telemetry/overview")
@app.get("/telemetry/overview")
async def telemetry_overview():
    """Phase 6 Mission Control telemetry overview endpoint."""
    return await get_telemetry_snapshot()


@app.get("/stream/telemetry")
async def stream_telemetry():
    """Server-Sent Events (SSE) telemetry stream for real-time Mission Control dashboard."""
    async def event_generator():
        while True:
            snapshot = await get_telemetry_snapshot()
            yield f"data: {json.dumps(snapshot)}\n\n"
            await asyncio.sleep(1.0)
    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/telemetry/shadow-calibration")
async def shadow_calibration():
    """Implementation Shortfall calibration report across recent paper trades."""
    report = paper_adapter.calibrate_shadow_tracking()
    return report.__dict__


@app.get("/positions")
async def get_positions():
    """Return live paper positions with PnL and accrued funding."""
    positions = await paper_adapter.get_positions()
    return {"positions": positions}


@app.post("/emergency/flatten")
async def emergency_flatten():
    """Instantly cancel all resting orders and flatten all open positions."""
    advisory_cache.set_emergency_defense(True)
    cancelled = await paper_adapter.cancel_all_orders()
    positions = await paper_adapter.get_positions()
    flattened = []
    for p in positions:
        if p.quantity > 0:
            close_side = TradeSide.SHORT if p.side == TradeSide.LONG else TradeSide.LONG
            order = Order(symbol=p.symbol, side=close_side, quantity=p.quantity, order_type=OrderType.MARKET)
            resp = await paper_adapter.place_order(order)
            flattened.append({"symbol": p.symbol, "qty": p.quantity, "filled_price": resp.filled_price})
    current_positions.clear()
    logger.critical("EMERGENCY FLATTEN EXECUTED: %d orders cancelled, %d positions flattened", cancelled, len(flattened))
    return {
        "status": "flattened",
        "orders_cancelled": cancelled,
        "positions_flattened": flattened,
        "total_equity": await paper_adapter.get_equity(),
    }


@app.post("/emergency/reset")
async def emergency_reset():
    """De-arm emergency defense circuit breaker."""
    advisory_cache.set_emergency_defense(False)
    logger.info("EMERGENCY DEFENSE DE-ARMED / RESET")
    return {
        "status": "reset",
        "emergency_defense_active": advisory_cache.is_emergency_defense_active,
    }


@app.post("/api/telemetry/inactivity-gate/reset")
@app.post("/telemetry/inactivity-gate/reset")
@app.post("/inactivity-gate/reset")
async def reset_inactivity_gate():
    """Reset inactivity gate hysteresis and unfreeze entry gates for testing."""
    inactivity_gate._is_entry_allowed = True
    inactivity_gate._chop_detected = False
    inactivity_gate._recovery_start_time = None
    logger.info("INACTIVITY GATE RESET: Entry gate un-frozen / entries allowed")
    return {
        "status": "reset",
        "is_entry_allowed": True,
        "is_chop": False,
        "recovery_seconds_remaining": 0.0,
    }


class DossierIngestRequest(BaseModel):
    symbol: str = "BTC/USDC:USDC"
    dossier_text: str = ""
    file_path: str | None = None


@app.post("/api/telemetry/sentiment/dossier/ingest")
@app.post("/telemetry/sentiment/dossier/ingest")
@app.post("/sentiment/dossier/ingest")
@app.post("/trading/telemetry/sentiment/dossier/ingest")
async def ingest_sentiment_dossier(req: DossierIngestRequest):
    """Forensically audit and ingest an institutional research dossier.

    Accepts raw dossier text or a path to a markdown file in datasets/sentiment_research/.
    Extracts the 5 canonical factors, invalidation price, catalysts, and risks,
    and commits them to Redis so the trading hot path reads them in <0.05ms.
    """
    from quantioa.services.sentiment.service import SentimentService

    service = SentimentService(cache=sentiment_cache)

    dossier_content = req.dossier_text
    archive_path = None
    if not dossier_content.strip() and req.file_path:
        p = Path(req.file_path)
        if not p.exists():
            raise HTTPException(status_code=404, detail=f"Dossier file not found: {req.file_path}")
        dossier_content = p.read_text(encoding="utf-8")
        archive_path = str(p)
    elif not dossier_content.strip():
        # Check if latest file in datasets/sentiment_research exists
        ds_dir = Path("datasets/sentiment_research")
        if ds_dir.exists():
            md_files = sorted(ds_dir.glob("*.md"), key=os.path.getmtime, reverse=True)
            if md_files:
                dossier_content = md_files[0].read_text(encoding="utf-8")
                archive_path = str(md_files[0])
                logger.info("Ingesting latest dossier from %s", md_files[0])

    if not dossier_content.strip():
        raise HTTPException(status_code=400, detail="Empty dossier text and no valid file provided")

    try:
        parsed = await service.ingest_dossier(
            symbol=req.symbol,
            dossier_text=dossier_content,
            archive_path=archive_path,
        )
        return {
            "status": "success",
            "symbol": req.symbol,
            "score": parsed.get("score"),
            "confidence": parsed.get("confidence"),
            "invalidation_price": parsed.get("invalidation_price"),
            "factors": parsed.get("factors"),
            "summary": parsed.get("summary"),
            "headlines": parsed.get("headlines", []),
            "catalysts": parsed.get("catalysts", []),
            "risks": parsed.get("risks", []),
            "cached_at": parsed.get("_cached_at"),
            "archived_file": parsed.get("_archived_file"),
        }
    except Exception as e:
        logger.error("Dossier ingestion failed: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Dossier parsing failed: {e}")


@app.get("/api/telemetry/sentiment/{symbol:path}")
@app.get("/telemetry/sentiment/{symbol:path}")
@app.get("/sentiment/{symbol:path}")
@app.get("/trading/telemetry/sentiment/{symbol:path}")
async def get_cached_sentiment(symbol: str):
    """Get current cached sentiment for a symbol."""
    data = await sentiment_cache.get(symbol)
    if not data:
        return {
            "symbol": symbol,
            "available": False,
            "score": 0.0,
            "summary": "No cached sentiment found",
            "factors": {},
        }
    age = await sentiment_cache.get_age_seconds(symbol)
    return {
        "symbol": symbol,
        "available": True,
        "age_seconds": round(age, 1) if age is not None else 0.0,
        "sentiment": data,
    }


class DeepResearchTriggerRequest(BaseModel):
    symbol: str = "BTC/USDC:USDC"
    run_async: bool = False
    max_api_calls: int = 15


@app.post("/api/telemetry/sentiment/deep-research/trigger")
@app.post("/telemetry/sentiment/deep-research/trigger")
@app.post("/sentiment/deep-research/trigger")
@app.post("/trading/telemetry/sentiment/deep-research/trigger")
async def trigger_deep_research(req: DeepResearchTriggerRequest):
    """Trigger an autonomous recursive deep research session bounded by a 15-call budget.

    Probes macroeconomic yields, ETF issuer redemptions, corporate balance sheets,
    derivatives funding and liquidation geometry, and regulatory actions.
    Synthesizes a full markdown dossier and commits calibrated factor scores to Redis.
    """
    from quantioa.services.sentiment.deep_research.orchestrator import DeepResearchOrchestrator

    orchestrator = DeepResearchOrchestrator(cache=sentiment_cache)

    if req.run_async:
        asyncio.create_task(
            orchestrator.execute_session(symbol=req.symbol, max_api_calls=req.max_api_calls)
        )
        return {
            "status": "initiated",
            "symbol": req.symbol,
            "max_api_calls": req.max_api_calls,
            "message": "15-call deep research session launched in background. Check /api/telemetry/sentiment/{symbol} for live updates.",
        }

    try:
        result = await orchestrator.execute_session(
            symbol=req.symbol, max_api_calls=req.max_api_calls
        )
        return {
            "status": "success",
            "symbol": req.symbol,
            "score": result.get("score"),
            "confidence": result.get("confidence"),
            "invalidation_price": result.get("invalidation_price"),
            "factors": result.get("factors"),
            "summary": result.get("summary"),
            "headlines": result.get("headlines", []),
            "catalysts": result.get("catalysts", []),
            "risks": result.get("risks", []),
            "elapsed_seconds": result.get("_elapsed_seconds"),
            "total_calls": result.get("_total_api_calls"),
            "approx_tokens": result.get("_approx_tokens"),
            "archived_file": result.get("_archived_file"),
        }
    except Exception as e:
        logger.error("Deep research session failed: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Deep research failed: {e}")


# ── Terminal chart candles ──────────────────────────────────────────────────
_INTERVAL_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}


def _bucket_candles(ticks: list[dict], interval_seconds: int, limit: int) -> list[dict]:
    """Aggregate raw live ticks into OHLCV buckets (epoch-second timestamps)."""
    buckets: dict[int, dict] = {}
    for t in ticks:
        price = float(t.get("price") or 0.0)
        if price <= 0:
            continue
        ts = float(t.get("timestamp") or 0.0)
        bucket = int(ts // interval_seconds) * interval_seconds
        row = buckets.get(bucket)
        if row is None:
            buckets[bucket] = {
                "time": bucket,
                "open": price,
                "high": price,
                "low": price,
                "close": price,
                "volume": float(t.get("volume") or 0.0),
            }
        else:
            row["high"] = max(row["high"], price)
            row["low"] = min(row["low"], price)
            row["close"] = price
            row["volume"] += float(t.get("volume") or 0.0)
    return [buckets[k] for k in sorted(buckets)][-limit:]


_HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"
_INTERVAL_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000}
_candle_cache: dict[str, dict] = {}
CANDLE_CACHE_TTL_SECONDS = 55.0


async def _fetch_hyperliquid_candles(symbol: str, interval: str, limit: int) -> list[dict]:
    """Real OHLCV history from the Hyperliquid L1 (the venue) for chart backfill."""
    key = f"{symbol}|{interval}|{limit}"
    cached = _candle_cache.get(key)
    now = time.time()
    if cached and (now - cached["ts"]) < CANDLE_CACHE_TTL_SECONDS:
        return cached["candles"]

    coin = symbol.split("/")[0].upper()
    end_ms = int(now * 1000)
    start_ms = end_ms - _INTERVAL_MS[interval] * limit
    payload = {
        "type": "candleSnapshot",
        "req": {"coin": coin, "interval": interval, "startTime": start_ms, "endTime": end_ms},
    }
    async with httpx.AsyncClient(timeout=6.0) as client:
        resp = await client.post(_HYPERLIQUID_INFO_URL, json=payload)
        resp.raise_for_status()
        raw = resp.json()

    candles = [
        {
            "time": int(k["t"] // 1000),
            "open": float(k["o"]),
            "high": float(k["h"]),
            "low": float(k["l"]),
            "close": float(k["c"]),
            "volume": float(k["v"]),
        }
        for k in raw
        if isinstance(k, dict) and "t" in k
    ]
    _candle_cache[key] = {"ts": now, "candles": candles}
    return candles


@app.get("/api/telemetry/candles/{symbol:path}")
@app.get("/telemetry/candles/{symbol:path}")
@app.get("/candles/{symbol:path}")
async def get_candles(symbol: str, response: Response, interval: str = "1m", limit: int = 300):
    """OHLCV candles: real Hyperliquid history backfilled + live engine ticks overlaid."""
    response.headers["Cache-Control"] = "no-store"
    interval = interval if interval in _INTERVAL_SECONDS else "1m"
    interval_seconds = _INTERVAL_SECONDS[interval]
    limit = max(10, min(int(limit), 1000))

    try:
        backfill = await _fetch_hyperliquid_candles(symbol, interval, limit)
    except Exception as e:
        logger.debug("Hyperliquid backfill unavailable for %s: %s", symbol, e)
        backfill = []

    live = _bucket_candles(list(symbol_tick_history.get(symbol, ())), interval_seconds, limit)

    merged = {c["time"]: c for c in backfill}
    for c in live:
        prev = merged.get(c["time"])
        # Keep the exchange-reported volume when the live tick omits it.
        if prev and (c.get("volume") or 0) <= 0 and (prev.get("volume") or 0) > 0:
            c = {**c, "volume": prev["volume"]}
        merged[c["time"]] = c
    candles = [merged[t] for t in sorted(merged)][-limit:]

    if live and backfill:
        source = "hyperliquid+live"
    elif live:
        source = "live"
    elif backfill:
        source = "hyperliquid"
    else:
        source = "unavailable"

    return {
        "symbol": symbol,
        "interval": interval,
        "source": source,
        "candles": candles,
        "timestamp": time.time(),
    }


# ── Terminal market stats (24h change / funding / OI) ───────────────────────
_markets_cache: dict[str, object] = {"ts": 0.0, "payload": None}
MARKETS_CACHE_TTL_SECONDS = 10.0


async def _fetch_hyperliquid_markets(symbols: list[str]) -> dict:
    """Live per-asset market stats from the Hyperliquid L1 (one call for all assets)."""
    now = time.time()
    cached = _markets_cache["payload"]
    if cached is not None and (now - float(_markets_cache["ts"])) < MARKETS_CACHE_TTL_SECONDS:
        return cached

    async with httpx.AsyncClient(timeout=6.0) as client:
        resp = await client.post(_HYPERLIQUID_INFO_URL, json={"type": "metaAndAssetCtxs"})
        resp.raise_for_status()
        meta, ctxs = resp.json()

    index = {a.get("name"): i for i, a in enumerate(meta.get("universe", []))}
    markets: dict[str, dict] = {}
    for sym in symbols:
        i = index.get(sym.split("/")[0].upper())
        if i is None or i >= len(ctxs):
            continue
        c = ctxs[i]
        mark = float(c.get("markPx") or c.get("midPx") or 0)
        prev = float(c.get("prevDayPx") or 0)
        markets[sym] = {
            "mark": mark,
            "prev_day": prev,
            "change_24h_pct": round((mark - prev) / prev * 100, 2) if prev else None,
            "funding": float(c.get("funding") or 0),
            "open_interest": float(c.get("openInterest") or 0),
            "day_volume_usd": float(c.get("dayNtlVlm") or 0),
            "oracle": float(c.get("oraclePx") or 0),
        }

    payload = {"markets": markets, "timestamp": now}
    _markets_cache["ts"] = now
    _markets_cache["payload"] = payload
    return payload


@app.get("/api/telemetry/markets")
@app.get("/telemetry/markets")
@app.get("/markets")
async def get_markets():
    """Live 24h market stats for the tracked perpetuals."""
    try:
        return await _fetch_hyperliquid_markets(TRACKED_SYMBOLS)
    except Exception as e:
        logger.debug("Hyperliquid market stats unavailable: %s", e)
        return {"markets": {}, "timestamp": time.time()}


# ── Terminal news + per-ticker sentiment ────────────────────────────────────
_NEWS_KEYWORD_SYMBOLS = [
    (("btc", "bitcoin"), "BTC/USDC:USDC"),
    (("eth", "ethereum", "ether"), "ETH/USDC:USDC"),
    (("sol", "solana"), "SOL/USDC:USDC"),
]
_SENTIMENT_SYMBOLS = TRACKED_SYMBOLS


def _tag_article_symbols(text: str) -> list[str]:
    """Lightweight keyword tagging (the analyzer has no NER) mapping text → perp symbols."""
    lowered = (text or "").lower()
    return [sym for keys, sym in _NEWS_KEYWORD_SYMBOLS if any(k in lowered for k in keys)]


@app.get("/api/telemetry/news")
@app.get("/telemetry/news")
@app.get("/news")
async def get_news(symbols: str | None = None, limit: int = 30):
    """Article-level crypto news feed tagged with cached per-symbol sentiment."""
    limit = max(1, min(int(limit), 100))
    now = time.time()

    cache_age = now - float(_news_cache["ts"])
    if _news_cache["payload"] is None or cache_age >= NEWS_CACHE_TTL_SECONDS:
        try:
            import feedparser  # noqa: F401
        except ImportError:
            return {
                "available": False,
                "hint": "RSS parser unavailable; install feedparser in the trading-engine image.",
                "articles": [],
                "by_symbol": {},
            }
        from quantioa.services.sentiment.deep_research.search_provider import SearchProvider

        keywords = None
        if symbols:
            keywords = [s.strip().lower() for s in symbols.split(",") if s.strip()]
        try:
            provider = SearchProvider()
            _news_cache["payload"] = await provider.fetch_rss_headlines(keywords)
            _news_cache["ts"] = now
        except Exception as e:
            logger.warning("News feed fetch failed: %s", e)
            _news_cache["payload"] = []

    articles = list(_news_cache["payload"] or [])

    by_symbol: dict[str, dict] = {}
    for sym in _SENTIMENT_SYMBOLS:
        data = await sentiment_cache.get(sym)
        age = await sentiment_cache.get_age_seconds(sym)
        if not data:
            by_symbol[sym] = {"available": False, "score": 0.0}
            continue
        by_symbol[sym] = {
            "available": True,
            "score": float(data.get("score", 0.0)),
            "confidence": float(data.get("confidence", 0.0)),
            "stale": age is not None and age > 8 * 3600,
            "age_seconds": round(age, 1) if age is not None else 0.0,
            "summary": data.get("summary", ""),
            "catalysts": data.get("catalysts", []),
            "risks": data.get("risks", []),
            "factors": data.get("factors", {}),
        }

    tagged: list[dict] = []
    for item in articles[:limit]:
        tags = _tag_article_symbols(f"{item.get('title', '')} {item.get('snippet', '')}")
        primary = tags[0] if tags else None
        tagged.append({
            **item,
            "symbols": tags,
            "sentiment_score": by_symbol.get(primary, {}).get("score") if primary else None,
        })

    return {
        "available": True,
        "count": len(tagged),
        "articles": tagged,
        "by_symbol": by_symbol,
        "timestamp": now,
    }


if __name__ == "__main__":
    uvicorn.run("quantioa.services.trading.main:app", host="0.0.0.0", port=8002, reload=True)
