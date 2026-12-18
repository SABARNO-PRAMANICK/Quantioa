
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
from quantioa.db.crud import AuditTrailRepo, SentimentHistoryRepo

import orjson
from fastapi.responses import StreamingResponse
from quantioa.config import settings
from quantioa.engine.advisory import AdvisoryCache, AdvisoryState, DegradationLevel
from quantioa.engine.advisory_supervisor import AIAdvisorySupervisor
from quantioa.engine.advisor_mode import AdvisorManager, AdvisorProposal, ExecutionMode
from quantioa.engine.live_risk import LivePositionTracker, compute_volatility_sized_notional
from quantioa.engine.orderflow import OrderFlowTracker
from quantioa.engine.pathway_forecaster import PathwayForecaster
from quantioa.engine.swarm_orchestrator import SwarmOrchestrator
from quantioa.engine.strategy import AITradingStrategy
from quantioa.engine import trend_core
from quantioa.indicators.suite import StreamingIndicatorSuite
from quantioa.models.enums import TradeSide, OrderType, OrderStatus
from quantioa.models.types import Tick, Position, Order, TradeProposal
from quantioa.services.sentiment.cache import SentimentCache
from quantioa.broker.crypto_adapter import CryptoAdapter
from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.portfolio.manager import PortfolioManager
from quantioa.portfolio.universe import CRYPTO_PERP_ASSETS
from quantioa.risk.vault_engine import TwoTierVaultEngine, TradeOutcome
from quantioa.risk.inactivity_gate import InactivityGate, GateStatus
from quantioa.engine.shadow_tracker import CalibrationReport
from quantioa.qs_api.snn_filter import AdaptiveZScoreTrigger
from quantioa.risk.rate_governor import GeminiRateGovernor, RateGovernorDecision
from collections import Counter, deque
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
# Sentiment lives in the shared Redis DB 0 namespace (written by the sentiment
# service); the trading engine's own REDIS_URL points at DB 2, so the sentiment
# reader needs the dedicated URL or it silently reads the wrong database.
sentiment_cache: SentimentCache = SentimentCache(redis_url=os.environ.get("SENTIMENT_REDIS_URL"))
portfolio_manager: PortfolioManager = PortfolioManager()
advisory_cache: AdvisoryCache = AdvisoryCache()
advisory_supervisor: AIAdvisorySupervisor | None = None
_trading_redis_client = None
pathway_forecaster: PathwayForecaster = PathwayForecaster(
    refresh_seconds=int(os.environ.get("FORECAST_REFRESH_SECONDS", "720"))
)
advisor_manager: AdvisorManager = AdvisorManager(
    initial_mode=ExecutionMode(os.environ.get("EXECUTION_MODE", "ADVISOR").upper())
)
orderflow_tracker: OrderFlowTracker = OrderFlowTracker()
live_position_tracker: LivePositionTracker = LivePositionTracker()

# Phase 4 Two-Tier Vault Engine & Inactivity Gate
vault_engine: TwoTierVaultEngine = TwoTierVaultEngine(
    initial_capital=float(os.environ.get("INITIAL_CAPITAL", "100000.0")),
    floor_ratio=float(os.environ.get("VAULT_FLOOR_RATIO", "0.85")),
    sweep_fraction=float(os.environ.get("VAULT_SWEEP_FRACTION", "0.40")),
)


def _new_inactivity_gate() -> InactivityGate:
    """Inactivity gate with an env-tunable, live-paper-friendly hysteresis.

    The upstream default is a 6-hour lockout, which makes a short live session
    look completely dead. Default to 10 minutes (configurable via env).
    """
    return InactivityGate(
        adx_threshold=float(os.environ.get("INACTIVITY_GATE_ADX_THRESHOLD", "20.0")),
        hysteresis_seconds=float(os.environ.get("INACTIVITY_GATE_HYSTERESIS_SECONDS", "600")),
    )


inactivity_gate: InactivityGate = _new_inactivity_gate()

# Phase 3 & 5 Realistic Paper Trading Adapter & Shadow IS Tracker
# Fees mirror Hyperliquid's real schedule (0.015% maker / 0.045% taker per side);
# the previous defaults (-0.2bp "rebate" maker / 2.5bp taker) understated live
# costs massively — critical for any short-horizon strategy.
paper_adapter: PaperTradingAdapter = PaperTradingAdapter(
    initial_capital=float(os.environ.get("INITIAL_CAPITAL", "100000.0")),
    realistic_matching=True,
    maker_fee_rate=float(os.environ.get("MAKER_FEE_RATE", "0.00015")),
    taker_fee_rate=float(os.environ.get("TAKER_FEE_RATE", "0.00045")),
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

# Rolling 1-minute OHLCV bar-so-far per symbol. Venue ticks are pure price
# snapshots (open/high/low/volume arrive as 0), so bar-based indicators
# (ADX / ATR / Keltner / VWAP / OBV) are fed a synthesized intraminute bar
# built from live prices plus real volume from public trade prints.
_minute_bars: dict[str, dict] = {}
_minute_volume: dict[str, tuple[int, float]] = {}

# Tracked perpetual symbols (dashboard universe) + on-demand LRU symbols (cap 20)
TRACKED_SYMBOLS = ["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC"]
_ACTIVE_SYMBOLS_CAP = 20
_active_subscribed_symbols: dict[str, float] = {s: 0.0 for s in TRACKED_SYMBOLS}


def _get_stream_symbols() -> list[str]:
    return list(dict.fromkeys([*TRACKED_SYMBOLS, *_active_subscribed_symbols.keys()]))


async def _ensure_symbol_subscribed(symbol: str) -> None:
    """Register a symbol for live streaming and notify data-service via Redis Pub/Sub."""
    if not symbol or not symbol.endswith("/USDC:USDC"):
        return
    now = time.time()
    is_new = symbol not in _active_subscribed_symbols
    _active_subscribed_symbols[symbol] = now

    # LRU evict oldest non-core symbol if above cap
    while len(_active_subscribed_symbols) > _ACTIVE_SYMBOLS_CAP:
        candidates = [s for s in _active_subscribed_symbols if s not in TRACKED_SYMBOLS]
        if not candidates:
            break
        oldest = min(candidates, key=lambda s: _active_subscribed_symbols[s])
        _active_subscribed_symbols.pop(oldest, None)

    if is_new and symbol not in TRACKED_SYMBOLS:
        try:
            import redis.asyncio as aioredis
            redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
            client = aioredis.from_url(redis_url, decode_responses=True)
            try:
                await client.publish("market:subscribe", json.dumps({"symbol": symbol}))
            finally:
                await client.aclose()
        except Exception as exc:
            logger.debug("Redis market:subscribe publish skipped for %s: %s", symbol, exc)

# Short-lived in-process cache for the aggregated news feed widget
_news_cache: dict[str, object] = {"ts": 0.0, "payload": None}
NEWS_CACHE_TTL_SECONDS = 90.0

# Evaluable sentiment history persistence (TimescaleDB/Postgres)
_sentiment_history_seen: dict[str, float] = {}
_sentiment_history_task: asyncio.Task | None = None
SENTIMENT_HISTORY_INTERVAL_SECONDS = 300.0


async def _sentiment_history_loop() -> None:
    """Persist a sentiment_history row whenever NEW sentiment lands in the cache.

    Captures the 6-hourly sentiment-service refresh and manual deep research
    without hammering the DB — it only writes when a symbol's cached_at advances.
    """
    from quantioa.db.engine import get_session_factory

    factory = get_session_factory()
    while True:
        try:
            global_news = _news_cache.get("market") or {}
            for sym in TRACKED_SYMBOLS:
                data = await sentiment_cache.get(sym)
                if not data:
                    continue
                cached_at = float(data.get("_cached_at") or 0.0)
                if cached_at <= _sentiment_history_seen.get(sym, 0.0):
                    continue
                _sentiment_history_seen[sym] = cached_at
                try:
                    async with factory() as db:
                        await SentimentHistoryRepo.record(
                            db,
                            symbol=sym,
                            score=float(data.get("score", 0.0)),
                            confidence=float(data.get("confidence", 0.0)),
                            tone_avg=float(global_news.get("tone_avg", 0.0) or 0.0),
                            geo_score=float(global_news.get("geo_score", 0.0) or 0.0),
                            source="cache_sync",
                            summary=str(data.get("summary", "")),
                            factors=data.get("factors"),
                            payload={
                                "materiality": data.get("materiality", {}),
                                "global_news": global_news,
                            },
                        )
                        await db.commit()
                    logger.info("Sentiment history recorded for %s", sym)
                except Exception as e:
                    logger.warning("Sentiment history write failed for %s: %s", sym, e)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning("Sentiment history loop error: %s", e)
        await asyncio.sleep(SENTIMENT_HISTORY_INTERVAL_SECONDS)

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
    """Execute a swarm proposal via existing broker execution path (or queue in ADVISOR mode)."""
    capital_per_trade = float(os.environ.get("SWARM_CAPITAL_PER_TRADE", "10000"))
    try:
        if advisor_manager.is_advisor_mode:
            await _build_advisor_proposal(
                symbol=proposal.symbol,
                side=proposal.action,
                notional_usd=capital_per_trade,
                current_price=proposal.entry_price,
                source="SWARM",
            )
            return True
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
    global advisory_supervisor, _trading_redis_client, _sentiment_history_task
    global _feed_watchdog_task
    
    # 1. Connect to Sentiment Cache & Advisory Cache
    await sentiment_cache.connect()
    try:
        import redis.asyncio as aioredis
        _trading_redis_client = aioredis.from_url(settings.redis_url, decode_responses=True)
        advisory_cache._redis = _trading_redis_client
    except Exception as e:
        logger.warning("Could not connect AdvisoryCache to Redis: %s", e)

    # Cold start: discard any AI advisory/deliberation state left over from a previous
    # run so the dashboard never shows cached output from an earlier session.
    # Market data, streaming indicators and the news/sentiment caches are untouched.
    recent_ai_deliberations.clear()
    try:
        await advisory_cache.clear(TRACKED_SYMBOLS)
    except Exception as e:
        logger.warning("Could not clear advisory cache on startup: %s", e)

    # 2. Start Asynchronous AI Advisory Supervisor (Phase 0 Decoupled Loop)
    tracked_symbols = ["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC"]
    sync_interval = float(os.environ.get("ADVISORY_SYNC_INTERVAL", "60.0"))
    advisory_supervisor = AIAdvisorySupervisor(
        symbols=tracked_symbols,
        advisory_cache=advisory_cache,
        sync_interval_seconds=sync_interval,
    )

    def get_live_indicators(sym: str) -> dict[str, Any]:
        suite = indicator_suites.get(sym)
        of_snap = orderflow_tracker.get_snapshot(sym, include_bars=0)
        cached_fc = pathway_forecaster._cache.get((sym, "1m"))
        rvol = float(cached_fc.rvol) if cached_fc else 1.0
        sweeps = of_snap.get("recent_sweeps") or []
        latest_sweep = sweeps[-1]["side"] if sweeps else "NONE"
        of_fields = {
            "cvd_5m_slope": float(of_snap.get("cvd_5m_slope") or 0.0),
            "obi": float(of_snap.get("obi") or 0.0),
            "buy_ratio": float(of_snap.get("buy_ratio") if of_snap.get("buy_ratio") is not None else 0.5),
            "divergence": of_snap.get("divergence") or "NONE",
            "latest_sweep": latest_sweep,
            "rvol": rvol,
        }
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
                "price": suite.last_price,
                "close": suite.last_price,
                "market_regime": "BULLISH" if snap.ema_9 > snap.ema_21 else "BEARISH" if snap.ema_9 < snap.ema_21 else "NEUTRAL",
                **of_fields,
            }
        px = float(paper_adapter._prices.get(sym) or 0.0)
        return {
            "price": px,
            "close": px,
            "market_regime": "NEUTRAL",
            **of_fields,
        }
        return {}

    advisory_supervisor.set_indicator_getter(get_live_indicators)
    # The AI advisory supervisor is started only while a live paper session is
    # active (see start_session / stop_session) so the engine truly idles when stopped.

    # Persist an evaluable sentiment time series (writes only when new sentiment lands).
    _sentiment_history_task = asyncio.create_task(_sentiment_history_loop())

    # Market-data feed watchdog: freeze entries if ticks stop arriving.
    _feed_watchdog_task = asyncio.create_task(_feed_watchdog_loop())

    # Build the cumulative track record from prior session summaries (first run only).
    _seed_track_record()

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
    
    # 4. Start Kafka Consumer with high-speed orjson binary deserialization.
    # Kafka may still be booting when the engine comes up (host reboot / stack
    # restart) — a transient refusal must never leave the hot path headless, so
    # retry with backoff instead of degrading permanently to standalone mode.
    for attempt in range(1, 121):
        try:
            kafka_consumer = AIOKafkaConsumer(
                "market_data",
                bootstrap_servers=settings.kafka_bootstrap_servers,
                value_deserializer=orjson.loads,
            )
            await kafka_consumer.start()
            break
        except Exception as e:
            kafka_consumer = None
            if attempt in (1, 5, 20, 60):
                logger.warning("Kafka consumer connect attempt %d failed (%s); retrying", attempt, e)
            if attempt >= 120:
                logger.error(
                    "Kafka consumer could not start after 120 attempts (%s); running in standalone/test mode", e
                )
            else:
                await asyncio.sleep(5.0)

    if kafka_consumer is not None:
        logger.info("Trading Engine started. Listening for ticks in decoupled hot-path mode...")
        asyncio.create_task(process_ticks())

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
    if _sentiment_history_task and not _sentiment_history_task.done():
        _sentiment_history_task.cancel()
        with suppress(asyncio.CancelledError):
            await _sentiment_history_task
    if _feed_watchdog_task and not _feed_watchdog_task.done():
        _feed_watchdog_task.cancel()
        with suppress(asyncio.CancelledError):
            await _feed_watchdog_task
    logger.info("Trading Engine stopped.")


