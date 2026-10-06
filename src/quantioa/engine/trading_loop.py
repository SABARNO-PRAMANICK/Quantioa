"""
Trading Loop — the main orchestrator.

Each cycle:
1. Receive tick data
2. Update indicators
3. Run increments (OFI, volatility, Kelly)
4. Generate signal
5. Check risk
6. Confirm trade
7. Evaluate execution strategy (Phase 6: slippage prediction + TWAP/VWAP)
8. Execute via broker adapter
9. Update risk tracking

Phase 6 Additions:
- ExecutionManager integration (slippage prediction, TWAP/VWAP scheduling)
- Synchronous Block-and-Skip AI Architecture
- Latency and slippage tracking via ExecutionMetrics

Works with any BrokerAdapter (Hyperliquid, Paper, etc.)
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from quantioa.broker.base import BrokerAdapter
from quantioa.config import settings
from quantioa.data.sample_data import generate_order_book
from quantioa.engine.signal_generator import SignalGenerator, SignalOutput
from quantioa.engine.trade_confirmation import ConfirmationResult, TradeConfirmation
from quantioa.increments.inc1_microstructure import OrderFlowAnalyzer
from quantioa.increments.inc2_volatility import VolatilityRegimeDetector
from quantioa.increments.inc4_kelly import KellyCriterionSizer
from quantioa.increments.inc8_execution import ExecutionManager
from quantioa.indicators.suite import StreamingIndicatorSuite
from quantioa.models.enums import ExecutionStrategy, TradeSide, VolatilityRegime
from quantioa.models.types import (
    ExecutionMetrics,
    IntentToTrade,
    Order,
    TradeResult,
)
from quantioa.engine.event_types import MarketEvent
from quantioa.engine.data_source import DataSource
from quantioa.risk.framework import RiskFramework
from quantioa.services.sentiment.cache import SentimentCache
from quantioa.services.sentiment.reader import SentimentReader
from quantioa.services.sentiment.sentiment_weights import SentimentWeighter

logger = logging.getLogger(__name__)


def _sig_val(signal_field) -> str:
    """Safely extract signal string from either an enum or a plain string."""
    return signal_field.value if hasattr(signal_field, 'value') else str(signal_field)


@dataclass
class LoopStats:
    """Running statistics for the trading loop."""

    ticks_processed: int = 0
    signals_generated: int = 0
    trades_attempted: int = 0
    trades_executed: int = 0
    trades_rejected: int = 0
    stops_hit: int = 0
    total_pnl: float = 0.0

    # Phase 7: Sentiment tracking
    last_sentiment_score: float = 0.0
    sentiment_age_hours: float = 0.0
    sentiment_stale: bool = True

    # Phase 6: Execution Optimization metrics
    avg_execution_latency_us: float = 0.0
    avg_slippage_bps: float = 0.0
    total_slippage_cost: float = 0.0
    twap_orders: int = 0
    vwap_orders: int = 0
    market_orders: int = 0
    limit_orders: int = 0
    _latency_samples: list[float] = field(default_factory=list)
    _slippage_samples: list[float] = field(default_factory=list)

    def record_execution(self, metrics: ExecutionMetrics) -> None:
        """Update running averages with a new execution."""
        if metrics.total_execution_us > 0:
            self._latency_samples.append(metrics.total_execution_us)
            self.avg_execution_latency_us = (
                sum(self._latency_samples) / len(self._latency_samples)
            )
        if metrics.actual_slippage_bps > 0:
            self._slippage_samples.append(metrics.actual_slippage_bps)
            self.avg_slippage_bps = (
                sum(self._slippage_samples) / len(self._slippage_samples)
            )
            self.total_slippage_cost += metrics.predicted_slippage_bps


class TradingLoop:
    """Main trading loop that orchestrates the entire pipeline.

    Usage:
        loop = TradingLoop(broker=paper_adapter, capital=100_000)
        await loop.run(data_source)
    """

    async def run(self, source: DataSource) -> dict:
        """Run the loop utilizing a DataSource until exhaustion or interruption."""
        logger.info(f"Starting TradingLoop with {source.__class__.__name__}")
        
        async for event in source.get_events():
            if self.collector is not None:
                self.collector.on_tick(event, getattr(event, "timestamp", time.time()))
            await self.process_tick(event)
            
        logger.info("DataSource exhausted. Returning LoopStats.")
        return {"stats": self.summary()}

    def __init__(
        self,
        broker: BrokerAdapter,
        capital: float = 100_000.0,
        symbol: str = "NIFTY50",
        trade_quantity: int = 1,
        min_confidence: float = 0.45,
        atr_multiplier: float = 2.0,
        daily_loss_pct: float = 2.0,
        execution_manager: ExecutionManager | None = None,
        strategy=None,
        ai_mode: bool = False,
        collector: Any | None = None,
        min_stop_distance_pct: float = 0.025,
    ) -> None:
        self.broker = broker
        self.symbol = symbol
        self.capital = capital
        self.trade_qty = trade_quantity
        self.strategy = strategy
        self.ai_mode = ai_mode
        self.collector = collector
        self.min_stop_distance_pct = min_stop_distance_pct

        # Components
        self.indicators = StreamingIndicatorSuite()
        self.ofi = OrderFlowAnalyzer()
        self.volatility = VolatilityRegimeDetector()
        self.kelly = KellyCriterionSizer()
        self.signal_gen = SignalGenerator()
        self.confirmation = TradeConfirmation(min_confidence=min_confidence)
        self.risk = RiskFramework(
            capital=capital,
            daily_loss_pct=daily_loss_pct,
            atr_multiplier=atr_multiplier,
        )
        self.execution_mgr = execution_manager or ExecutionManager()
        self.sentiment_cache = SentimentCache(redis_url=settings.redis_url)
        self.sentiment_reader = SentimentReader(self.sentiment_cache)
        self._cache_connected = False

        # State
        self.stats = LoopStats()
        self._in_position = False
        self._position_side: str = ""
        self._entry_price: float = 0.0
        self._entry_tick_idx: int = 0
        self._last_signal: SignalOutput | None = None
        self._last_confirmation: ConfirmationResult | None = None
        self._last_execution_metrics: ExecutionMetrics | None = None
        self._trade_counter = 0
        self._needs_fresh_data = False  # Block-and-Skip flag
        self._ai_lockout_ticks = 0
        self._ai_sar_cooldown = 0   # AI cannot SAR its own position for N ticks after entry
        self._current_qty: int = 0  # exact qty of the currently open position
        self._post_close_lockout: int = 0  # blocks ALL new entries for N ticks after ANY close
        self._stop_lockout_ticks: int = 50  # configurable: main.py overrides for extreme bull

    async def process_tick(self, tick: MarketEvent) -> dict:
        """Process a single tick through the full pipeline."""
        self.stats.ticks_processed += 1
        if self._ai_lockout_ticks > 0:
            self._ai_lockout_ticks -= 1
        if self._ai_sar_cooldown > 0:
            self._ai_sar_cooldown -= 1
        if self._post_close_lockout > 0:
            self._post_close_lockout -= 1
            # During post-close lockout, skip everything except indicator update
            if not self._in_position:
                snapshot = self.indicators.update(tick) # type: ignore
                return {"action": "COOLDOWN", "tick": tick.close}

        # 1. Update indicators
        snapshot = self.indicators.update(tick) # type: ignore
        # Convert IndicatorSnapshot to dict for signal generator
        ind_values = {
            "rsi": snapshot.rsi,
            "macd_hist": snapshot.macd_hist,
            "macd_line": snapshot.macd_line,
            "macd_signal": snapshot.macd_signal,
            "ema_9": snapshot.ema_9,
            "ema_21": snapshot.ema_21,
            "ema_55": snapshot.ema_55,
            "sma_20": snapshot.sma_20,
            "sma_50": snapshot.sma_50,
            "atr": snapshot.atr,
            "obv": snapshot.obv,
            "vwap": snapshot.vwap,
            "close": tick.close,
        }

        # 2. Update price in broker (for paper trading)
        if hasattr(self.broker, "set_price"):
            self.broker.set_price(tick.symbol, tick.close) # type: ignore

        atr = ind_values["atr"] or tick.close * 0.01  # fallback 1%
        result: dict = {"action": "HOLD", "tick": tick.close}

        # 3. Check existing position for stop-loss / trailing stop
        if self._in_position:
            stop_hit = self.risk.check_position(
                tick.symbol,
                tick.close,
                atr,
                high=tick.high or tick.close,
                low=tick.low or tick.close,
                volume=tick.volume,
                avg_volume=getattr(self.indicators.sma_50, "value", 0.0) or tick.volume,
            )
            if stop_hit:
                side_before = self._position_side
                pnl = await self._close_position(tick, reason="STOP_LOSS")
                # ── Post-close lockout: block ALL new entries ──
                self._post_close_lockout = self._stop_lockout_ticks
                result["action"] = "STOPPED"
                result["side"] = side_before
                result["pnl"] = pnl
                self.stats.stops_hit += 1
                return result

            # Check for native exit signal (opposite direction)
            # Bypass native exits if AI mode is active so AI has full control
            if not getattr(self, "ai_mode", False):
                signal = await self._generate_signal(ind_values, tick)
                if self._should_exit(signal):
                    side_before = self._position_side
                    pnl = await self._close_position(tick, reason="SIGNAL_EXIT")
                    # ── Post-close lockout: block ALL new entries for 50 ticks ──
                    self._post_close_lockout = 50
                    result["action"] = "EXIT"
                    result["side"] = side_before
                    result["pnl"] = pnl
                    result["signal"] = signal
                    return result

            result["action"] = "HOLD_POSITION"
            return result

        # 4. Generate signal for potential new entry
        #    Skip if ANY lockout is active (AI-set or post-close).
        #    This permanently channels entries through the AI pathway in main.py.
        if self._ai_lockout_ticks > 0 or self._post_close_lockout > 0:
            result["action"] = "COOLDOWN"
            return result

        signal = await self._generate_signal(ind_values, tick)
        self._last_signal = signal
        self.stats.signals_generated += 1
        result["signal"] = signal

        # 5. Skip if HOLD
        if _sig_val(signal.signal) == "HOLD":
            return result

        # 5.5 Block native entries if AI mode is active
        # This prevents the native engine from hijacking the execution pipeline
        if getattr(self, "ai_mode", False):
            result["action"] = "AI_ESCALATION"
            return result

        # 6. Confirm trade
        confirmation = self.confirmation.check(
            signal=signal,
            risk_allowed=self.risk.is_trading_allowed(),
            current_position_count=1 if self._in_position else 0,
        )
        self._last_confirmation = confirmation
        result["confirmation"] = confirmation

        # 7. Execute if approved
        if confirmation.approved:
            await self._open_position(tick, signal, atr)
            result["action"] = "ENTRY"
            self.stats.trades_executed += 1
        else:
            self.stats.trades_rejected += 1

        self.stats.trades_attempted += 1
        return result

    async def _generate_signal(self, ind: dict, tick: MarketEvent) -> SignalOutput:
        """Run all increments and generate combined signal."""
        if self.strategy:
            return await self.strategy.on_tick(tick, ind)
            
        # OFI via synthetic order book from tick data
        bias = (tick.close - tick.open) / max(tick.high - tick.low, 0.01)
        order_book = generate_order_book(
            mid_price=tick.close,
            bias=max(min(bias, 0.8), -0.8),
            base_qty=int(tick.volume / 10),
        )
        ofi_result = self.ofi.analyze(order_book)
        ofi_dict = {
            "signal_strength": ofi_result.imbalance_strength,
            "direction": 1 if ofi_result.ofi > 0 else (-1 if ofi_result.ofi < 0 else 0),
        }

        # Volatility regime
        atr = ind.get("atr", tick.close * 0.01)
        regime_result = self.volatility.detect(atr=atr, close_price=tick.close)
        regime = VolatilityRegime(regime_result.regime.value)
        regime_dict = {
            "regime": regime.value,
            "position_multiplier": regime_result.position_size_multiplier,
        }

        # Sentiment Analysis (Phase 7)
        if not self._cache_connected:
            await self.sentiment_cache.connect()
            self._cache_connected = True
        
        sentiment = await self.sentiment_reader.get_sentiment(tick.symbol)
        sent_weighted, sent_influence = SentimentWeighter.compute_signal_contribution(
            sentiment.factors, regime
        )
        sentiment_dict = {
            "weighted_score": sent_weighted,
            "influence_multiplier": sent_influence,
            "stale": sentiment.stale,
        }
        
        # Track sentiment stats
        self.stats.last_sentiment_score = sent_weighted
        self.stats.sentiment_age_hours = sentiment.age_hours
        self.stats.sentiment_stale = sentiment.stale

        # Kelly (uses trade history — returns conservative defaults if not enough history)
        stop_price = tick.close - atr * 2
        kelly_result = self.kelly.calculate(
            capital=self.capital,
            entry_price=tick.close,
            stop_loss_price=stop_price,
        )
        kelly_dict = {
            "kelly_fraction": kelly_result.fractional_kelly,
            "is_active": kelly_result.is_active,
        }

        return self.signal_gen.generate(
            indicators=ind,
            ofi_result=ofi_dict,
            regime_result=regime_dict,
            kelly_result=kelly_dict,
            sentiment_result=sentiment_dict,
        )

    async def _open_position(
        self,
        tick: MarketEvent,
        signal: SignalOutput,
        atr: float,
        custom_qty: int | None = None,
        custom_sl: float | None = None,
        custom_tp: float | None = None,
        is_extreme_bull: bool = False,
    ) -> None:
        """Open a new position using the ExecutionManager.

        Phase 6: Evaluates slippage, selects optimal execution strategy
        (MARKET/LIMIT/TWAP/VWAP), and records execution metrics.
        """
        side = TradeSide.LONG if _sig_val(signal.signal) == "BUY" else TradeSide.SHORT
        exec_start = time.perf_counter_ns()

        # Phase 6: Evaluate execution strategy via slippage prediction
        order_book = await self.broker.get_order_book_snapshot(tick.symbol)
        atr_pct = (atr / tick.close * 100) if tick.close > 0 else 1.0

        qty = custom_qty if custom_qty is not None else self.trade_qty

        plan = self.execution_mgr.evaluate(
            order_quantity=qty,
            order_book=order_book,
            side=side,
            atr_pct=atr_pct,
        )

        metrics = ExecutionMetrics(
            predicted_slippage_bps=plan.predicted_slippage_pct * 100,
        )

        # Execute based on chosen strategy
        if plan.strategy in (ExecutionStrategy.TWAP, ExecutionStrategy.VWAP):
            parent = self.execution_mgr.create_schedule(
                strategy=plan.strategy,
                symbol=tick.symbol,
                side=side,
                total_quantity=qty,
                current_price=tick.close,
            )
            # Execute all child orders sequentially
            for child in parent.children:
                child_order = Order(
                    symbol=tick.symbol,
                    side=side,
                    quantity=child.quantity,
                )
                resp = await self.broker.place_order(child_order)
                fill_price = resp.filled_price or tick.close
                self.execution_mgr.record_fill(child, fill_price, child.quantity)
                metrics.broker_latency_ms = max(metrics.broker_latency_ms, resp.latency_ms)

            self.execution_mgr.update_parent(parent)
            actual_price = parent.average_fill_price or tick.close
            metrics.actual_slippage_bps = parent.total_slippage_bps

            if plan.strategy == ExecutionStrategy.TWAP:
                self.stats.twap_orders += 1
            else:
                self.stats.vwap_orders += 1

            logger.info(
                "ENTRY %s %s x%d via %s (%d slices) @ avg $%.2f",
                side.value, tick.symbol, qty,
                plan.strategy.value, len(parent.children), actual_price,
            )
        else:
            # MARKET or LIMIT — single order
            order = Order(
                symbol=tick.symbol,
                side=side,
                quantity=qty,
            )
            resp = await self.broker.place_order(order)
            actual_price = resp.filled_price or tick.close
            metrics.broker_latency_ms = resp.latency_ms

            if resp.filled_price and tick.close > 0:
                metrics.actual_slippage_bps = (
                    abs(resp.filled_price - tick.close) / tick.close * 10_000
                )

            if plan.strategy == ExecutionStrategy.MARKET:
                self.stats.market_orders += 1
            else:
                self.stats.limit_orders += 1

            logger.info(
                "ENTRY %s %s x%d via %s @ $%.2f (conf=%.2f)",
                side.value, tick.symbol, qty,
                plan.strategy.value, actual_price, signal.confidence,
            )

        # Record execution latency
        exec_end = time.perf_counter_ns()
        metrics.total_execution_us = (exec_end - exec_start) / 1_000
        self._last_execution_metrics = metrics
        self.stats.record_execution(metrics)

        # Warn if latency exceeds 5ms target
        if metrics.broker_latency_ms > 5:
            logger.warning(
                "Broker latency %dms exceeds 5ms target for %s",
                metrics.broker_latency_ms, tick.symbol,
            )

        # Apply 0.005% institutional slippage penalty on entry
        slippage_factor = 1.00005 if side == TradeSide.LONG else 0.99995
        self._entry_price = tick.close * slippage_factor
        
        self._in_position = True
        self._position_side = side.value
        self._current_qty = qty
        self._entry_tick_idx = self.stats.ticks_processed
        self._trade_counter += 1

        natr = (atr / tick.close * 100) if tick.close > 0 else 0.0
        # Register with risk framework using the actual slipped price and live NATR
        self.risk.register_position(
            tick.symbol, side.value, self._entry_price, atr, custom_sl, custom_tp,
            natr=natr, is_extreme_bull=is_extreme_bull, min_stop_distance_pct=self.min_stop_distance_pct,
        ) # type: ignore

        if self.collector is not None:
            trade_id = f"T-{self._trade_counter}"
            self.collector.record_order_execution(
                trade_id=trade_id,
                side=side.value,
                entry_price=self._entry_price,
                position_size_usd=self._entry_price * qty,
                quantity=qty,
                stop_loss=custom_sl,
                take_profit=custom_tp,
            )

    async def _close_position(self, tick: MarketEvent, reason: str = "") -> float:
        """Close current position and return P&L."""
        # Use _current_qty (actual opened qty) — not trade_qty (the ceiling)
        close_qty = self._current_qty if self._current_qty > 0 else self.trade_qty
        
        # Apply 0.005% institutional slippage penalty on exit
        if self._position_side == "LONG":
            exit_price = tick.close * 0.99995  # selling to close = filled lower
            pnl = (exit_price - self._entry_price) * close_qty
            side = TradeSide.SHORT
        else:
            exit_price = tick.close * 1.00005  # buying to close = filled higher
            pnl = (self._entry_price - exit_price) * close_qty
            side = TradeSide.LONG

        order = Order(symbol=tick.symbol, side=side, quantity=close_qty)
        await self.broker.place_order(order)

        self.risk.record_trade_pnl(pnl)
        self.risk.close_position(tick.symbol)
        self.stats.total_pnl += pnl

        # Record for Kelly criterion
        trade_result = TradeResult(
            id=f"T-{self._trade_counter}",
            symbol=tick.symbol,
            side=TradeSide.LONG if self._position_side == "LONG" else TradeSide.SHORT,
            quantity=self.trade_qty,
            entry_price=self._entry_price,
            exit_price=exit_price,
            entry_time=float(self._entry_tick_idx),
            exit_time=float(self.stats.ticks_processed),
            exit_reason=reason,
        )
        self.kelly.add_trade(trade_result)

        logger.info(
            "EXIT %s %s @ $%.2f | P&L: $%.2f (%s)",
            self._position_side, tick.symbol, tick.close, pnl, reason,
        )

        if self.collector is not None:
            trade_id = f"T-{self._trade_counter}"
            trade_notional = self._entry_price * close_qty
            pnl_pct = (pnl / trade_notional * 100.0) if trade_notional > 0 else 0.0
            self.collector.settle_trade(
                trade_id=trade_id,
                exit_price=exit_price,
                pnl_usd=pnl,
                pnl_pct=pnl_pct,
                exit_reason=reason,
                exit_time=getattr(tick, "timestamp", time.time()),
            )

        self._in_position = False
        self._position_side = ""
        self._entry_price = 0.0
        self._current_qty = 0
        # Note: _post_close_lockout is set by the CALLER (process_tick or main.py)
        # because we need to distinguish which code path sets the cooldown length

        return pnl

    def _should_exit(self, signal: SignalOutput) -> bool:
        """Check if signal suggests closing current position."""
        if getattr(signal, "is_ai_signal", False):
            sv = _sig_val(signal.signal)
            if self._position_side == "LONG" and sv == "SELL":
                return True
            if self._position_side == "SHORT" and sv == "BUY":
                return True
            return False

        if self._ai_lockout_ticks > 0:
            # AI lock active, need extremely high conviction to override
            sv = _sig_val(signal.signal)
            if self._position_side == "LONG" and sv == "SELL":
                return signal.confidence > 0.8  # Usually it was 0.4
            if self._position_side == "SHORT" and sv == "BUY":
                return signal.confidence > 0.8
            return False

        sv = _sig_val(signal.signal)
        if sv == "HOLD":
            return False
        if self._position_side == "LONG" and sv == "SELL":
            return signal.confidence > 0.4
        if self._position_side == "SHORT" and sv == "BUY":
            return signal.confidence > 0.4
        return False

    async def fetch_fresh_tick(self) -> MarketEvent | None:
        """Fetch the absolute latest market snapshot after AI decision.

        Phase 6 Block-and-Skip: Called after the AI returns a decision
        to ensure the next loop iteration uses current data, not the
        stale backlog that accumulated during the 1-2 minute AI call.
        """
        try:
            quote = await self.broker.get_quote(self.symbol)
            return MarketEvent(
                timestamp=quote.timestamp,
                symbol=self.symbol,
                price=quote.price,
                volume=quote.volume,
                bid=quote.bid,
                ask=quote.ask,
            )
        except Exception as e:
            logger.error("Failed to fetch fresh tick: %s", e)
            return None

    async def process_ai_intent(self, intent: IntentToTrade) -> dict:
        """Process an AI trading decision using the Block-and-Skip flow.

        1. AI decision arrives (1-2 minutes have passed).
        2. Fetch fresh market data (skip stale ticks).
        3. Re-evaluate all increments with fresh data.
        4. Execute via the ExecutionManager.

        Returns the same result dict as ``process_tick``.
        """
        logger.info(
            "AI intent received: %s %s (conf=%.2f, age=%.1fs)",
            intent.signal.value, intent.symbol,
            intent.confidence, intent.context_age_seconds,
        )

        # Step 1: Fetch absolute latest data
        fresh_tick = await self.fetch_fresh_tick()
        if fresh_tick is None:
            return {"action": "HOLD", "reason": "Failed to fetch fresh data"}

        # Step 2: Update indicators with fresh tick
        snapshot = self.indicators.update(fresh_tick) # type: ignore
        ind_values = {
            "rsi": snapshot.rsi,
            "macd_hist": snapshot.macd_hist,
            "macd_line": snapshot.macd_line,
            "macd_signal": snapshot.macd_signal,
            "ema_9": snapshot.ema_9,
            "ema_21": snapshot.ema_21,
            "ema_55": snapshot.ema_55,
            "sma_20": snapshot.sma_20,
            "sma_50": snapshot.sma_50,
            "atr": snapshot.atr,
            "obv": snapshot.obv,
            "vwap": snapshot.vwap,
            "close": fresh_tick.close,
        }

        # Step 3: Re-run all increments with fresh data
        signal = await self._generate_signal(ind_values, fresh_tick)
        atr = ind_values["atr"] or fresh_tick.close * 0.01

        # Step 4: Validate AI intent still aligns with fresh signals
        if _sig_val(signal.signal) == "HOLD":
            logger.info(
                "AI wanted %s but fresh signals say HOLD — skipping.",
                _sig_val(intent.signal),
            )
            return {"action": "HOLD", "reason": "Fresh data contradicts AI intent"}

        # Step 5: Confirm and execute
        confirmation = self.confirmation.check(
            signal=signal,
            risk_allowed=self.risk.is_trading_allowed(),
            current_position_count=1 if self._in_position else 0,
        )

        result: dict = {"action": "HOLD", "tick": fresh_tick.close, "signal": signal}

        if confirmation.approved and not self._in_position:
            await self._open_position(fresh_tick, signal, atr)
            result["action"] = "ENTRY"
            self.stats.trades_executed += 1
        else:
            self.stats.trades_rejected += 1

        self.stats.trades_attempted += 1
        self._needs_fresh_data = True  # Flag: next loop must fetch fresh data
        return result

    def summary(self) -> str:
        return (
            f"=== Trading Loop Summary ===\n"
            f"Ticks:     {self.stats.ticks_processed}\n"
            f"Signals:   {self.stats.signals_generated}\n"
            f"Attempted: {self.stats.trades_attempted}\n"
            f"Executed:  {self.stats.trades_executed}\n"
            f"Rejected:  {self.stats.trades_rejected}\n"
            f"Stops Hit: {self.stats.stops_hit}\n"
            f"Total P&L: ${self.stats.total_pnl:,.2f}\n"
            f"Daily P&L: ${self.risk.daily_pnl:,.2f}\n"
            f"--- Phase 6 Execution Metrics ---\n"
            f"Avg Latency:  {self.stats.avg_execution_latency_us:,.0f} µs\n"
            f"Avg Slippage: {self.stats.avg_slippage_bps:.1f} bps\n"
            f"MARKET:       {self.stats.market_orders}\n"
            f"LIMIT:        {self.stats.limit_orders}\n"
            f"TWAP:         {self.stats.twap_orders}\n"
            f"VWAP:         {self.stats.vwap_orders}"
        )
