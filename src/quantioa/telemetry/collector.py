"""Trajectory Collector for Quantioa Multi-Agent AI Swarm Engine.

Gathers prompts, Gemini 3.5 Flash Lite CoT deliberations, market snapshots,
sliding tick windows, and ex-post forward outcomes into a structured dataset.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from quantioa.telemetry.schema import (
    ExPostFinancialOutcomes,
    LLMInteraction,
    MarketSnapshot,
    MultiAgentDeliberation,
    QuantioaTrajectoryRecord,
    TradeExecution,
)

logger = logging.getLogger("quantioa.telemetry")


class TrajectoryCollector:
    """Manages real-time capture and ex-post outcome enrichment for backtests."""

    def __init__(
        self,
        scenario_name: str = "default_scenario",
        symbol: str = "BTC/USDT",
        initial_capital: float = 100_000.0,
        candle_window_size: int = 20,
    ) -> None:
        self.scenario_name = scenario_name
        self.symbol = symbol
        self.initial_capital = initial_capital
        self.candle_window_size = candle_window_size
        self.session_id = f"{scenario_name}_{int(time.time())}_{uuid.uuid4().hex[:6]}"

        # Sliding windows of preceding candles per symbol:
        #   symbol -> deque[{timestamp, open, high, low, close, volume}, ...]
        self._candle_buffers: Dict[str, deque] = {}

        # All recorded trajectories for this session: trajectory_id -> QuantioaTrajectoryRecord
        self._records: Dict[str, QuantioaTrajectoryRecord] = {}

        # Trade ID to trajectory ID mapping for ex-post settlement: trade_id -> trajectory_id
        self._trade_to_trajectory: Dict[str, str] = {}

        # Active trajectories awaiting forward horizon returns (t_1m, t_3m, t_5m, t_15m, t_1h)
        # trajectory_id -> {"signal_price": float, "signal_timestamp": float, "side": str}
        self._pending_horizons: Dict[str, Dict[str, Any]] = {}

        # Latest trajectory recorded
        self._last_trajectory_id: Optional[str] = None

    def _buffer_for(self, symbol: Optional[str]) -> deque:
        key = symbol or self.symbol or "__default__"
        buf = self._candle_buffers.get(key)
        if buf is None:
            buf = deque(maxlen=self.candle_window_size)
            self._candle_buffers[key] = buf
        return buf

    def add_candle(self, candle: Dict[str, Any], symbol: Optional[str] = None) -> None:
        """Add a candle to the symbol's sliding historical window."""
        buf = self._buffer_for(symbol)
        if buf and buf[-1].get("timestamp") == candle.get("timestamp"):
            buf[-1] = candle
            return
        buf.append(candle)

    def get_recent_candles(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        """Return the sliding window of recent candles for a symbol.

        Falls back to this collector's primary symbol, then to the single / most
        recently updated buffer when no symbol is given (back-compat).
        """
        if symbol is None:
            if self.symbol in self._candle_buffers:
                return list(self._candle_buffers[self.symbol])
            if len(self._candle_buffers) == 1:
                return list(next(iter(self._candle_buffers.values())))
            best: Optional[deque] = None
            for buf in self._candle_buffers.values():
                if buf and (best is None or buf[-1].get("timestamp", 0) >= best[-1].get("timestamp", 0)):
                    best = buf
            return list(best) if best else []
        return list(self._candle_buffers.get(symbol, ()))

    def register(self, record: QuantioaTrajectoryRecord) -> None:
        """Register an externally-built trajectory so it becomes outcome-scoreable.

        Used by the live paper-trading path (which builds its own records with live
        microstructure): adds the record, marks it as the latest trajectory for fill
        linkage, and starts forward-horizon / MFE-MAE tracking via on_tick().
        """
        self._records[record.trajectory_id] = record
        self._last_trajectory_id = record.trajectory_id
        side = "SHORT" if record.multi_agent_deliberation.final_pm_decision in ("SELL", "SHORT") else "LONG"
        self._pending_horizons[record.trajectory_id] = {
            "signal_price": float(record.market_snapshot.current_price or 0.0),
            "signal_timestamp": record.timestamp_ns / 1_000_000_000,
            "side": side,
        }

    def on_tick(self, event: Any, current_timestamp: float) -> None:
        """Tick-by-tick update for forward return horizons and MFE/MAE excursions."""
        current_price = getattr(event, "close", getattr(event, "price", 0.0))
        if current_price <= 0:
            return
        event_symbol = getattr(event, "symbol", None)

        # 1. Update sliding candle window if tick has OHLCV
        candle_repr = {
            "timestamp": getattr(event, "timestamp", current_timestamp),
            "open": getattr(event, "open", current_price),
            "high": getattr(event, "high", current_price),
            "low": getattr(event, "low", current_price),
            "close": current_price,
            "volume": getattr(event, "volume", 0.0),
        }
        self.add_candle(candle_repr, symbol=event_symbol)

        # 2. Update forward returns and excursions for all pending trajectories.
        #    CRITICAL: only score a trajectory against ticks of ITS OWN symbol —
        #    cross-symbol contamination produces nonsense returns.
        resolved_horizons = []
        for traj_id, info in self._pending_horizons.items():
            record = self._records.get(traj_id)
            if not record:
                continue
            if event_symbol is not None and record.symbol != event_symbol:
                continue

            sig_price = info["signal_price"]
            sig_time = info["signal_timestamp"]
            side = info.get("side", "LONG")
            elapsed = current_timestamp - sig_time

            # Update Max Favorable Excursion (MFE) & Max Adverse Excursion (MAE)
            if side == "SHORT":
                excursion_pct = ((sig_price - current_price) / sig_price) * 100.0
            else:
                excursion_pct = ((current_price - sig_price) / sig_price) * 100.0

            if excursion_pct > record.ex_post_outcomes.max_favorable_excursion_pct:
                record.ex_post_outcomes.max_favorable_excursion_pct = round(excursion_pct, 4)
            if excursion_pct < record.ex_post_outcomes.max_adverse_excursion_pct:
                record.ex_post_outcomes.max_adverse_excursion_pct = round(excursion_pct, 4)

            # Check forward horizons (in seconds)
            fwd = record.ex_post_outcomes.forward_returns
            if fwd["t_1m_pct"] is None and elapsed >= 60:
                fwd["t_1m_pct"] = round(excursion_pct, 4)
            if fwd["t_3m_pct"] is None and elapsed >= 180:
                fwd["t_3m_pct"] = round(excursion_pct, 4)
            if fwd["t_5m_pct"] is None and elapsed >= 300:
                fwd["t_5m_pct"] = round(excursion_pct, 4)
            if fwd["t_15m_pct"] is None and elapsed >= 900:
                fwd["t_15m_pct"] = round(excursion_pct, 4)
            if fwd["t_1h_pct"] is None and elapsed >= 3600:
                fwd["t_1h_pct"] = round(excursion_pct, 4)
                resolved_horizons.append(traj_id)

        # Clean up fully resolved trajectories from horizon tracker
        for traj_id in resolved_horizons:
            self._pending_horizons.pop(traj_id, None)

    def capture_deliberation(
        self,
        current_price: float,
        current_timestamp: float,
        indicators: Dict[str, Any],
        macro_sentiment: Dict[str, Any],
        system_prompt: str,
        user_prompt: str,
        raw_response: str,
        extracted_reasoning: str,
        parsed_json: Dict[str, Any],
        latency_ms: int = 0,
        token_metrics: Optional[Dict[str, int]] = None,
        technical_proposed_signal: str = "HOLD",
        technical_confidence: float = 0.0,
        final_pm_decision: str = "HOLD",
        risk_multiplier: float = 2.0,
        vt_obpi_put_delta: float = 1.0,
        qdt_approved: bool = True,
        qdt_confidence: float = 0.0,
        azte_anomaly: bool = False,
        snn_absorbed: bool = False,
        pm_veto_enacted: bool = False,
        pm_veto_reason: Optional[str] = None,
        model_name: str = "gemini/gemini-3.5-flash-lite",
        route_id: str = "gemini-01-flash-lite",
    ) -> str:
        """Record an LLM deliberation and multi-agent risk gate evaluation."""
        traj_id = str(uuid.uuid4())
        timestamp_ns = int(current_timestamp * 1_000_000_000)
        timestamp_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(current_timestamp))

        market_snapshot = MarketSnapshot(
            current_price=current_price,
            indicators=indicators,
            microstructure={"vpin_toxicity": indicators.get("vpin_toxicity", 0.0)},
            macro_sentiment=macro_sentiment,
            previous_candles_window=self.get_recent_candles(),
        )

        llm_interaction = LLMInteraction(
            agent_role="technical_agent",
            deployed_model=model_name,
            route_id=route_id,
            latency_ms=latency_ms,
            token_metrics=token_metrics or {"prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0},
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            raw_response_text=raw_response,
            extracted_cot_reasoning=extracted_reasoning,
            parsed_json=parsed_json,
        )

        deliberation = MultiAgentDeliberation(
            technical_proposed_signal=technical_proposed_signal,
            technical_confidence=technical_confidence,
            risk_multiplier=risk_multiplier,
            vt_obpi_put_delta=vt_obpi_put_delta,
            qdt_router_approved=qdt_approved,
            qdt_effective_confidence=qdt_confidence,
            azte_anomaly_detected=azte_anomaly,
            snn_scam_wick_absorbed=snn_absorbed,
            final_pm_decision=final_pm_decision,
            pm_veto_enacted=pm_veto_enacted,
            pm_veto_reason=pm_veto_reason,
        )

        initial_status = "VETOED_NO_TRADE" if pm_veto_enacted else ("PENDING" if final_pm_decision in ("BUY", "SELL", "LONG", "SHORT") else "HOLD_NO_TRADE")

        record = QuantioaTrajectoryRecord(
            trajectory_id=traj_id,
            session_id=self.session_id,
            scenario_name=self.scenario_name,
            symbol=self.symbol,
            timestamp_ns=timestamp_ns,
            timestamp_iso=timestamp_iso,
            market_snapshot=market_snapshot,
            llm_interaction=llm_interaction,
            multi_agent_deliberation=deliberation,
            trade_execution=TradeExecution(),
            ex_post_outcomes=ExPostFinancialOutcomes(status=initial_status),
        )

        self._records[traj_id] = record
        self._last_trajectory_id = traj_id

        # Register for forward return monitoring
        self._pending_horizons[traj_id] = {
            "signal_price": current_price,
            "signal_timestamp": current_timestamp,
            "side": "SHORT" if final_pm_decision in ("SELL", "SHORT") else "LONG",
        }

        return traj_id

    def record_order_execution(
        self,
        trade_id: str,
        side: str,
        entry_price: float,
        position_size_usd: float,
        quantity: float,
        kelly_fraction: float = 0.25,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
        trajectory_id: Optional[str] = None,
    ) -> None:
        """Link trade order execution with the corresponding AI deliberation trajectory."""
        target_traj_id = trajectory_id or self._last_trajectory_id
        if not target_traj_id or target_traj_id not in self._records:
            return

        record = self._records[target_traj_id]
        record.trade_execution = TradeExecution(
            trade_id=trade_id,
            order_placed=True,
            entry_price=entry_price,
            position_size_usd=position_size_usd,
            quantity=quantity,
            side=side,
            kelly_fraction_used=kelly_fraction,
            initial_stop_loss=stop_loss,
            initial_take_profit=take_profit,
        )
        record.ex_post_outcomes.status = "OPEN"
        self._trade_to_trajectory[trade_id] = target_traj_id

        # Update horizon signal price to slipped entry price
        if target_traj_id in self._pending_horizons:
            self._pending_horizons[target_traj_id]["signal_price"] = entry_price
            self._pending_horizons[target_traj_id]["side"] = side

    def settle_trade(
        self,
        trade_id: str,
        exit_price: float,
        pnl_usd: float,
        pnl_pct: float,
        exit_reason: str,
        exit_time: float,
        symbol: Optional[str] = None,
    ) -> None:
        """Reconcile trade completion, recording exact realized P&L and financial status."""
        traj_id = self._trade_to_trajectory.get(trade_id)
        if not traj_id or traj_id not in self._records:
            # Fallback: search backwards for the latest open executed trade
            # (optionally restricted to one symbol so multi-symbol live books settle correctly).
            for tid, rec in reversed(list(self._records.items())):
                if symbol is not None and rec.symbol != symbol:
                    continue
                if rec.trade_execution.order_placed and rec.ex_post_outcomes.status == "OPEN":
                    traj_id = tid
                    self._trade_to_trajectory[trade_id] = tid
                    break
        if not traj_id or traj_id not in self._records:
            return

        record = self._records[traj_id]
        outcomes = record.ex_post_outcomes
        outcomes.realized_pnl_usd = round(pnl_usd, 2)
        outcomes.realized_pnl_pct = round(pnl_pct, 4)
        outcomes.exit_reason = exit_reason
        outcomes.final_exit_price = exit_price
        outcomes.status = "WIN" if pnl_usd > 0 else ("LOSS" if pnl_usd < 0 else "SCRATCH")

        if record.timestamp_ns:
            start_sec = record.timestamp_ns / 1_000_000_000
            outcomes.holding_duration_seconds = max(0, int(exit_time - start_sec))

        logger.info(
            "Settled trajectory %s for trade %s | PnL: $%.2f (%+.2f%%) | Status: %s | Exit: %s",
            traj_id[:8], trade_id, pnl_usd, pnl_pct, outcomes.status, exit_reason,
        )

    def finalize_and_save(
        self,
        output_base_dir: str = "datasets",
    ) -> Dict[str, Any]:
        """Commit all trajectories to partitioned Apache Parquet and JSONL."""
        if not self._records:
            logger.info("No trajectories recorded for session %s.", self.session_id)
            return {"total_records": 0, "trades_count": 0, "saved": False}

        scenario_dir = Path(output_base_dir) / self.scenario_name
        scenario_dir.mkdir(parents=True, exist_ok=True)

        # Determine next sequential run number: {scenario}_run_{N}.parquet
        run_regex = re.compile(rf"^{re.escape(self.scenario_name)}_run_(\d+)\.(parquet|jsonl)$")
        existing_runs = set()
        for f in scenario_dir.iterdir():
            if f.is_file():
                match = run_regex.match(f.name)
                if match:
                    existing_runs.add(int(match.group(1)))

        next_run_num = max(existing_runs, default=0) + 1
        parquet_file = scenario_dir / f"{self.scenario_name}_run_{next_run_num}.parquet"
        jsonl_file = scenario_dir / f"{self.scenario_name}_run_{next_run_num}.jsonl"

        # 1. Flatten records for Tabular Parquet
        flat_records = [record.to_flat_dict() for record in self._records.values()]
        df = pd.DataFrame(flat_records)
        df.to_parquet(parquet_file, index=False, engine="pyarrow", compression="zstd")

        # 2. Write full hierarchical JSONL for detailed audit and fine-tuning extraction
        with open(jsonl_file, "w", encoding="utf-8") as f:
            for record in self._records.values():
                f.write(json.dumps(record.model_dump(), default=str) + "\n")

        trades_count = sum(1 for r in self._records.values() if r.trade_execution.order_placed)
        wins_count = sum(1 for r in self._records.values() if r.ex_post_outcomes.status == "WIN")
        losses_count = sum(1 for r in self._records.values() if r.ex_post_outcomes.status == "LOSS")
        total_pnl = sum(r.ex_post_outcomes.realized_pnl_usd or 0.0 for r in self._records.values())

        summary = {
            "session_id": self.session_id,
            "scenario": self.scenario_name,
            "run_number": next_run_num,
            "total_records": len(self._records),
            "trades_count": trades_count,
            "wins": wins_count,
            "losses": losses_count,
            "total_pnl_usd": round(total_pnl, 2),
            "parquet_path": str(parquet_file),
            "jsonl_path": str(jsonl_file),
            "saved": True,
        }

        logger.info(
            "💾 Committed %d trajectory records (%d executed trades) to %s",
            len(self._records), trades_count, parquet_file,
        )
        return summary
