"""
Phase 8 — Swarm Orchestrator (Layer 2 + 3 Controller).

The SwarmOrchestrator is the central coordinator of the autonomous multi-agent
swarm. It runs four concurrent asyncio loops via asyncio.gather():

    Loop 1: Heartbeat
        Every 120 seconds, fetches the top-N most volatile symbols from the
        Redis leaderboard and enqueues a standard DeepDiveTask (priority=1)
        for each one. This ensures every watched symbol gets analysed at least
        once per 2 minutes, even without anomalies.

    Loop 2: Worker Pool
        N concurrent worker coroutines (default: 5) each block on
        task_queue.get(), execute a deep-dive, and push BUY/SELL proposals
        to the trade proposal queue. HOLD proposals are discarded here.

    Loop 3: PM Gate
        A single sequential consumer of the trade proposal queue. Calls
        PortfolioManager.evaluate_proposal() (PM LLM) for each proposal,
        then checks VolatilityCapEnforcer. If both approve, calls the
        broker executor, stores a memory in Mem0, and records the trade.

    Loop 4: Health Monitor
        Checks the circuit breaker state every 10 seconds and logs
        diagnostics. If OPEN, logs a critical alert with elapsed time.

The AnomalyDetector is NOT a loop — it runs on every tick as a post-tick
callback registered on the TickBuffer. When triggered, it directly enqueues
DeepDiveTask(priority=0) onto the same task_queue.

Architecture note:
    asyncio.PriorityQueue uses (priority, item) tuples. Priority 0 = urgent
    (anomaly), 1 = normal (heartbeat). Workers pop lowest-priority value first.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

import redis.asyncio as aioredis

from quantioa.config import settings
from quantioa.engine.anomaly_detector import AnomalyDetector
from quantioa.engine.volatility_cap import VolatilityCapEnforcer
from quantioa.engine.worker_agent import execute_deep_dive
from quantioa.models.types import DeepDiveTask, TradeProposal
from quantioa.portfolio.manager import PortfolioManager
from quantioa.services.ai.memory import SwarmMemory
from quantioa.services.data.circuit_breaker import DataFeedCircuitBreaker
from quantioa.services.data.tick_buffer import TickBuffer

logger = logging.getLogger(__name__)


class SwarmOrchestrator:
    """Autonomous multi-agent swarm coordinator.

    Usage::

        orch = SwarmOrchestrator(
            redis_url="redis://localhost:6379/0",
            ws_client=upstox_ws_client,
            user_id="user_abc",
            symbols=["RELIANCE", "TCS", "INFY", "HDFC", "ICICIBANK"],
            broker_executor=my_broker_executor,
        )
        await orch.start()
        # Runs until Ctrl-C or await orch.stop()
    """

    def __init__(
        self,
        redis_url: str,
        ws_client,
        user_id: str,
        symbols: list[str],
        broker_executor,  # Any callable: async fn(proposal) -> bool
        portfolio_manager: PortfolioManager | None = None,
    ) -> None:
        self._redis_url = redis_url
        self._ws_client = ws_client
        self._user_id = user_id
        self._symbols = symbols
        self._broker_executor = broker_executor
        self._pm = portfolio_manager or PortfolioManager()

        # Shared asyncio queues
        self.task_queue: asyncio.PriorityQueue = asyncio.PriorityQueue(maxsize=500)
        self.proposal_queue: asyncio.Queue[TradeProposal] = asyncio.Queue(maxsize=100)

        # Runtime state
        self._running = False
        self._redis: aioredis.Redis | None = None
        self._tick_buffer: TickBuffer | None = None
        self._anomaly_detector: AnomalyDetector | None = None
        self._memory: SwarmMemory | None = None
        self._vol_cap: VolatilityCapEnforcer | None = None
        self._circuit_breaker: DataFeedCircuitBreaker | None = None

        # Stats
        self._heartbeat_count: int = 0
        self._total_proposals: int = 0
        self._total_approved: int = 0
        self._total_executed: int = 0

    # ── Lifecycle ─────────────────────────────────────────────────────────

    async def start(self) -> None:
        """Initialise all components and run all 4 loops until stopped."""
        logger.info("SwarmOrchestrator: starting (user=%s, symbols=%s)", self._user_id, self._symbols)
        self._running = True

        # Initialise shared Redis client
        self._redis = aioredis.from_url(
            self._redis_url, encoding="utf-8", decode_responses=True
        )

        # Initialise components
        self._circuit_breaker = DataFeedCircuitBreaker(self._redis)
        self._tick_buffer = TickBuffer(redis_url=self._redis_url, symbols=self._symbols)
        self._anomaly_detector = AnomalyDetector(task_queue=self.task_queue)
        self._tick_buffer.register_post_tick_callback(self._anomaly_detector.on_tick)
        self._memory = SwarmMemory()
        self._vol_cap = VolatilityCapEnforcer()

        # Start tick buffer (registers WebSocket callback)
        await self._tick_buffer.start(self._ws_client)

        logger.info(
            "SwarmOrchestrator: all components ready. "
            "Heartbeat=%ds, Workers=%d, Symbols=%d",
            settings.swarm_heartbeat_interval_seconds,
            settings.swarm_worker_count,
            len(self._symbols),
        )

        # Run all loops concurrently
        worker_tasks = [
            asyncio.create_task(self._worker_loop(worker_id=i))
            for i in range(settings.swarm_worker_count)
        ]

        await asyncio.gather(
            self._heartbeat_loop(),
            self._pm_gate_loop(),
            self._health_monitor_loop(),
            self._consolidation_loop(),
            *worker_tasks,
            return_exceptions=True,
        )

    async def stop(self) -> None:
        """Gracefully shut down the orchestrator."""
        logger.info("SwarmOrchestrator: stopping...")
        self._running = False
        if self._tick_buffer:
            await self._tick_buffer.stop()
        if self._redis:
            await self._redis.aclose()
        logger.info(
            "SwarmOrchestrator: stopped. Stats: heartbeats=%d proposals=%d "
            "approved=%d executed=%d",
            self._heartbeat_count,
            self._total_proposals,
            self._total_approved,
            self._total_executed,
        )

    # ── Loop 1: Heartbeat ──────────────────────────────────────────────────

    async def _heartbeat_loop(self) -> None:
        """Enqueue analysis tasks for top-N volatile symbols every 2 minutes."""
        logger.info("SwarmOrchestrator: heartbeat loop started")

        while self._running:
            try:
                # Wait for the interval before first heartbeat
                await asyncio.sleep(settings.swarm_heartbeat_interval_seconds)

                if not self._running:
                    break

                # Check circuit breaker — if OPEN, skip this heartbeat
                if self._circuit_breaker and not await self._circuit_breaker.is_call_permitted():
                    logger.warning("SwarmOrchestrator: heartbeat skipped — circuit breaker OPEN")
                    continue

                # Only run during market hours
                if not self._is_market_hours():
                    logger.debug("SwarmOrchestrator: heartbeat skipped — outside market hours")
                    continue

                # Fetch top-N volatile symbols from Redis leaderboard
                top_symbols = await self._tick_buffer.get_top_volatile_symbols(
                    n=settings.swarm_heartbeat_top_n
                )

                if not top_symbols:
                    top_symbols = self._symbols[: settings.swarm_heartbeat_top_n]

                self._heartbeat_count += 1
                logger.info(
                    "SwarmOrchestrator: heartbeat #%d → enqueueing %d symbols %s",
                    self._heartbeat_count,
                    len(top_symbols),
                    top_symbols,
                )

                for symbol in top_symbols:
                    task = DeepDiveTask(
                        symbol=symbol,
                        source="heartbeat",
                        priority=1,  # Normal priority — below anomaly tasks
                    )
                    await self.task_queue.put((task.priority, task))

            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                logger.error("SwarmOrchestrator: heartbeat loop error: %s", exc)
                await asyncio.sleep(10)  # Brief pause on unexpected errors

    # ── Loop 2: Worker Pool ────────────────────────────────────────────────

    async def _worker_loop(self, worker_id: int) -> None:
        """Worker coroutine: pop tasks, run deep-dive, push BUY/SELL proposals."""
        logger.info("SwarmOrchestrator: worker-%d started", worker_id)

        while self._running:
            try:
                # Block on task queue with timeout to allow graceful shutdown
                try:
                    priority, task = await asyncio.wait_for(
                        self.task_queue.get(), timeout=5.0
                    )
                except asyncio.TimeoutError:
                    continue

                # Check circuit breaker before running inference
                if self._circuit_breaker and not await self._circuit_breaker.is_call_permitted():
                    logger.warning(
                        "Worker-%d: skipping %s — circuit breaker OPEN", worker_id, task.symbol
                    )
                    self.task_queue.task_done()
                    continue

                try:
                    proposal = await execute_deep_dive(
                        task=task,
                        worker_id=worker_id,
                        redis_client=self._redis,
                        memory=self._memory,
                        user_id=self._user_id,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.error("Worker-%d: deep-dive failed for %s: %s", worker_id, task.symbol, exc)
                    proposal = None

                # Discard HOLD proposals — they don't go to the PM
                if proposal is not None and proposal.action in ("BUY", "SELL"):
                    await self.proposal_queue.put(proposal)
                    logger.debug(
                        "Worker-%d: pushed %s %s(conf=%.2f) to PM queue",
                        worker_id, proposal.action, proposal.symbol, proposal.confidence,
                    )

                self.task_queue.task_done()

            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                logger.error("SwarmOrchestrator: worker-%d unexpected error: %s", worker_id, exc)
                await asyncio.sleep(1)

    # ── Loop 3: PM Gate ────────────────────────────────────────────────────

    async def _pm_gate_loop(self) -> None:
        """Sequential PM gate: evaluate proposals and execute approved trades."""
        logger.info("SwarmOrchestrator: PM gate loop started")

        while self._running:
            try:
                try:
                    proposal = await asyncio.wait_for(
                        self.proposal_queue.get(), timeout=5.0
                    )
                except asyncio.TimeoutError:
                    continue

                self._total_proposals += 1

                # ── Pre-LLM volatility cap check (deterministic, free) ──────
                # Get ATR for cap calculation from Redis
                atr_pct = await self._get_current_atr_pct(proposal.symbol)
                if self._vol_cap and not self._vol_cap.is_allowed(proposal.symbol, atr_pct):
                    logger.info(
                        "PM gate: %s daily cap reached for %s — skipping PM call",
                        proposal.action, proposal.symbol,
                    )
                    self.proposal_queue.task_done()
                    continue

                # ── PM LLM evaluation ─────────────────────────────────────
                portfolio_state = await self._build_portfolio_state(proposal)

                pm_result = await self._pm.evaluate_proposal(proposal, portfolio_state)
                approved = pm_result["approved"]
                reason = pm_result["reason"]

                if not approved:
                    logger.info("PM gate: DENIED %s %s — %s", proposal.action, proposal.symbol, reason)
                    self.proposal_queue.task_done()
                    continue

                self._total_approved += 1

                # ── Execute via broker ────────────────────────────────────
                try:
                    executed = await self._broker_executor(proposal)
                    if executed:
                        self._total_executed += 1
                        if self._vol_cap:
                            self._vol_cap.record_trade(proposal.symbol)

                        # Store trade memory in Mem0
                        if self._memory:
                            summary = (
                                f"{proposal.action} {proposal.symbol} at ₹{proposal.entry_price:.2f}. "
                                f"Stop: ₹{proposal.stop_loss:.2f}, Target: ₹{proposal.take_profit:.2f}. "
                                f"Confidence: {proposal.confidence:.2f}. "
                                f"Reasoning: {proposal.reasoning}"
                            )
                            await self._memory.store_trade_memory(
                                symbol=proposal.symbol,
                                trade_summary=summary,
                                user_id=self._user_id,
                                agent_id="pm",
                            )

                        logger.info(
                            "PM gate: EXECUTED %s %s @ ₹%.2f (total_today=%d)",
                            proposal.action, proposal.symbol, proposal.entry_price,
                            self._total_executed,
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.error("PM gate: broker execution failed for %s: %s", proposal.symbol, exc)

                self.proposal_queue.task_done()

            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                logger.error("SwarmOrchestrator: PM gate loop error: %s", exc)
                await asyncio.sleep(1)

    # ── Loop 4: Health Monitor ─────────────────────────────────────────────

    async def _health_monitor_loop(self) -> None:
        """Log health diagnostics and circuit breaker state every 10 seconds."""
        logger.info("SwarmOrchestrator: health monitor started")

        while self._running:
            try:
                await asyncio.sleep(10)

                if not self._running:
                    break

                # Circuit breaker state
                if self._circuit_breaker:
                    state = await self._circuit_breaker.get_state()
                    if state != "CLOSED":
                        diagnostics = await self._circuit_breaker.get_diagnostics()
                        logger.critical(
                            "CIRCUIT BREAKER: %s | diagnostics=%s", state, diagnostics
                        )

                # Queue depths
                task_q_size = self.task_queue.qsize()
                proposal_q_size = self.proposal_queue.qsize()

                if task_q_size > 100:
                    logger.warning(
                        "SwarmOrchestrator: task queue depth=%d (possible overload)",
                        task_q_size,
                    )

                # Anomaly detector stats
                if self._anomaly_detector:
                    stats = self._anomaly_detector.stats()
                    logger.debug("AnomalyDetector stats: %s", stats)

            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                logger.error("SwarmOrchestrator: health monitor error: %s", exc)
                await asyncio.sleep(10)

    # ── Loop 5: Nightly Consolidation ──────────────────────────────────────

    async def _consolidation_loop(self) -> None:
        """Run nightly_consolidation once after market close (16:00 IST)."""
        logger.info("SwarmOrchestrator: consolidation loop started")
        consolidated_today = False

        from zoneinfo import ZoneInfo
        tz_ist = ZoneInfo("Asia/Kolkata")

        while self._running:
            try:
                await asyncio.sleep(60)
                if not self._running:
                    break

                now_ist = datetime.now(tz=tz_ist)

                # Reset flag at midnight
                if now_ist.hour == 0:
                    consolidated_today = False

                # Run at 16:00 to 16:05
                is_post_close = now_ist.hour == 16 and now_ist.minute < 5

                if is_post_close and not consolidated_today and self._memory:
                    try:
                        logger.info("SwarmOrchestrator: triggering nightly memory consolidation...")
                        stats = await self._memory.nightly_consolidation(self._user_id)
                        logger.info("SwarmOrchestrator: Nightly consolidation complete: %s", stats)
                        consolidated_today = True
                    except Exception as exc:  # noqa: BLE001
                        logger.error("SwarmOrchestrator: Nightly consolidation failed: %s", exc)

            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                logger.error("SwarmOrchestrator: consolidation loop error: %s", exc)
                await asyncio.sleep(60)

    # ── Helpers ────────────────────────────────────────────────────────────

    def _is_market_hours(self) -> bool:
        """Check if the current time is within NSE market hours (IST)."""
        now = datetime.now(tz=timezone.utc).astimezone()
        # Parse "HH:MM" settings
        open_h, open_m = map(int, settings.swarm_market_open_time.split(":"))
        close_h, close_m = map(int, settings.swarm_market_close_time.split(":"))

        # Convert to IST (UTC+5:30)
        from zoneinfo import ZoneInfo
        ist = ZoneInfo("Asia/Kolkata")
        now_ist = datetime.now(tz=ist)

        market_open = now_ist.replace(hour=open_h, minute=open_m, second=0, microsecond=0)
        market_close = now_ist.replace(hour=close_h, minute=close_m, second=0, microsecond=0)
        is_weekday = now_ist.weekday() < 5  # Mon–Fri

        return is_weekday and market_open <= now_ist <= market_close

    async def _get_current_atr_pct(self, symbol: str) -> float:
        """Fetch the latest ATR% for a symbol from Redis for volatility cap."""
        try:
            if self._redis:
                score = await self._redis.zscore("volatility_rank", symbol)
                return float(score) if score is not None else 0.0
        except Exception:  # noqa: BLE001
            pass
        return 0.0

    async def _build_portfolio_state(self, proposal: TradeProposal) -> dict:
        """Build portfolio state dict for the PM evaluation prompt."""
        # Try to get open positions from broker adapter if available
        # Falls back to empty state if broker position data is unavailable
        try:
            if hasattr(self._broker_executor, "get_positions"):
                positions = await self._broker_executor.get_positions()
                equity = await self._broker_executor.get_equity()
            else:
                positions = []
                equity = 100_000.0  # Safe fallback
        except Exception:  # noqa: BLE001
            positions = []
            equity = 100_000.0

        # Symbol trades today (from vol cap state)
        trades_today = 0
        if self._vol_cap:
            remaining = self._vol_cap.remaining_trades(
                proposal.symbol,
                atr_pct=await self._get_current_atr_pct(proposal.symbol),
            )
            from quantioa.config import settings as _s
            cap = _s.vol_cap_low_atr_max_trades  # Approximate
            trades_today = max(0, cap - remaining)

        state = PortfolioManager.get_portfolio_state(
            broker_positions=positions,
            total_equity=equity,
            universe=self._pm.universe,
        )
        state["symbol_trades_today"] = trades_today
        return state
