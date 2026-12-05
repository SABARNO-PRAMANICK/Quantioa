from __future__ import annotations

import logging
import asyncio
import os
import time
from typing import Any

from quantioa.config import settings
from quantioa.engine.advisory import AdvisoryCache, AdvisoryState, DegradationLevel
from quantioa.models.types import Tick, Position, TradeSignal
from quantioa.llm.workflows import build_trading_decision_graph, TradingDecisionState
from quantioa.services.sentiment.cache import SentimentCache
from quantioa.services.sentiment.reader import SentimentReader

logger = logging.getLogger(__name__)

# Minimum materiality for NEW entries: the momentum push (MACD histogram, in
# price units) must exceed this many basis points of price — roughly the
# round-trip taker cost (~5 bps at 0.025%/side). Below it a signal is micro-noise
# and must stay HOLD: flipping positions on ±0.00 MACD crosses is pure fee bleed.
# Env-tunable; set 0 to disable the gate.
MIN_SIGNAL_EDGE_BPS = float(os.environ.get("MIN_SIGNAL_EDGE_BPS", "2.0"))


class AITradingStrategy:
    """Core AI Trading Strategy with Decoupled Hot Path & Degradation Ladder (Phase 0).
    
    Modes:
    1. Decoupled Mode (Hot Path <1ms):
       Reads advisory from AdvisoryCache (Redis 2h TTL + in-memory store)
       Evaluates L0-L4 degradation ladder and indicator triggers in <0.5ms.
       Never executes blocking HTTP/LLM calls on tick reception.
    2. Legacy Synchronous Mode:
       Directly invokes LangGraph graph for batch/offline test harnesses.
    """

    def __init__(
        self,
        symbol: str,
        cache: SentimentCache | None = None,
        advisory_cache: AdvisoryCache | None = None,
        decoupled_mode: bool = False,
        supervisor: Any | None = None,
        inactivity_gate: Any | None = None,
    ):
        self.symbol = symbol
        self.graph = build_trading_decision_graph()
        
        # Initialize Sentiment components
        self.sentiment_cache = cache or SentimentCache()
        self.sentiment_reader = SentimentReader(self.sentiment_cache)
        
        # Decoupled advisory cache & supervisor (Phase 0)
        self.advisory_cache = advisory_cache or AdvisoryCache()
        self.decoupled_mode = decoupled_mode
        self.supervisor = supervisor
        self.inactivity_gate = inactivity_gate

        self.latest_tick: Tick | None = None
        self.current_position: Position | None = None
        self.indicators: dict[str, float] = {}

    async def initialize(self):
        """Connect to resources."""
        await self.sentiment_cache.connect()
        logger.info("AITradingStrategy initialized for %s (decoupled_mode=%s)", self.symbol, self.decoupled_mode)

    async def _fetch_performance_metrics(self) -> dict[str, Any]:
        """Fetch real performance metrics from Redis cache or return conservative defaults."""
        try:
            import redis.asyncio as aioredis
            r = aioredis.from_url(settings.redis_url, decode_responses=True)
            data = await r.hgetall(f"strategy_metrics:{self.symbol}")  # type: ignore
            await r.aclose()
            if data:
                return {
                    "win_rate": float(data.get("win_rate", 0.5)),
                    "sharpe_ratio": float(data.get("sharpe_ratio", 0.0)),
                    "max_drawdown": float(data.get("max_drawdown", 0.0)),
                    "total_trades": int(data.get("total_trades", 0)),
                }
        except Exception as e:
            logger.debug("Could not fetch cached metrics for %s: %s", self.symbol, e)

        return {
            "win_rate": 0.5,
            "sharpe_ratio": 0.0,
            "max_drawdown": 0.0,
            "total_trades": 0,
        }

    async def on_tick(self, tick: Tick, indicators: dict[str, float], position: Position | None) -> dict[str, Any]:
        """Process a new market tick and generate a trading decision.
        
        In decoupled mode, this executes in sub-millisecond CPU time (<1ms)
        without blocking on upstream AI inference.
        """
        self.latest_tick = tick
        self.indicators = indicators
        self.current_position = position

        # ── Fast Hot Path (Decoupled Mode) ──────────────────────────────────
        if self.decoupled_mode:
            return await self._on_tick_decoupled(tick, indicators, position)

        # ── Legacy Synchronous Mode (Direct LangGraph invocation) ────────────
        state: TradingDecisionState = {
            "symbol": self.symbol,
            "indicators": indicators,
            "current_params": {
                "stop_loss_pct": settings.default_stop_loss_pct,
                "kelly_fraction": settings.default_kelly_fraction,
                "min_confidence": settings.min_confidence_threshold,
            },
            "recent_performance": await self._fetch_performance_metrics(),
            "retry_count": 0,
        }

        try:
            result = await self.graph.ainvoke(state)
            
            signal = result.get("final_signal", "HOLD")
            confidence = result.get("confidence", 0.0)
            reasoning = result.get("reasoning", "")
            sentiment_score = result.get("sentiment_score", 0.0)
            
            logger.info(
                "AI Decision for %s: %s (Conf: %.2f, Sent: %.2f)", 
                self.symbol, signal, confidence, sentiment_score
            )
            
            return {
                "signal": signal,
                "confidence": confidence,
                "reasoning": reasoning,
                "sentiment_score": sentiment_score,
                "metadata": result.get("optimization_response", {}),
            }

        except Exception as e:
            logger.error("Strategy execution failed: %s", e, exc_info=True)
            return {
                "signal": "HOLD",
                "confidence": 0.0,
                "reasoning": f"Strategy Error: {e}",
                "sentiment_score": 0.0,
            }

    async def _on_tick_decoupled(
        self,
        tick: Tick,
        indicators: dict[str, float],
        position: Position | None,
    ) -> dict[str, Any]:
        """Sub-millisecond decoupled tick evaluation using cached AI advisory."""
        advisory, degradation, risk_mult = await self.advisory_cache.get_advisory(self.symbol)
        now = time.time()
        advisory_age = (now - advisory.timestamp) if advisory else 0.0

        # Level 4: Emergency Defense (Freeze all entries)
        if degradation == DegradationLevel.L4_EMERGENCY_DEFENSE:
            return {
                "signal": "HOLD",
                "confidence": 0.0,
                "reasoning": "L4 Emergency Defense Active: All new entries frozen",
                "sentiment_score": 0.0,
                "degradation_level": degradation.value,
                "risk_multiplier": 0.0,
                "advisory_age_sec": advisory_age,
            }

        # Invalidation check (AI stop-loss price cross)
        if advisory and advisory.invalidation_price is not None and position is not None:
            side_str = getattr(position, "side", "")
            if hasattr(side_str, "value"):
                side_str = side_str.value
            side_str = str(side_str).upper()

            if "LONG" in side_str and tick.close <= advisory.invalidation_price:
                return {
                    "signal": "SELL",
                    "confidence": 0.95,
                    "reasoning": f"Advisory invalidation level breached: {tick.close} <= {advisory.invalidation_price}",
                    "sentiment_score": advisory.sentiment_score,
                    "degradation_level": degradation.value,
                    "risk_multiplier": risk_mult,
                    "advisory_age_sec": advisory_age,
                }
            if "SHORT" in side_str and tick.close >= advisory.invalidation_price:
                return {
                    "signal": "BUY",
                    "confidence": 0.95,
                    "reasoning": f"Advisory invalidation level breached: {tick.close} >= {advisory.invalidation_price}",
                    "sentiment_score": advisory.sentiment_score,
                    "degradation_level": degradation.value,
                    "risk_multiplier": risk_mult,
                    "advisory_age_sec": advisory_age,
                }

        rsi = indicators.get("rsi", 50.0)
        ema_9 = indicators.get("ema_9", tick.close)
        ema_21 = indicators.get("ema_21", tick.close)
        macd_hist = indicators.get("macd_hist", 0.0)
        min_edge = abs(tick.close) * MIN_SIGNAL_EDGE_BPS / 10_000.0 if MIN_SIGNAL_EDGE_BPS > 0 else 0.0
        has_edge = abs(macd_hist) >= min_edge

        # Level 3: Deterministic-Only (Gemini unreachable / expired)
        if degradation == DegradationLevel.L3_DETERMINISTIC:
            if ema_9 > ema_21 and rsi < 65.0 and macd_hist >= 0 and has_edge:
                signal = "BUY"
                conf = 0.65
                reason = "L3 Deterministic: Bullish EMA crossover with positive MACD momentum"
            elif ema_9 < ema_21 and rsi > 35.0 and macd_hist <= 0 and has_edge:
                signal = "SELL"
                conf = 0.65
                reason = "L3 Deterministic: Bearish EMA crossover with negative MACD momentum"
            else:
                signal = "HOLD"
                conf = 0.50
                reason = "L3 Deterministic: Technical indicators neutral"

            return {
                "signal": signal,
                "confidence": conf,
                "reasoning": reason,
                "sentiment_score": 0.0,
                "degradation_level": degradation.value,
                "risk_multiplier": risk_mult,
                "advisory_age_sec": advisory_age,
            }

        # Level 0, 1, 2: AI-Guided Directional Execution
        bias = advisory.bias if advisory else "NEUTRAL"
        base_ai_reason = advisory.reasoning if (advisory and advisory.reasoning) else ""

        if bias == "LONG_ONLY":
            if rsi < 70.0 and (ema_9 >= ema_21 or macd_hist >= 0) and has_edge:
                signal = "BUY"
                conf = max(0.65, advisory.confidence)
                reason = f"{degradation.value}: {base_ai_reason or 'Bullish trend bias'} | Technical confluence: RSI {rsi:.1f}, EMA9 >= EMA21, MACD hist {macd_hist:+.2f}"
            elif position and "LONG" in str(getattr(position, "side", "")).upper() and rsi > 75.0:
                signal = "SELL"
                conf = 0.80
                reason = f"{degradation.value}: Overbought exit trigger for active long (RSI: {rsi:.1f} > 75.0)"
            else:
                signal = "HOLD"
                conf = 0.52
                reason = f"{degradation.value}: Long bias active ({base_ai_reason[:60] if base_ai_reason else 'Macro bullish'}). Awaiting technical momentum entry (RSI: {rsi:.1f})"

        elif bias == "SHORT_ONLY":
            if rsi > 30.0 and (ema_9 <= ema_21 or macd_hist <= 0) and has_edge:
                signal = "SELL"
                conf = max(0.65, advisory.confidence)
                reason = f"{degradation.value}: {base_ai_reason or 'Bearish trend bias'} | Technical confluence: RSI {rsi:.1f}, EMA9 <= EMA21, MACD hist {macd_hist:+.2f}"
            elif position and "SHORT" in str(getattr(position, "side", "")).upper() and rsi < 25.0:
                signal = "BUY"
                conf = 0.80
                reason = f"{degradation.value}: Oversold cover trigger for active short (RSI: {rsi:.1f} < 25.0)"
            else:
                signal = "HOLD"
                conf = 0.52
                reason = f"{degradation.value}: Short bias active ({base_ai_reason[:60] if base_ai_reason else 'Macro bearish'}). Awaiting breakdown entry (RSI: {rsi:.1f})"

        else:
            # Neutral / Two-Way dynamic regime evaluation
            if ema_9 > ema_21 and macd_hist > 0.0 and rsi < 62.0 and has_edge:
                signal = "BUY"
                conf = 0.72
                reason = f"{degradation.value}: Dynamic Bullish Impulse — EMA9 > EMA21 cross with expanding MACD momentum ({macd_hist:+.2f}, RSI {rsi:.1f})"
            elif ema_9 < ema_21 and macd_hist < 0.0 and rsi > 38.0 and has_edge:
                signal = "SELL"
                conf = 0.72
                reason = f"{degradation.value}: Dynamic Bearish Impulse — EMA9 < EMA21 cross with negative MACD momentum ({macd_hist:+.2f}, RSI {rsi:.1f})"
            else:
                signal = "HOLD"
                conf = 0.50
                reason = f"{degradation.value}: Range Equilibrium (RSI: {rsi:.1f}, MACD: {macd_hist:+.2f}) — Capital preserved awaiting directional breakout"

        # Check for confirmed breakout to asynchronously alert supervisor
        atr = indicators.get("atr", 0.0)
        if atr > 0 and self.supervisor is not None:
            if abs(tick.close - tick.open) > 2.0 * atr:
                self.supervisor.trigger_breakout_advisory(self.symbol)

        # Inactivity Gate Check (Low-Volatility Chop Suppression)
        if self.inactivity_gate is not None and "adx" in indicators and "atr_rank" in indicators:
            gate_status = self.inactivity_gate.evaluate(
                adx=indicators["adx"],
                atr_rank=indicators["atr_rank"],
                timestamp=tick.timestamp,
            )
            # Only suppress new entries when flat; position closures are always allowed
            if not gate_status.is_entry_allowed and position is None and signal in ("BUY", "SELL"):
                signal = "HOLD"
                reason = f"Inactivity Gate Active: {gate_status.reason}"

        return {
            "signal": signal,
            "confidence": conf,
            "reasoning": reason,
            "sentiment_score": advisory.sentiment_score if advisory else 0.0,
            "degradation_level": degradation.value,
            "risk_multiplier": risk_mult,
            "advisory_age_sec": advisory_age,
        }
