"""
AI Advisory Supervisor — decoupled background supervisor for multi-agent inference (Phase 0).

Runs outside the tick-processing hot path:
- Wakes periodically (every 60 minutes) for macro synchronization.
- Listens for asynchronous breakout events flagged by the trading engine.
- Invokes LangGraph multi-agent reasoning chain out-of-band.
- Writes fresh AdvisoryState into Redis (TTL: 2h) and updates local cache.
- Hardened: LLM/Gemini failures never crash or freeze tick processing.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
import time
from typing import Any, Callable

from quantioa.engine.advisory import AdvisoryCache, AdvisoryState
from quantioa.llm.workflows import build_trading_decision_graph, TradingDecisionState

logger = logging.getLogger(__name__)


class AIAdvisorySupervisor:
    """Manages asynchronous out-of-band AI advisory evaluations."""

    def __init__(
        self,
        symbols: list[str],
        advisory_cache: AdvisoryCache,
        sync_interval_seconds: float = 3600.0,  # 60 minutes default
        graph: Any | None = None,
    ) -> None:
        self.symbols = symbols
        self.advisory_cache = advisory_cache
        self.sync_interval_seconds = sync_interval_seconds
        self.graph = graph or build_trading_decision_graph()

        self._breakout_queue: asyncio.Queue[str] = asyncio.Queue()
        self._running = False
        self._periodic_task: asyncio.Task | None = None
        self._breakout_task: asyncio.Task | None = None
        self._consecutive_failures = 0
        self._last_successful_sync: float = 0.0

    async def start(self) -> None:
        """Start background supervisor tasks (idempotent)."""
        if self._running and self._periodic_task and not self._periodic_task.done():
            return
        self._running = True
        self._periodic_task = asyncio.create_task(self._periodic_sync_loop())
        self._breakout_task = asyncio.create_task(self._breakout_listener_loop())
        logger.info(
            "AIAdvisorySupervisor started for symbols=%s (sync interval: %.0fs)",
            self.symbols,
            self.sync_interval_seconds,
        )

    async def stop(self) -> None:
        """Stop background supervisor tasks.

        Bounded so an in-flight LLM call can NEVER stall the caller: tasks are
        cancelled and awaited with a short timeout, then abandoned if needed.
        """
        self._running = False
        tasks = [t for t in (self._periodic_task, self._breakout_task) if t is not None]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError, asyncio.TimeoutError, Exception):
                await asyncio.wait_for(task, timeout=2.0)
        self._periodic_task = None
        self._breakout_task = None
        logger.info("AIAdvisorySupervisor stopped.")

    def trigger_breakout_advisory(self, symbol: str) -> None:
        """Non-blocking signal called from the tick path to request fresh advisory."""
        if self._running:
            try:
                self._breakout_queue.put_nowait(symbol)
                logger.info("Technical breakout advisory queued for %s", symbol)
            except asyncio.QueueFull:
                logger.warning("Breakout queue full, skipping advisory trigger for %s", symbol)

    async def _periodic_sync_loop(self) -> None:
        """Periodic macro synchronization loop."""
        while self._running:
            try:
                for symbol in self.symbols:
                    await self._execute_advisory_inference(symbol, trigger_reason="PERIODIC_60M")
                await asyncio.sleep(self.sync_interval_seconds)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Error in periodic advisory sync: %s", e)
                await asyncio.sleep(10.0)

    async def _breakout_listener_loop(self) -> None:
        """Consumes asynchronous breakout requests from the queue."""
        while self._running:
            try:
                symbol = await self._breakout_queue.get()
                await self._execute_advisory_inference(symbol, trigger_reason="CONFIRMED_BREAKOUT")
                self._breakout_queue.task_done()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Error processing breakout advisory: %s", e)
                await asyncio.sleep(1.0)

    def set_indicator_getter(self, getter: Callable[[str], dict[str, float]]) -> None:
        """Register a callback to supply live streaming indicators on inference runs."""
        self._indicator_getter = getter

    async def evaluate_now(
        self, symbol: str, indicators: dict[str, float] | None = None
    ) -> AdvisoryState | None:
        """Immediately trigger out-of-band multi-agent inference for a symbol."""
        return await self._execute_advisory_inference(
            symbol, trigger_reason="MANUAL_USER_REQUEST", indicators=indicators
        )

    async def _execute_advisory_inference(
        self,
        symbol: str,
        trigger_reason: str = "MANUAL",
        indicators: dict[str, float] | None = None,
    ) -> AdvisoryState | None:
        """Execute the multi-agent workflow out-of-band and update the advisory cache."""
        t_start = time.time()
        logger.info("Executing async AI advisory inference for %s (reason: %s)...", symbol, trigger_reason)

        live_indicators = indicators or (
            getattr(self, "_indicator_getter", lambda s: {})(symbol)
        )

        state: TradingDecisionState = {
            "symbol": symbol,
            "indicators": live_indicators or {},
            "current_params": {"stop_loss_pct": 0.02, "kelly_fraction": 0.25, "min_confidence": 0.6},
            "recent_performance": {},
            "retry_count": 0,
            "trigger_reason": trigger_reason,
            "is_anomaly": trigger_reason in ("CONFIRMED_BREAKOUT", "ANOMALY", "RETRACTION"),
        }

        try:
            result = await self.graph.ainvoke(state)

            final_signal = result.get("final_signal") or result.get("technical_signal") or "HOLD"
            confidence = float(result.get("confidence") or result.get("technical_confidence") or 0.65)
            sentiment_score = float(result.get("sentiment_score", 0.0))
            risk_multiplier = float(result.get("risk_multiplier", 1.0))
            stop_loss = result.get("suggested_stop_loss")
            invalidation_price = float(stop_loss) if stop_loss is not None else None
            reasoning = result.get("reasoning") or result.get("technical_reasoning") or ""

            # Map signal to directional bias
            if final_signal in ("BUY", "LONG"):
                bias = "LONG_ONLY"
                regime = "BULLISH"
            elif final_signal in ("SELL", "SHORT"):
                bias = "SHORT_ONLY"
                regime = "BEARISH"
            else:
                bias = "NEUTRAL"
                regime = "RANGE_BOUND"

            if not reasoning:
                rsi_val = live_indicators.get("rsi")
                rsi_txt = f" (RSI: {rsi_val:.1f})" if rsi_val else ""
                reasoning = f"{regime} regime active{rsi_txt}. Advisory bias: {bias} (conf: {confidence*100:.0f}%). Sizing scaled to {risk_multiplier:.1f}x."

            advisory = AdvisoryState(
                symbol=symbol,
                regime=regime,
                bias=bias,
                sentiment_score=sentiment_score,
                confidence=confidence,
                risk_multiplier=risk_multiplier,
                invalidation_price=invalidation_price,
                reasoning=reasoning,
                ttl_seconds=7200,  # 2 hours TTL
                timestamp=time.time(),
            )

            await self.advisory_cache.set_advisory(advisory)
            self._consecutive_failures = 0
            self._last_successful_sync = time.time()

            logger.info(
                "AI Advisory updated for %s in %.2fs: regime=%s, bias=%s, conf=%.2f, risk_mult=%.2f",
                symbol,
                time.time() - t_start,
                regime,
                bias,
                confidence,
                risk_multiplier,
            )
            return advisory

        except Exception as exc:
            self._consecutive_failures += 1
            logger.warning(
                "AI advisory inference failed for %s (consecutive failures=%d): %s. "
                "Trading engine continues safely on degradation ladder.",
                symbol,
                self._consecutive_failures,
                exc,
            )
            return None

    @property
    def status(self) -> dict[str, Any]:
        return {
            "running": self._running,
            "symbols": self.symbols,
            "sync_interval_seconds": self.sync_interval_seconds,
            "consecutive_failures": self._consecutive_failures,
            "last_successful_sync": self._last_successful_sync,
            "queue_size": self._breakout_queue.qsize(),
        }