app = FastAPI(title="Quantioa Trading Engine", version="0.1.0", lifespan=lifespan)

async def _execute_trade(
    symbol: str, side: str, capital_allocation: float, current_price: float,
    trajectory_id: str | None = None,
):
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
        if active_live_collector and trajectory_id is not None:
            try:
                active_live_collector.record_order_execution(
                    trade_id=getattr(resp, "order_id", str(uuid.uuid4())),
                    side=side,
                    entry_price=resp.filled_price,
                    position_size_usd=capital_allocation,
                    quantity=qty,
                    kelly_fraction=vault_engine.state.active_kelly,
                    trajectory_id=trajectory_id,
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


def _bar_so_far(symbol: str, ts: float, price: float) -> dict:
    """Rolling 1-minute OHLC-so-far for a symbol (live market state — sessions never reset it)."""
    bucket = int(ts) // 60
    bar = _minute_bars.get(symbol)
    if bar is None or bar["bucket"] != bucket:
        bar = {"bucket": bucket, "open": price, "high": price, "low": price}
        _minute_bars[symbol] = bar
    else:
        bar["high"] = max(bar["high"], price)
        bar["low"] = min(bar["low"], price)
    return bar


def _accumulate_trade_volume(symbol: str, ts: float, quantity: float) -> None:
    """Fold real venue trade prints into the rolling 1-minute volume."""
    if not quantity or quantity <= 0:
        return
    bucket = int(ts) // 60
    current = _minute_volume.get(symbol)
    if current and current[0] == bucket:
        _minute_volume[symbol] = (bucket, current[1] + float(quantity))
    else:
        _minute_volume[symbol] = (bucket, float(quantity))


# ── Position management: signed book, hard caps, churn guards, risk exits ─────
# The paper adapter nets same-side orders into size, so position changes MUST be
# sent as the DELTA between current and target signed notional. Sending absolute
# "close" orders (the old SELL branch) silently ADDS to shorts and stacked
# exposure to ~2.2x leverage with no stops — the live_paper_run_15 loss.
POSITION_STOP_LOSS_PCT = float(os.environ.get("POSITION_STOP_LOSS_PCT", "0.0075"))
POSITION_TAKE_PROFIT_PCT = float(os.environ.get("POSITION_TAKE_PROFIT_PCT", "0.02"))
MIN_ORDER_INTERVAL_SECONDS = float(os.environ.get("MIN_ORDER_INTERVAL_SECONDS", "300"))
MIN_ORDER_NOTIONAL_USD = float(os.environ.get("MIN_ORDER_NOTIONAL_USD", "250"))
# Rebalance dead-band: don't chase small target drift (e.g., a $300 top-up on a
# $50k position just donates fees). Only rebalance when the delta exceeds this
# fraction of the target. Full exits are always executed exactly.
REBALANCE_DEADBAND_PCT = float(os.environ.get("REBALANCE_DEADBAND_PCT", "0.05"))
MAX_SYMBOL_EXPOSURE_PCT = float(os.environ.get("MAX_SYMBOL_EXPOSURE_PCT", "0.15"))

_last_order_ts: dict[str, float] = {}

# ── Strategy mode + maker execution + trend core ─────────────────────────────
# STRATEGY_MODE: "trend_8h" runs the validated slow-trend ensemble (Experiment 2)
# with maker-first execution; "ai_decoupled" runs the legacy 1m AI decision path.
STRATEGY_MODE = os.environ.get("STRATEGY_MODE", "ai_decoupled").strip().lower()
# Half-size default: Sharpe is size-invariant, so scaling down halves whipsaw
# pain / drawdown without touching the edge — the product-friendly posture.
TREND_MAX_SYMBOL_EXPOSURE_PCT = float(os.environ.get("TREND_MAX_SYMBOL_EXPOSURE_PCT", "0.25"))
MAKER_TIMEOUT_SECONDS = float(os.environ.get("MAKER_TIMEOUT_SECONDS", "90"))
TREND_STOP_LOSS_PCT = float(os.environ.get("TREND_STOP_LOSS_PCT", "0.05"))

# ── Automatic kill switch: hard de-risking when drawdown limits breach ───────
KILL_SWITCH_MAX_DRAWDOWN_PCT = float(os.environ.get("KILL_SWITCH_MAX_DRAWDOWN_PCT", "0.05"))
KILL_SWITCH_MAX_SESSION_LOSS_PCT = float(os.environ.get("KILL_SWITCH_MAX_SESSION_LOSS_PCT", "0.03"))
_kill_switch_triggered: bool = False
_kill_switch_reason: str = ""
_last_finished_collector: "TrajectoryCollector | None" = None

# ── Feed freshness guard: a silent market-data feed must never go unnoticed ──
FEED_STALENESS_SECONDS = float(os.environ.get("FEED_STALENESS_SECONDS", "90"))
_last_tick_wall_ts: float = 0.0
_feed_stale_freeze: bool = False
_feed_watchdog_task: asyncio.Task | None = None

_trend_last_boundary: int = -1
_pending_maker: dict[str, dict] = {}
_trend_last_plans: dict[str, dict] = {}

# ── Cumulative track record across sessions (manual START/END runs) ──────────
_TRACK_RECORD_PATH = Path("datasets/live_paper/track_record.json")


def _append_track_record(account: dict) -> None:
    """Append one finished session to the cumulative track-record file."""
    try:
        entries = []
        if _TRACK_RECORD_PATH.exists():
            entries = json.loads(_TRACK_RECORD_PATH.read_text())
            if not isinstance(entries, list):
                entries = []
        p = account.get("performance") or {}
        entries.append({
            "session_id": account.get("session_id"),
            "stopped_at": account.get("stopped_at"),
            "equity": p.get("total_equity"),
            "total_pnl": p.get("total_pnl"),
            "roi_pct": p.get("roi_pct"),
            "fees": p.get("total_fees_paid"),
            "trades_closed": p.get("trades_closed"),
            "wins": p.get("wins"),
            "losses": p.get("losses"),
            "kill_switch": account.get("kill_switch"),
        })
        _TRACK_RECORD_PATH.write_text(json.dumps(entries, indent=2))
    except Exception as exc:
        logger.warning("Track record append failed: %s", exc)


def _seed_track_record() -> None:
    """Seed the track record from existing per-session summary files on first run."""
    if _TRACK_RECORD_PATH.exists():
        return
    entries = []
    for path in sorted(Path("datasets/live_paper").glob("*_run_*.summary.json")):
        try:
            data = json.loads(path.read_text())
            p = data.get("performance") or {}
            entries.append({
                "session_id": data.get("session_id"),
                "stopped_at": data.get("stopped_at"),
                "equity": p.get("total_equity"),
                "total_pnl": p.get("total_pnl"),
                "roi_pct": p.get("roi_pct"),
                "fees": p.get("total_fees_paid"),
                "trades_closed": p.get("trades_closed"),
                "wins": p.get("wins"),
                "losses": p.get("losses"),
                "kill_switch": data.get("kill_switch"),
            })
        except Exception:
            continue
    if entries:
        try:
            entries.sort(key=lambda e: e.get("stopped_at") or 0.0)
            _TRACK_RECORD_PATH.write_text(json.dumps(entries, indent=2))
            logger.info("Seeded track record with %d historical session summaries", len(entries))
        except Exception as exc:
            logger.warning("Track record seed failed: %s", exc)


def _signed_notional(symbol: str, price: float) -> float:
    """Current paper position as signed notional (+long / -short), 0.0 when flat."""
    pos = paper_adapter._positions.get(symbol)
    if pos is None or price <= 0:
        return 0.0
    sign = 1.0 if pos.side in ("LONG", "BUY") else -1.0
    return sign * pos.quantity * price


async def _try_maker_order(
    symbol: str, side: str, notional: float, price: float,
    trajectory_id: str | None = None,
) -> dict | None:
    """Place a passive limit at the touch (maker rebate) when depth allows.

    Returns a pending-attempt marker, or None when the book is too thin / missing
    so the caller crosses instead.
    """
    bbo = order_book_bbo.get(symbol) or {}
    if side == "BUY":
        px, levels = bbo.get("best_bid"), bbo.get("bids") or []
    else:
        px, levels = bbo.get("best_ask"), bbo.get("asks") or []
    if not px or not levels:
        return None
    # Size from the MARK price used to compute the delta (not the touch price):
    # sizing off the touch makes closes batch slightly over/under the position and
    # leaves dust positions (observed: ETH dust long after a maker close).
    qty = notional / float(price)
    top_size = float(levels[0][1]) if levels and levels[0] else 0.0
    if top_size < qty * 1.5:
        return None
    order = Order(
        symbol=symbol,
        side=TradeSide.LONG if side == "BUY" else TradeSide.SHORT,
        quantity=qty,
        price=float(px),
        order_type=OrderType.LIMIT,
    )
    resp = await paper_adapter.place_order(order)
    if resp is not None and getattr(resp, "status", None) == OrderStatus.NEW:
        _pending_maker[symbol] = {
            "order_id": resp.order_id,
            "side": side,
            "notional": notional,
            "deadline": time.time() + MAKER_TIMEOUT_SECONDS,
            "trajectory_id": trajectory_id,
        }
        return {"pending": True, "order_id": resp.order_id}
    return None


async def _resolve_pending_maker(symbol: str, price: float) -> None:
    """Complete maker attempts: link fills to their signal record; cancel + cross on timeout."""
    state = _pending_maker.get(symbol)
    if not state:
        return
    order_id = state["order_id"]
    if order_id not in paper_adapter._resting_orders:
        _pending_maker.pop(symbol, None)  # filled by the queue simulator (or cancelled)
        filled = next(
            (o for o in paper_adapter._orders if o.order_id == order_id and o.status == "FILLED"),
            None,
        )
        if filled is not None and active_live_collector and state.get("trajectory_id"):
            try:
                active_live_collector.record_order_execution(
                    trade_id=order_id,
                    side=state["side"],
                    entry_price=float(filled.price),
                    position_size_usd=float(filled.quantity) * float(filled.price),
                    quantity=float(filled.quantity),
                    trajectory_id=state.get("trajectory_id"),
                )
            except Exception as exc:
                logger.debug("Maker fill linkage failed: %s", exc)
        return
    if time.time() >= state["deadline"]:
        await paper_adapter.cancel_order(order_id)
        _pending_maker.pop(symbol, None)
        logger.info("MAKER timeout for %s (%s) — crossing with taker order", symbol, order_id)
        await _execute_trade(symbol, state["side"], state["notional"], price,
                             trajectory_id=state.get("trajectory_id"))


async def _feed_watchdog_loop() -> None:
    """Freeze entries + shout loudly if the market-data feed goes silent.

    Ticks drive marks, stops and rebalances; a dead feed makes the engine blind.
    Entries are frozen (L4) while stale and re-armed automatically on recovery.
    """
    global _feed_stale_freeze
    while True:
        try:
            await asyncio.sleep(15.0)
            last = _last_tick_wall_ts
            age = (time.time() - last) if last else 1e9
            if last and age > FEED_STALENESS_SECONDS:
                if not _feed_stale_freeze:
                    _feed_stale_freeze = True
                    advisory_cache.set_emergency_defense(True)
                    logger.critical(
                        "🛑 MARKET DATA FEED STALE (%.0fs without ticks) — entries frozen. "
                        "Check the data-service WebSocket feed.", age,
                    )
            elif _feed_stale_freeze and age < 30.0:
                _feed_stale_freeze = False
                advisory_cache.set_emergency_defense(False)
                logger.warning(
                    "Market data feed recovered (%.0fs since last tick) — entries re-armed.", age,
                )
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Feed watchdog error: %s", exc)


async def _kill_switch_flatten(reason: str) -> None:
    """Cancel working orders and flatten every paper position (all symbols)."""
    for sym in TRACKED_SYMBOLS:
        px = paper_adapter._prices.get(sym) or 0.0
        pending = _pending_maker.pop(sym, None)
        if pending:
            try:
                await paper_adapter.cancel_order(pending["order_id"])
            except Exception:
                pass
        if px <= 0:
            continue
        if paper_adapter._positions.get(sym) is not None:
            try:
                await _reconcile_position(sym, 0.0, px, force=True)
            except Exception as exc:
                logger.error("Kill-switch flatten failed for %s: %s", sym, exc)
        current_positions.pop(sym, None)
        live_position_tracker.clear(sym)


async def _kill_switch_check(equity: float) -> None:
    """Halt new entries + flatten when drawdown / session-loss limits breach."""
    global _kill_switch_triggered, _kill_switch_reason
    if _kill_switch_triggered or equity <= 0:
        return
    peak = vault_engine.state.peak_equity or equity
    drawdown = (peak - equity) / peak if peak > 0 else 0.0
    base = paper_adapter.initial_capital or equity
    session_loss = max(0.0, (base - equity) / base) if base > 0 else 0.0
    reason = None
    if KILL_SWITCH_MAX_DRAWDOWN_PCT > 0 and drawdown >= KILL_SWITCH_MAX_DRAWDOWN_PCT:
        reason = f"equity drawdown {drawdown*100:.2f}% >= limit {KILL_SWITCH_MAX_DRAWDOWN_PCT*100:.2f}%"
    elif KILL_SWITCH_MAX_SESSION_LOSS_PCT > 0 and session_loss >= KILL_SWITCH_MAX_SESSION_LOSS_PCT:
        reason = f"session loss {session_loss*100:.2f}% >= limit {KILL_SWITCH_MAX_SESSION_LOSS_PCT*100:.2f}%"
    if reason is None:
        return
    _kill_switch_triggered = True
    _kill_switch_reason = reason
    logger.critical("🛑 KILL SWITCH TRIGGERED: %s — flattening all positions and freezing entries", reason)
    advisory_cache.set_emergency_defense(True)
    await _kill_switch_flatten(reason)


def _compute_signal_eval(collector) -> dict:
    """Edge statistics for live signals vs their recorded forward returns."""
    records = list(collector._records.values()) if collector else []

    def _fwd(r, key: str):
        v = (r.ex_post_outcomes.forward_returns or {}).get(key)
        if v is None:
            return None
        sign = -1.0 if r.multi_agent_deliberation.final_pm_decision in ("SELL", "SHORT") else 1.0
        return sign * float(v)

    scoreable = [
        r for r in records
        if any(_fwd(r, k) is not None for k in ("t_1m_pct", "t_5m_pct", "t_15m_pct", "t_1h_pct"))
    ]

    def _stats(rows) -> dict:
        out: dict = {"n": len(rows)}
        for h in ("t_1m_pct", "t_5m_pct", "t_15m_pct", "t_1h_pct"):
            vals = [v for v in (_fwd(r, h) for r in rows) if v is not None]
            if vals:
                out[f"mean_{h}"] = round(sum(vals) / len(vals), 4)
                out[f"hit_{h}"] = round(100.0 * sum(1 for v in vals if v > 0) / len(vals), 1)
        mfes = [r.ex_post_outcomes.max_favorable_excursion_pct for r in rows]
        maes = [r.ex_post_outcomes.max_adverse_excursion_pct for r in rows]
        if mfes:
            out["mean_mfe_pct"] = round(sum(mfes) / len(mfes), 4)
            out["mean_mae_pct"] = round(sum(maes) / len(maes), 4)
        return out

    groups: dict[str, list] = {}
    for r in scoreable:
        key = f"{r.multi_agent_deliberation.final_pm_decision}|{r.llm_interaction.route_id}"
        groups.setdefault(key, []).append(r)

    calib = []
    for lo, hi in ((0.0, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 1.01)):
        rows = [r for r in scoreable
                if lo < float(r.multi_agent_deliberation.technical_confidence or 0.0) <= hi]
        if rows:
            calib.append({"bucket": f"{lo:.2f}-{hi:.2f}", **_stats(rows)})

    return {
        "session_id": getattr(collector, "session_id", None),
        "coverage": {"records": len(records), "scoreable": len(scoreable)},
        "by_signal": {k: _stats(v) for k, v in sorted(groups.items())},
        "by_confidence": calib,
    }


async def _run_trend_rebalance(equity: float) -> None:
    """Recompute 8h trend targets for all tracked symbols and reconcile (maker-first)."""
    for sym in TRACKED_SYMBOLS:
        try:
            candles = await _fetch_hyperliquid_candles(sym, "1h", 1000)
        except Exception as exc:
            logger.warning("Trend data unavailable for %s: %s", sym, exc)
            continue
        px = paper_adapter._prices.get(sym) or ((candles[-1]["close"]) if candles else 0.0)
        if not candles or px <= 0:
            logger.warning(
                "Trend rebalance skipped for %s: no candle data (candles=%d, px=%s)",
                sym, len(candles or []), px,
            )
            continue
        daily: list[dict] = []
        try:
            daily = await _fetch_hyperliquid_candles(sym, "1d", 250)
        except Exception as exc:
            logger.warning("Daily candles unavailable for %s (long-trend filter skipped): %s", sym, exc)
        plan = trend_core.compute_target(sym, candles, equity, px, TREND_MAX_SYMBOL_EXPOSURE_PCT,
                                         candles_1d=daily)

        # Scoreable signal record (forward returns, MFE/MAE, fill linkage, settlement)
        signal_side = "BUY" if plan["target"] > 0 else ("SELL" if plan["target"] < 0 else None)
        traj_id = None
        if signal_side and active_live_collector and live_session_info["is_active"]:
            try:
                traj = QuantioaTrajectoryRecord(
                    session_id=active_live_collector.session_id,
                    scenario_name="live_paper",
                    symbol=sym,
                    timeframe="8h",
                    timestamp_ns=int(time.time() * 1_000_000_000),
                    timestamp_iso=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    market_snapshot=MarketSnapshot(
                        current_price=px,
                        indicators={"ensemble_signal": plan["signal"],
                                    "vol_scale": plan["vol_scale"],
                                    "realized_vol": plan["realized_vol"],
                                    "target_notional": plan["target"]},
                        microstructure={"mode": "trend_8h", "bars_8h": plan["bars"]},
                        macro_sentiment={"sentiment_score": 0.0},
                    ),
                    llm_interaction=LLMInteraction(
                        agent_role="trend_core",
                        deployed_model="trend_8h_ensemble",
                        route_id="TREND_8H",
                        raw_response_text=f"ensemble={plan['signal']:+.2f} vol={plan['realized_vol']:.2%}",
                    ),
                    multi_agent_deliberation=MultiAgentDeliberation(
                        technical_proposed_signal=signal_side,
                        technical_confidence=round(abs(plan["signal"]), 2),
                        risk_multiplier=1.0,
                        final_pm_decision=signal_side,
                    ),
                    trade_execution=TradeExecution(side=signal_side, entry_price=px),
                )
                active_live_collector.register(traj)
                traj_id = traj.trajectory_id
            except Exception as exc:
                logger.debug("Trend trajectory record failed: %s", exc)

        had_pos = paper_adapter._positions.get(sym)
        result = await _reconcile_position(sym, plan["target"], px, prefer_maker=True,
                                           trajectory_id=traj_id)
        if (plan["target"] == 0.0 and had_pos is not None
                and active_live_collector and live_session_info["is_active"]):
            pnl_usd = had_pos.unrealized_pnl(px)
            active_live_collector.settle_trade(
                trade_id=f"TREND-CLOSE-{sym}-{int(time.time())}",
                exit_price=px,
                pnl_usd=pnl_usd,
                pnl_pct=(pnl_usd / max(had_pos.entry_price * had_pos.quantity, 1e-9)) * 100.0,
                exit_reason="TREND_FLAT",
                exit_time=time.time(),
                symbol=sym,
            )
        logger.info(
            "TREND-8h %s: signal=%+.2f vol=%.1f%% scale=%.2f bars=%d target=$%+.0f -> %s",
            sym, plan["signal"], plan["realized_vol"] * 100, plan["vol_scale"], plan["bars"],
            plan["target"],
            "pending-maker" if (result or {}).get("pending") else ((result or {}).get("side") or "no-change"),
        )
        _trend_last_plans[sym] = {
            "at": time.time(),
            "signal": round(plan["signal"], 3),
            "adx": plan.get("adx"),
            "long_trend": plan.get("long_trend"),
            "realized_vol": round(plan["realized_vol"], 4),
            "target": round(plan["target"], 2),
            "result": "pending-maker" if (result or {}).get("pending") else ((result or {}).get("side") or "no-change"),
        }


async def _reconcile_position(
    symbol: str, target_notional: float, price: float, *, force: bool = False,
    trajectory_id: str | None = None, prefer_maker: bool = False,
) -> dict | None:
    """Move the paper position toward ``target_notional`` with ONE delta order.

    Returns a summary dict when an order was placed/sent, else None (already on
    target, within the minimum delta, or throttled). Exits (target 0) and risk
    exits (``force=True``) bypass the churn cooldown — reducing risk is never
    delayed. ``prefer_maker`` tries the passive queue first (rebate) and falls
    back to crossing when the book is thin.
    """
    stale = _pending_maker.pop(symbol, None)
    if stale is not None:
        try:
            await paper_adapter.cancel_order(stale["order_id"])
        except Exception:
            pass
    current = _signed_notional(symbol, price)
    delta = target_notional - current
    if target_notional != 0.0:
        min_delta = max(MIN_ORDER_NOTIONAL_USD, abs(target_notional) * REBALANCE_DEADBAND_PCT)
    else:
        min_delta = MIN_ORDER_NOTIONAL_USD
    if abs(delta) < min_delta:
        return None
    if not force and target_notional != 0.0:
        now = time.time()
        if (now - _last_order_ts.get(symbol, 0.0)) < MIN_ORDER_INTERVAL_SECONDS:
            return None
    side = "BUY" if delta > 0 else "SELL"
    _last_order_ts[symbol] = time.time()
    if advisor_manager.is_advisor_mode and not force and target_notional != 0.0:
        await _build_advisor_proposal(
            symbol=symbol,
            side=side,
            notional_usd=abs(delta),
            current_price=price,
            source="STRATEGY_SIGNAL",
        )
        return {"side": side, "notional": abs(delta), "target": target_notional,
                "resp": None, "advisor_pending": True}
    if prefer_maker and not force:
        maker = await _try_maker_order(symbol, side, abs(delta), price, trajectory_id=trajectory_id)
        if maker is not None:
            return {"side": side, "notional": abs(delta), "target": target_notional,
                    "resp": None, "pending": True}
    resp = await _execute_trade(symbol, side, abs(delta), price, trajectory_id=trajectory_id)
    return {"side": side, "notional": abs(delta), "target": target_notional, "resp": resp}


async def process_ticks():
    """Consume market events from Kafka and feed them to strategies, vault, and adapter."""
    global _trend_last_boundary, _last_tick_wall_ts
    if not kafka_consumer:
        return

    try:
        async for msg in kafka_consumer:
            _last_tick_wall_ts = time.time()
            data = msg.value or {}
            event_type = data.get("event_type", "tick")
            symbol = data.get("symbol")
            if not symbol:
                continue

            # Route L2 Order Book events to PaperTradingAdapter + OrderFlowTracker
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
                orderflow_tracker.on_book(symbol, bids, asks, ts=float(ts))
                continue

            # Route Public Trade events to PaperTradingAdapter + OrderFlowTracker
            if event_type == "trade" or ("price" in data and "side" in data and "quantity" in data and event_type != "tick"):
                paper_adapter.on_public_trade(data)
                trade_ts = float(data.get("timestamp") or time.time())
                trade_qty = float(data.get("quantity") or 0.0)
                trade_px = float(data.get("price") or 0.0)
                trade_side = str(data.get("side") or "buy")
                _accumulate_trade_volume(symbol, trade_ts, trade_qty)
                sweep = orderflow_tracker.on_trade(symbol, price=trade_px, size=trade_qty, side=trade_side, ts=trade_ts)
                if sweep:
                    # Major sweep event -> force forecast roll-forward on next check
                    pathway_forecaster._cache.pop((symbol, "1m"), None)
                continue

            # --- Latency Tracking ---
            t1_ns = time.time_ns()
            t0_ns = data.get("_t0_kafka_in_ns", data.get("_t1_ingest_ns", t1_ns))
            latency_ms = (t1_ns - t0_ns) / 1_000_000.0

            if latency_ms > 25.0:
                logger.warning("High Latency Detected for %s: %.2f ms (Budget: <25ms)", symbol, latency_ms)
            else:
                logger.debug("Tick Latency for %s: %.2f ms", symbol, latency_ms)

            # Build full Tick. Venue ticks are price snapshots: open/high/low/volume
            # arrive as 0. Use venue OHLCV when present; otherwise synthesize from the
            # rolling 1-minute bar-so-far so bar-based indicators (ADX/ATR/Keltner/
            # VWAP/OBV) see real ranges and real volume instead of decaying to zero
            # (the root cause of the permanently-locked inactivity gate).
            tick_ts = float(data.get("timestamp") or 0.0) or time.time()
            venue_high = float(data.get("high") or 0.0)
            venue_low = float(data.get("low") or 0.0)
            if venue_high > 0.0 and venue_low > 0.0:
                bar_open = float(data.get("open") or 0.0)
                bar_high = venue_high
                bar_low = venue_low
                bar_volume = float(data.get("volume") or 0.0)
            else:
                bar = _bar_so_far(symbol, tick_ts, float(data.get("close") or 0.0))
                bar_open = bar["open"]
                bar_high = bar["high"]
                bar_low = bar["low"]
                vol_entry = _minute_volume.get(symbol)
                bar_volume = vol_entry[1] if vol_entry and vol_entry[0] == bar["bucket"] else 0.0

            tick = Tick(
                timestamp=data.get("timestamp", 0),
                symbol=symbol,
                open=bar_open,
                high=bar_high,
                low=bar_low,
                close=data.get("close", 0.0),
                volume=bar_volume,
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
                "open": tick.open,
                "high": tick.high,
                "low": tick.low,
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

                # Complete any in-flight maker attempt for this symbol
                await _resolve_pending_maker(symbol, tick.close)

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
                        quantity=round(adapter_pos.quantity, 8),
                        entry_price=adapter_pos.entry_price,
                        current_price=tick.close,
                    )

                # ── 4-Stage Quantitative Risk Exits (SL / Fee-BE / Chandelier Trail / Time-Stop / Orderflow Flip) ──
                if adapter_pos and tick.close > 0 and adapter_pos.entry_price > 0:
                    sign = 1.0 if adapter_pos.side in ("LONG", "BUY") else -1.0
                    move_pct = sign * (tick.close - adapter_pos.entry_price) / adapter_pos.entry_price
                    stop_pct = TREND_STOP_LOSS_PCT if STRATEGY_MODE == "trend_8h" else POSITION_STOP_LOSS_PCT
                    tp_pct = 0.0 if STRATEGY_MODE == "trend_8h" else POSITION_TAKE_PROFIT_PCT
                    of_snap = orderflow_tracker.get_snapshot(symbol, include_bars=0)
                    cached_fc = pathway_forecaster._cache.get((symbol, "1m")) or pathway_forecaster._cache.get((symbol, "15m"))
                    risk_exit = live_position_tracker.evaluate(
                        symbol=symbol,
                        side=adapter_pos.side,
                        entry_price=adapter_pos.entry_price,
                        current_price=tick.close,
                        atr=snapshot.atr,
                        orderflow=of_snap,
                        forecast_direction=cached_fc.direction if cached_fc else None,
                        forecast_probs=cached_fc.scenario_probs if cached_fc else None,
                        stop_pct_override=stop_pct,
                        tp_pct_override=tp_pct,
                    )
                    if risk_exit:
                        exit_resp = None
                        try:
                            exit_resp = await _reconcile_position(symbol, 0.0, tick.close, force=True)
                        except Exception as exc:
                            logger.warning("Risk exit order failed for %s: %s", symbol, exc)
                        live_position_tracker.clear(symbol)
                        current_positions.pop(symbol, None)
                        vault_engine.process_trade_close(TradeOutcome(
                            trade_id=str(uuid.uuid4()),
                            realized_pnl=adapter_pos.unrealized_pnl(tick.close),
                            execution_fee=getattr((exit_resp or {}).get("resp"), "fee", 0.0),
                            timestamp=time.time(),
                        ))
                        logger.info(
                            "🛑 %s EXIT %s at $%.2f (move %+.3f%%, PnL $%.2f)",
                            risk_exit, symbol, tick.close, move_pct * 100,
                            adapter_pos.unrealized_pnl(tick.close),
                        )
                        if active_live_collector and live_session_info["is_active"]:
                            active_live_collector.settle_trade(
                                trade_id=f"EXIT-{symbol}-{int(time.time())}",
                                exit_price=tick.close,
                                pnl_usd=adapter_pos.unrealized_pnl(tick.close),
                                pnl_pct=(adapter_pos.unrealized_pnl(tick.close)
                                         / max(adapter_pos.entry_price * adapter_pos.quantity, 1e-9)) * 100.0,
                                exit_reason=risk_exit,
                                exit_time=time.time(),
                                symbol=symbol,
                            )
                        continue

                # ── Automatic kill switch (evaluated once per tick) ──
                if symbol == TRACKED_SYMBOLS[0]:
                    await _kill_switch_check(current_equity)

                # ── STRATEGY_MODE=trend_8h: validated slow-trend core replaces the 1m AI path ──
                if STRATEGY_MODE == "trend_8h":
                    if (symbol == TRACKED_SYMBOLS[0] and live_session_info["is_active"]
                            and not advisory_cache.is_emergency_defense_active):
                        boundary = int(time.time() // (8 * 3600))
                        if boundary != _trend_last_boundary:
                            _trend_last_boundary = boundary
                            try:
                                await _run_trend_rebalance(current_equity)
                            except Exception as exc:
                                logger.warning("Trend rebalance failed: %s", exc)
                    continue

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
                if live_session_info["is_active"]:
                    recent_ai_deliberations.append(deliberation_entry)

                traj_id = None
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
                                previous_candles_window=active_live_collector.get_recent_candles(symbol),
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
                        active_live_collector.register(traj)
                        traj_id = traj.trajectory_id
                    except Exception as exc:
                        logger.debug("Failed recording trajectory record: %s", exc)

                logger.debug(
                    "Hot-path decision for %s in %.2fms: %s (Trigger: %s, Degradation: %s, RiskMult: %.2f)",
                    symbol, dec_ms, signal, trigger_source, deg_level, risk_mult,
                )

                if live_session_info["is_active"] and signal in ("BUY", "SELL", "LONG", "SHORT"):
                    logger.info("TRADE DETECTED: %s %s (Degradation: %s, RiskMult: %.2f)", signal, symbol, deg_level, risk_mult)
                    current_signed = _signed_notional(symbol, tick.close)

                    target: float | None = None
                    if (signal in ("SELL", "SHORT") and current_signed > 0) or (
                        signal in ("BUY", "LONG") and current_signed < 0
                    ):
                        # Closing an opposing open position is ALWAYS allowed (capital preservation).
                        target = 0.0
                    elif gate_status.is_entry_allowed:
                        cached_fc = pathway_forecaster._cache.get((symbol, "1m")) or pathway_forecaster._cache.get((symbol, "15m"))
                        rvol_now = float(cached_fc.rvol) if cached_fc else 1.0
                        if snapshot.adx < 18.0 and rvol_now < 0.9:
                            logger.info(
                                "⛔ CHOP FILTER BLOCKED %s %s (ADX=%.1f, RVOL=%.2fx)",
                                signal, symbol, snapshot.adx, rvol_now,
                            )
                            allowed = False
                        else:
                            allowed = portfolio_manager.is_trade_allowed(symbol, list(current_positions.keys()))
                        if allowed:
                            base_allocated = portfolio_manager.allocate_capital(
                                symbol=symbol,
                                total_equity=current_equity,
                                current_positions=current_positions,
                            )
                            gross_open = sum(
                                abs(p.quantity * (paper_adapter._prices.get(s) or p.entry_price))
                                for s, p in paper_adapter._positions.items()
                            )
                            vol_sized = compute_volatility_sized_notional(
                                symbol=symbol,
                                equity=current_equity,
                                price=tick.close,
                                atr=max(snapshot.atr, tick.close * 0.003),
                                current_gross_notional=gross_open,
                            )
                            # Scale by degradation ladder, bounded by CPPI, symbol cap, and per-currency volatility cap
                            allocated = min(
                                base_allocated * risk_mult,
                                cppi_max_exposure,
                                current_equity * MAX_SYMBOL_EXPOSURE_PCT,
                                vol_sized,
                            )
                            if allocated > 0:
                                target = allocated if signal in ("BUY", "LONG") else -allocated
                            else:
                                logger.info("Portfolio Manager REJECTED %s %s: allocation budget exhausted", signal, symbol)
                        else:
                            logger.info("Portfolio Manager REJECTED %s %s: correlation or limit breach", signal, symbol)
                    else:
                        logger.info(
                            "⛔ INACTIVITY GATE BLOCKED %s %s: %s (ADX=%.1f, ATR rank=%.1f%%)",
                            signal, symbol, gate_status.reason, snapshot.adx, snapshot.atr_rank,
                        )

                    if target is not None:
                        entry_pos = adapter_pos
                        result = await _reconcile_position(symbol, target, tick.close, trajectory_id=traj_id)
                        if result is None:
                            logger.info(
                                "Position %s within band of target $%.0f (signed $%.0f) — no order sent",
                                symbol, target, current_signed,
                            )
                        else:
                            logger.info(
                                "Position reconciled %s → $%.0f: %s $%.0f (was $%.0f)",
                                symbol, target, result["side"], result["notional"], current_signed,
                            )
                            if target == 0.0:
                                current_positions.pop(symbol, None)
                            else:
                                current_positions[symbol] = abs(target)
                            # Ratchet realized PnL into the vault when reducing exposure.
                            if entry_pos is not None and current_signed != 0.0 and abs(target) < abs(current_signed):
                                cur_px = tick.close if tick.close > 0 else entry_pos.entry_price
                                closed_fraction = (abs(current_signed) - abs(target)) / abs(current_signed)
                                fee = getattr(result.get("resp"), "fee", 0.0)
                                vault_engine.process_trade_close(TradeOutcome(
                                    trade_id=str(uuid.uuid4()),
                                    realized_pnl=entry_pos.unrealized_pnl(cur_px) * closed_fraction,
                                    execution_fee=fee,
                                    timestamp=time.time(),
                                ))
                            if target == 0.0 and entry_pos is not None and active_live_collector:
                                px_exit = tick.close if tick.close > 0 else entry_pos.entry_price
                                pnl_usd = entry_pos.unrealized_pnl(px_exit)
                                active_live_collector.settle_trade(
                                    trade_id=f"CLOSE-{symbol}-{int(time.time())}",
                                    exit_price=px_exit,
                                    pnl_usd=pnl_usd,
                                    pnl_pct=(pnl_usd / max(entry_pos.entry_price * entry_pos.quantity, 1e-9)) * 100.0,
                                    exit_reason="SIGNAL_EXIT",
                                    exit_time=time.time(),
                                    symbol=symbol,
                                )

                # Periodic Drift Check
                rebalance_actions = portfolio_manager.check_rebalance_needs(current_equity, current_positions)
                for action in rebalance_actions:
                    logger.info("REBALANCE REQUIRED for %s: Reduce exposure by $%.2f (%s)", 
                                action["symbol"], action["amount_to_reduce"], action["reason"])

    except Exception as e:
        # Self-healing: a single bad event must never leave the hot path headless.
        logger.error("Tick processing error: %s — restarting consumer loop in 5s", e)
        await asyncio.sleep(5.0)
        asyncio.create_task(process_ticks())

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
    max_drawdown_pct = (
        round((vault_st.peak_equity - vault_st.total_equity) / vault_st.peak_equity * 100, 2)
        if vault_st.peak_equity > 0
        else 0.0
    )

    # Positions (enriched with live trailing stop / breakeven / hold-time telemetry)
    positions = await paper_adapter.get_positions()
    pos_data = []
    for p in positions:
        risk_st = live_position_tracker.get_state(p.symbol) or {}
        pos_data.append({
            "id": p.id,
            "symbol": p.symbol,
            "side": p.side.value if hasattr(p.side, "value") else str(p.side),
            "quantity": p.quantity,
            "entry_price": p.entry_price,
            "current_price": p.current_price,
            "unrealized_pnl": p.unrealized_pnl,
            "funding_accrued": p.funding_accrued,
            "trailing_stop_price": risk_st.get("trailing_stop_price"),
            "breakeven_locked": risk_st.get("breakeven_locked", False),
            "mfe_pct": risk_st.get("mfe_pct", 0.0),
            "hold_minutes": risk_st.get("hold_minutes", 0.0),
        })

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

    # Trajectory datasets are an internal training asset — never surfaced to the frontend.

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
            "order_books": {s: _book_snapshot(s) for s in _get_stream_symbols()},
            "indicators": {
                s: strat.indicators for s, strat in strategies.items() if hasattr(strat, "indicators") and strat.indicators
            },
            "latest_prices": {s: paper_adapter._prices.get(s) for s in _get_stream_symbols()},
            "order_book_bbo": order_book_bbo,
            "orderflow": orderflow_tracker.get_all_snapshots(_get_stream_symbols()),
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
        "performance": {
            **paper_adapter.scorecard(),
            "peak_equity": round(vault_st.peak_equity, 2),
            "vault_floor": round(vault_st.vault_floor, 2),
            "cushion": round(cushion, 2),
            "max_drawdown_pct": max_drawdown_pct,
        },
        "kill_switch": {
            "triggered": _kill_switch_triggered,
            "reason": _kill_switch_reason,
            "max_drawdown_pct": KILL_SWITCH_MAX_DRAWDOWN_PCT,
            "max_session_loss_pct": KILL_SWITCH_MAX_SESSION_LOSS_PCT,
            "emergency_defense_active": advisory_cache.is_emergency_defense_active,
        },
        "trend": {
            "mode": STRATEGY_MODE,
            "last_boundary": _trend_last_boundary,
            "next_rebalance_epoch": (_trend_last_boundary + 1) * 8 * 3600 if _trend_last_boundary >= 0 else None,
            "last_plans": {k: dict(v) for k, v in _trend_last_plans.items()},
        },
        "feed": {
            "last_tick_age_sec": round(time.time() - _last_tick_wall_ts, 1) if _last_tick_wall_ts else None,
            "healthy": bool(_last_tick_wall_ts) and (time.time() - _last_tick_wall_ts) < FEED_STALENESS_SECONDS,
            "stale_freeze_engaged": _feed_stale_freeze,
        },
        "advisor": advisor_manager.to_dict(),
        "timestamp": time.time(),
    }


@app.post("/api/telemetry/session/start")
@app.post("/telemetry/session/start")
@app.post("/session/start")
async def start_session():
    """Start a FRESH live paper trading session (clean paper account + trajectory recording)."""
    global active_live_collector, live_session_info, last_1m_candle_ts, azte_filters
    global vault_engine, inactivity_gate, current_positions, available_capital
    global _trend_last_boundary

    # ── Fresh paper account: wipe every prior position / order / P&L (scorecard → zero). ──
    # This intentionally leaves market data, streaming indicators and the
    # news/sentiment caches untouched — only the paper trading resets.
    paper_adapter.reset()
    current_positions.clear()
    available_capital = paper_adapter.initial_capital
    vault_engine = TwoTierVaultEngine(
        initial_capital=paper_adapter.initial_capital,
        floor_ratio=float(os.environ.get("VAULT_FLOOR_RATIO", "0.85")),
        sweep_fraction=float(os.environ.get("VAULT_SWEEP_FRACTION", "0.40")),
    )
    inactivity_gate = _new_inactivity_gate()

    last_1m_candle_ts.clear()
    azte_filters.clear()
    live_position_tracker._positions.clear()
    gemini_governor.reset()
    _trend_last_boundary = -1      # first tick after START rebalances the trend core
    _pending_maker.clear()
    _trend_last_plans.clear()
    _last_order_ts.clear()         # fresh session: no stale churn throttles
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
    # Fresh AI deliberation panel for this run, and wake the multi-agent supervisor.
    recent_ai_deliberations.clear()
    advisor_manager.clear_pending()
    if advisory_supervisor and not advisory_supervisor.status["running"]:
        await advisory_supervisor.start()
    logger.info("🟢 FRESH LIVE PAPER TRADING SESSION STARTED: %s", active_live_collector.session_id)
    return {"status": "started", "session": live_session_info}


@app.post("/api/telemetry/session/stop")
@app.post("/telemetry/session/stop")
@app.post("/session/stop")
async def stop_session():
    """Stop live paper trading session, commit datasets to datasets/live_paper/.

    The session is ALWAYS released, even if the dataset commit fails — a bad
    commit must never leave the system stuck in a phantom "RUNNING" state.
    """
    global active_live_collector, live_session_info, last_1m_candle_ts, azte_filters
    global _last_finished_collector
    if not active_live_collector:
        return {"status": "not_running", "saved": False, "message": "No active session"}
    collector = active_live_collector
    try:
        summary = collector.finalize_and_save(output_base_dir="datasets")
    except Exception as e:
        logger.error("Dataset finalization failed: %s", e, exc_info=True)
        summary = {"saved": False, "error": f"{type(e).__name__}: {e}"}

    # Release the session regardless of commit outcome.
    _last_finished_collector = collector  # keep scoreable records for /eval/signals
    live_session_info["is_active"] = False
    live_session_info["last_summary"] = summary
    active_live_collector = None
    last_1m_candle_ts.clear()
    azte_filters.clear()
    live_position_tracker._positions.clear()
    # Cancel any maker orders still working — nothing should fill after the session ends.
    for _sym, _state in list(_pending_maker.items()):
        try:
            await paper_adapter.cancel_order(_state["order_id"])
        except Exception:
            pass
    _pending_maker.clear()
    gemini_governor.reset()
    # Halt the multi-agent supervisor while idle. Bounded so a slow in-flight LLM
    # call can never hang this request (the gateway times out at 30s).
    if advisory_supervisor and advisory_supervisor.status["running"]:
        try:
            await asyncio.wait_for(advisory_supervisor.stop(), timeout=5.0)
        except Exception as e:
            logger.warning("Supervisor shutdown timed out (non-fatal): %s", e)

    if summary.get("error"):
        raise HTTPException(
            status_code=500,
            detail=(
                "Session stopped, but dataset commit failed — "
                f"{summary.get('error', 'unknown error')}"
            ),
        )
    # Persist an account snapshot next to the dataset so a session's outcome
    # survives restarts (paper state is in-memory and otherwise unrecoverable).
    account = None
    try:
        positions = await paper_adapter.get_positions()
        account = {
            "session_id": collector.session_id,
            "stopped_at": time.time(),
            "performance": paper_adapter.scorecard(),
            "positions": [
                {
                    "symbol": pos.symbol,
                    "side": pos.side.value if hasattr(pos.side, "value") else str(pos.side),
                    "quantity": pos.quantity,
                    "entry_price": pos.entry_price,
                    "current_price": pos.current_price,
                    "unrealized_pnl": pos.unrealized_pnl,
                }
                for pos in positions
            ],
            "kill_switch": {"triggered": _kill_switch_triggered, "reason": _kill_switch_reason},
            "dataset": summary,
        }
        if summary.get("saved") and summary.get("parquet_path"):
            snap_path = Path(summary["parquet_path"]).with_suffix(".summary.json")
            snap_path.write_text(json.dumps(account, indent=2))
            account["summary_path"] = str(snap_path)
        _append_track_record(account)
    except Exception as exc:
        logger.warning("Session summary snapshot failed: %s", exc)
    logger.info("🛑 LIVE PAPER TRADING SESSION STOPPED & COMMITTED: %s", summary)
    return {"status": "stopped", "summary": summary, "account": account}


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

    recent_ai_deliberations.append({
        "timestamp": time.time(),
        "symbol": req.symbol,
        "signal": "BUY" if advisory.bias == "LONG_ONLY" else "SELL" if advisory.bias == "SHORT_ONLY" else "HOLD",
        "regime": advisory.regime,
        "bias": advisory.bias,
        "confidence": advisory.confidence,
        "sentiment_score": advisory.sentiment_score,
        "risk_multiplier": advisory.risk_multiplier,
        "reasoning": advisory.reasoning,
        "degradation_level": "L0_FULL_AI",
    })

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
    if not live_session_info["is_active"]:
        raise HTTPException(
            status_code=409,
            detail="Live paper session is not running — start it first.",
        )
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


@app.get("/api/telemetry/eval/signals")
@app.get("/telemetry/eval/signals")
@app.get("/eval/signals")
async def eval_signals():
    """Edge evaluation of live signals vs their recorded forward returns.

    Reports per-signal-class directional forward returns, hit rates and
    confidence-bucket calibration from the active (or most recent) session.
    """
    collector = active_live_collector or _last_finished_collector
    if collector is None:
        return {"session_id": None, "coverage": {"records": 0, "scoreable": 0},
                "by_signal": {}, "by_confidence": []}
    return _compute_signal_eval(collector)


@app.get("/api/telemetry/track-record")
@app.get("/telemetry/track-record")
@app.get("/track-record")
async def get_track_record():
    """Cumulative paper-trading track record across manually-run sessions.

    Each session starts from the $100k base; cumulative ROI is compounded across
    sessions as an approximation of parking the same capital continuously.
    """
    try:
        entries = json.loads(_TRACK_RECORD_PATH.read_text()) if _TRACK_RECORD_PATH.exists() else []
    except Exception:
        entries = []
    entries = [e for e in entries if isinstance(e, dict)]
    cum = 1.0
    curve = []
    for e in entries:
        roi = float(e.get("roi_pct") or 0.0) / 100.0
        cum *= (1.0 + roi)
        curve.append({
            "stopped_at": e.get("stopped_at"),
            "session_id": e.get("session_id"),
            "session_roi_pct": e.get("roi_pct"),
            "cumulative_roi_pct": round((cum - 1.0) * 100.0, 3),
        })
    return {
        "sessions": len(entries),
        "cumulative_roi_pct": round((cum - 1.0) * 100.0, 3),
        "curve": curve[-200:],
        "entries": entries[-200:],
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


@app.get("/api/telemetry/stream/ticks")
@app.get("/telemetry/stream/ticks")
@app.get("/stream/ticks")
async def stream_fast_ticks():
    """Lightweight ~150ms SSE tick stream from data-service/Kafka for sub-second chart updates."""
    async def tick_generator():
        last_sent: dict[str, float | None] = {}
        last_heartbeat = time.time()
        while True:
            prices = {s: paper_adapter._prices.get(s) for s in _get_stream_symbols()}
            now = time.time()
            if prices != last_sent:
                last_sent = dict(prices)
                last_heartbeat = now
                yield f"data: {json.dumps({'prices': prices, 'ts': now})}\n\n"
            elif (now - last_heartbeat) >= 10.0:
                last_heartbeat = now
                yield ": keepalive\n\n"
            await asyncio.sleep(0.15)
    return StreamingResponse(tick_generator(), media_type="text/event-stream")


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
    live_position_tracker._positions.clear()
    logger.critical("EMERGENCY FLATTEN EXECUTED: %d orders cancelled, %d positions flattened", cancelled, len(flattened))
    return {
        "status": "flattened",
        "orders_cancelled": cancelled,
        "positions_flattened": flattened,
        "total_equity": await paper_adapter.get_equity(),
    }


@app.post("/emergency/reset")
async def emergency_reset():
    """De-arm emergency defense circuit breaker and the automatic kill switch."""
    global _kill_switch_triggered, _kill_switch_reason
    advisory_cache.set_emergency_defense(False)
    _kill_switch_triggered = False
    _kill_switch_reason = ""
    logger.info("EMERGENCY DEFENSE DE-ARMED / RESET (kill switch cleared)")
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


@app.get("/api/telemetry/sentiment/history/{symbol:path}")
@app.get("/telemetry/sentiment/history/{symbol:path}")
@app.get("/sentiment/history/{symbol:path}")
async def get_sentiment_history(
    symbol: str,
    limit: int = 200,
    db: AsyncSession = Depends(get_db),
):
    """Evaluable sentiment time series for a symbol (TimescaleDB / Postgres)."""
    rows = await SentimentHistoryRepo.recent(db, symbol=symbol, limit=limit)
    return {
        "symbol": symbol,
        "count": len(rows),
        "history": [
            {
                "time": r.time.isoformat() if r.time else None,
                "score": r.score,
                "confidence": r.confidence,
                "tone_avg": r.tone_avg,
                "geo_score": r.geo_score,
                "source": r.source,
            }
            for r in rows
        ],
    }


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
_INTERVAL_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "1d": 86_400_000}
_candle_cache: dict[str, dict] = {}
CANDLE_CACHE_TTL_SECONDS = 55.0


async def _fetch_hyperliquid_candles(
    symbol: str, interval: str, limit: int, end_time: int | None = None
) -> list[dict]:
    """Real OHLCV history from the Hyperliquid L1 (the venue) for chart backfill."""
    key = f"{symbol}|{interval}|{limit}|{end_time or 'live'}"
    cached = _candle_cache.get(key)
    now = time.time()
    if cached and (now - cached["ts"]) < (300.0 if end_time else CANDLE_CACHE_TTL_SECONDS):
        return cached["candles"]

    coin = symbol.split("/")[0].upper()
    end_ms = int(end_time * 1000) if end_time else int(now * 1000)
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


async def _load_merged_candles(
    symbol: str, interval: str = "1m", limit: int = 300, end_time: int | None = None
) -> tuple[str, int, list[dict], str]:
    """Load Hyperliquid backfill + live engine ticks merged into OHLCV candles."""
    interval = interval if interval in _INTERVAL_SECONDS else "1m"
    interval_seconds = _INTERVAL_SECONDS[interval]
    limit = max(10, min(int(limit), 2000))

    try:
        backfill = await _fetch_hyperliquid_candles(symbol, interval, limit, end_time=end_time)
    except Exception as e:
        logger.debug("Hyperliquid backfill unavailable for %s: %s", symbol, e)
        backfill = []

    live = (
        []
        if end_time
        else _bucket_candles(list(symbol_tick_history.get(symbol, ())), interval_seconds, limit)
    )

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
    return interval, interval_seconds, candles, source


async def _compute_forecast_for_symbol(
    symbol: str, interval: str = "1m", force_refresh: bool = False
) -> dict[str, Any] | None:
    """Compute or return cached volume-adaptive pathway forecast for a symbol."""
    resolved_interval, interval_seconds, candles, source = await _load_merged_candles(
        symbol, interval=interval, limit=120
    )
    if not candles:
        return None
    advisory, _, _ = await advisory_cache.get_advisory(symbol)
    of_snap = orderflow_tracker.get_snapshot(symbol, include_bars=0)
    structural_atr = None
    if resolved_interval in ("1m", "5m"):
        try:
            from quantioa.engine.pathway_forecaster import _compute_atr
            _, _, c15, _ = await _load_merged_candles(symbol, interval="15m", limit=40)
            if c15:
                structural_atr = _compute_atr(c15) * 0.75
        except Exception:
            structural_atr = None
    forecast = pathway_forecaster.get_or_compute(
        symbol=symbol,
        interval=resolved_interval,
        candles=candles,
        interval_seconds=interval_seconds,
        advisory_bias=advisory.bias if advisory else None,
        advisory_confidence=advisory.confidence if advisory else None,
        invalidation_price=advisory.invalidation_price if advisory else None,
        force_refresh=force_refresh,
        orderflow=of_snap,
        structural_atr=structural_atr,
    )
    if forecast is None:
        return None
    payload = forecast.to_dict()
    payload["candle_source"] = source
    return payload


async def _build_advisor_proposal(
    symbol: str,
    side: str | None = None,
    notional_usd: float = 2500.0,
    current_price: float | None = None,
    interval: str = "1m",
    source: str = "AI_ADVISOR",
    reasoning_override: str | None = None,
) -> AdvisorProposal | None:
    """Construct and queue a detailed AdvisorProposal without placing any trade."""
    forecast = await _compute_forecast_for_symbol(symbol, interval=interval, force_refresh=False)
    advisory, _, _ = await advisory_cache.get_advisory(symbol)

    px = current_price or paper_adapter._prices.get(symbol)
    if (not px or px <= 0) and forecast:
        px = forecast["current_price"]
    if not px or px <= 0:
        return None

    direction = (forecast["direction"] if forecast else "NEUTRAL")
    if side is None:
        if direction == "SHORT":
            side = "SELL"
        else:
            side = "BUY"
            if direction == "NEUTRAL":
                direction = "LONG"
    else:
        side = side.upper()
        direction = "LONG" if side in ("BUY", "LONG") else "SHORT"

    atr = forecast["atr"] if forecast else px * 0.006
    stop_loss = forecast["stop_loss"] if forecast else (px - 1.5 * atr if direction == "LONG" else px + 1.5 * atr)
    take_profit = forecast["take_profit"] if forecast and forecast.get("take_profit") else (
        px + 3.3 * atr if direction == "LONG" else px - 3.3 * atr
    )
    risk_per_unit = abs(px - stop_loss)
    reward_per_unit = abs(take_profit - px)
    risk_reward = (reward_per_unit / risk_per_unit) if risk_per_unit > 0 else 1.67
    qty = max(float(notional_usd / px), 0.0001)
    max_risk_usd = qty * risk_per_unit
    expected_reward_usd = qty * reward_per_unit

    of_summary = (
        forecast.get("orderflow_summary")
        if forecast and forecast.get("orderflow_summary")
        else orderflow_tracker.get_snapshot(symbol, include_bars=0)
    )
    base_reasoning = (
        reasoning_override
        or (advisory.reasoning if advisory and advisory.reasoning else None)
        or (forecast["rationale"] if forecast else "Volume-adaptive technical projection")
    )
    of_tag = (
        f"Microstructure: OBI {of_summary.get('obi', 0.0):+.2f}, "
        f"CVD 5m {of_summary.get('cvd_5m_slope', 0.0):+.2f}, "
        f"Buy {round(float(of_summary.get('buy_ratio', 0.5)) * 100)}%"
    )
    if of_summary.get("divergence"):
        of_tag += f", {of_summary['divergence']}"
    reasoning = f"{base_reasoning} · {of_tag}"

    proposal = AdvisorProposal(
        symbol=symbol,
        side=side,
        direction=direction,
        entry_price=px,
        notional_usd=notional_usd,
        quantity=qty,
        stop_loss=stop_loss,
        take_profit=take_profit,
        risk_reward=risk_reward,
        max_risk_usd=max_risk_usd,
        expected_reward_usd=expected_reward_usd,
        confidence=float(advisory.confidence if advisory else (forecast["confidence"] if forecast else 0.55)),
        kelly_fraction=float(vault_engine.calculate_active_kelly() or 0.25),
        rvol=float(forecast["rvol"] if forecast else 1.0),
        pathway_count=int(forecast["pathway_count"] if forecast else 9),
        win_probability=float(forecast["win_probability"] if forecast else 0.55),
        trade_zone=forecast.get("trade_zone") if forecast else None,
        no_trade_zone=forecast.get("no_trade_zone") if forecast else None,
        reasoning=reasoning,
        orderflow_summary=of_summary,
        source=source,
    )
    return advisor_manager.add_or_update_proposal(proposal)


@app.get("/api/telemetry/candles/{symbol:path}")
@app.get("/telemetry/candles/{symbol:path}")
@app.get("/candles/{symbol:path}")
async def get_candles(
    symbol: str,
    response: Response,
    interval: str = "1m",
    limit: int = 1000,
    end_time: int | None = None,
):
    """OHLCV candles: real Hyperliquid history backfilled + live engine ticks overlaid."""
    response.headers["Cache-Control"] = "no-store"
    await _ensure_symbol_subscribed(symbol)
    resolved_interval, _, candles, source = await _load_merged_candles(
        symbol, interval=interval, limit=limit, end_time=end_time
    )

    return {
        "symbol": symbol,
        "interval": resolved_interval,
        "source": source,
        "candles": candles,
        "timestamp": time.time(),
    }


@app.get("/api/telemetry/forecast/{symbol:path}")
@app.get("/telemetry/forecast/{symbol:path}")
@app.get("/forecast/{symbol:path}")
async def get_chart_forecast(
    symbol: str, response: Response, interval: str = "1m", refresh: bool = False
):
    """Volume-adaptive live prediction pathways + Trade/No-Trade/SL zones (12m refresh)."""
    response.headers["Cache-Control"] = "no-store"
    await _ensure_symbol_subscribed(symbol)
    forecast = await _compute_forecast_for_symbol(symbol, interval=interval, force_refresh=refresh)
    if forecast is None:
        return {"available": False, "symbol": symbol, "interval": interval}
    return {"available": True, **forecast}


@app.get("/api/telemetry/orderflow/{symbol:path}")
@app.get("/telemetry/orderflow/{symbol:path}")
@app.get("/orderflow/{symbol:path}")
async def get_orderflow(symbol: str, response: Response, bars: int = 120):
    """Real-time Order Flow snapshot (CVD, 5m/15m slope, L2 OBI, divergence, sweeps, 1m delta bars)."""
    response.headers["Cache-Control"] = "no-store"
    await _ensure_symbol_subscribed(symbol)
    return orderflow_tracker.get_snapshot(symbol, include_bars=bars)


class SubscribeSymbolRequest(BaseModel):
    symbol: str


@app.post("/api/telemetry/markets/subscribe")
@app.post("/telemetry/markets/subscribe")
@app.post("/markets/subscribe")
async def subscribe_market_symbol(req: SubscribeSymbolRequest):
    """Explicitly subscribe to live L2/trade/tick streaming for a symbol."""
    await _ensure_symbol_subscribed(req.symbol)
    return {"status": "subscribed", "symbol": req.symbol, "active_symbols": _get_stream_symbols()}


class AdvisorModeRequest(BaseModel):
    mode: str


class AdvisorProposeRequest(BaseModel):
    symbol: str = "BTC/USDC:USDC"
    interval: str = "15m"
    notional_usd: float = 2500.0


class AdvisorConfirmRequest(BaseModel):
    proposal_id: str
    approved: bool


@app.get("/api/telemetry/advisor/status")
@app.get("/telemetry/advisor/status")
@app.get("/advisor/status")
async def get_advisor_status():
    """Return execution mode (ADVISOR vs AUTO) and pending trade proposals."""
    return advisor_manager.to_dict()


@app.post("/api/telemetry/advisor/mode")
@app.post("/telemetry/advisor/mode")
@app.post("/advisor/mode")
async def set_advisor_mode(req: AdvisorModeRequest):
    """Toggle between ADVISOR (confirm-before-trade) and AUTO execution modes."""
    try:
        mode = advisor_manager.set_mode(req.mode)
    except ValueError:
        raise HTTPException(status_code=400, detail="mode must be ADVISOR or AUTO")
    return {"status": "ok", "mode": mode.value, **advisor_manager.to_dict()}


@app.post("/api/telemetry/advisor/propose")
@app.post("/telemetry/advisor/propose")
@app.post("/advisor/propose")
async def request_advisor_proposal(req: AdvisorProposeRequest):
    """Ask the AI Advisor to prepare a detailed trade proposal (places NO trade)."""
    proposal = await _build_advisor_proposal(
        symbol=req.symbol,
        notional_usd=max(100.0, float(req.notional_usd)),
        interval=req.interval,
        source="USER_REQUEST",
    )
    if proposal is None:
        raise HTTPException(
            status_code=503,
            detail=f"No live price or candle data available for {req.symbol} yet.",
        )
    return {"status": "proposed", "proposal": proposal.to_dict(), **advisor_manager.to_dict()}


@app.post("/api/telemetry/advisor/confirm")
@app.post("/telemetry/advisor/confirm")
@app.post("/advisor/confirm")
async def confirm_advisor_proposal(req: AdvisorConfirmRequest):
    """Confirm (YES) or dismiss (NO) a pending AI Advisor trade proposal."""
    prop = advisor_manager.resolve(req.proposal_id, approved=req.approved)
    if prop is None:
        raise HTTPException(status_code=404, detail="Proposal not found or already expired")

    if not req.approved:
        return {"status": "rejected", "proposal": prop.to_dict(), **advisor_manager.to_dict()}

    if not live_session_info["is_active"]:
        raise HTTPException(
            status_code=409,
            detail="Live paper session is not running — start it first to execute confirmed trades.",
        )

    cur_px = paper_adapter._prices.get(prop.symbol) or prop.entry_price
    exec_resp = await _execute_trade(prop.symbol, prop.side, prop.notional_usd, cur_px)
    if not exec_resp:
        raise HTTPException(status_code=400, detail="Confirmed trade execution rejected")

    return {
        "status": "executed",
        "proposal": prop.to_dict(),
        "filled_price": exec_resp.filled_price,
        "fee": getattr(exec_resp, "fee", 0.0),
        **advisor_manager.to_dict(),
    }


# ── Terminal market stats (24h change / funding / OI) ───────────────────────
_markets_cache: dict[str, object] = {"ts": 0.0, "payload": None}
MARKETS_CACHE_TTL_SECONDS = 2.0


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

    universe = meta.get("universe", [])
    index = {a.get("name"): i for i, a in enumerate(universe)}
    markets: dict[str, dict] = {}
    for sym in symbols:
        i = index.get(sym.split("/")[0].upper())
        if i is None or i >= len(ctxs):
            continue
        c = ctxs[i]
        mark = float(c.get("markPx") or c.get("midPx") or 0)
        prev = float(c.get("prevDayPx") or 0)
        oi_coins = float(c.get("openInterest") or 0)
        markets[sym] = {
            "mark": mark,
            "prev_day": prev,
            "change_24h_pct": round((mark - prev) / prev * 100, 2) if prev else None,
            "funding": float(c.get("funding") or 0),
            "open_interest": oi_coins,
            "open_interest_usd": oi_coins * mark,
            "day_volume_usd": float(c.get("dayNtlVlm") or 0),
            "oracle": float(c.get("oraclePx") or 0),
        }

    # Build real-time Top 10 cryptocurrencies by 24h notional volume
    ranked: list[dict] = []
    for i, asset in enumerate(universe):
        if i >= len(ctxs) or asset.get("isDelisted"):
            continue
        coin = asset.get("name")
        if not coin:
            continue
        c = ctxs[i]
        mark = float(c.get("markPx") or c.get("midPx") or 0)
        prev = float(c.get("prevDayPx") or 0)
        vol_usd = float(c.get("dayNtlVlm") or 0)
        if mark <= 0 or vol_usd <= 0:
            continue
        sym = f"{coin}/USDC:USDC"
        oi_coins = float(c.get("openInterest") or 0)
        entry = {
            "coin": coin,
            "symbol": sym,
            "mark": mark,
            "prev_day": prev,
            "change_24h_pct": round((mark - prev) / prev * 100, 2) if prev else None,
            "funding": float(c.get("funding") or 0),
            "open_interest": oi_coins,
            "open_interest_usd": oi_coins * mark,
            "day_volume_usd": vol_usd,
            "oracle": float(c.get("oraclePx") or 0),
        }
        ranked.append(entry)
        if sym not in markets:
            markets[sym] = {k: v for k, v in entry.items() if k not in ("coin", "symbol")}

    ranked.sort(key=lambda r: r["day_volume_usd"], reverse=True)
    top_10 = ranked[:10]

    payload = {"markets": markets, "top_10": top_10, "timestamp": now}
    _markets_cache["ts"] = now
    _markets_cache["payload"] = payload
    return payload


@app.get("/api/telemetry/markets")
@app.get("/telemetry/markets")
@app.get("/markets")
async def get_markets():
    """Live 24h market stats for the tracked perpetuals + PAXG gold + Top 10 by volume."""
    try:
        req_symbols = list(dict.fromkeys([*TRACKED_SYMBOLS, "PAXG/USDC:USDC", *CRYPTO_PERP_ASSETS.keys()]))
        return await _fetch_hyperliquid_markets(req_symbols)
    except Exception as e:
        logger.debug("Hyperliquid market stats unavailable: %s", e)
        return {"markets": {}, "top_10": [], "timestamp": time.time()}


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


# Multi-source aggregation + materiality gating lives in
# quantioa.services.sentiment.news_feed (shared with the deep-research engine).


@app.get("/api/telemetry/news")
@app.get("/telemetry/news")
@app.get("/news")
async def get_news(symbols: str | None = None, limit: int = 30):
    """Worldwide multi-source news feed (crypto RSS + Google News + GDELT) with free lexicon tone.

    All sources are free / keyless. Articles are de-duplicated and scored with a
    local finance lexicon, then aggregated into a global geopolitical/macro read.
    """
    limit = max(1, min(int(limit), 150))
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
                "global": {},
            }
        from quantioa.services.sentiment.news_feed import aggregate_news

        keywords = None
        if symbols:
            keywords = [s.strip().lower() for s in symbols.split(",") if s.strip()]
        try:
            agg = await aggregate_news(keywords)
            _news_cache["payload"] = agg["articles"]
            _news_cache["market"] = agg["global"]
        except Exception as e:
            logger.warning("News aggregation failed: %s", e)
            _news_cache["payload"] = []
            _news_cache["market"] = {}
        _news_cache["ts"] = now

    articles = list(_news_cache["payload"] or [])
    market = _news_cache.get("market") or {}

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
        text = f"{item.get('title', '')} {item.get('snippet', '')}"
        tags = _tag_article_symbols(text)
        primary = tags[0] if tags else None
        tagged.append({
            **item,
            "symbols": tags,
            "sentiment_score": by_symbol.get(primary, {}).get("score") if primary else None,
        })

    top_sources = Counter((a.get("source") or "?") for a in tagged).most_common(8)

    return {
        "available": True,
        "count": len(tagged),
        "articles": tagged,
        "by_symbol": by_symbol,
        "global": {**market, "sources": [{"name": n, "count": c} for n, c in top_sources]},
        "timestamp": now,
    }


if __name__ == "__main__":
    uvicorn.run("quantioa.services.trading.main:app", host="0.0.0.0", port=8002, reload=True)
