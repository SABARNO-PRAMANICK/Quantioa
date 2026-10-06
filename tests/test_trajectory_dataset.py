"""Unit and Integration Tests for Trajectory Dataset Collection & Telemetry.

Validates sliding tick windows, prompt/decision captures, forward return horizons,
MFE/MAE excursions, trade settlement reconciliation, and Parquet/JSONL serialization.
"""

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

import pandas as pd
import pytest

from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.engine.event_types import MarketEvent
from quantioa.engine.trading_loop import TradingLoop
from quantioa.telemetry.collector import TrajectoryCollector
from quantioa.telemetry.schema import (
    ExPostFinancialOutcomes,
    LLMInteraction,
    MarketSnapshot,
    MultiAgentDeliberation,
    QuantioaTrajectoryRecord,
    TradeExecution,
)


class TestTelemetrySchema:
    def test_schema_instantiation_and_flat_dict(self):
        record = QuantioaTrajectoryRecord(
            scenario_name="ftx_collapse",
            symbol="BTC/USDT",
            market_snapshot=MarketSnapshot(
                current_price=20000.0,
                indicators={"rsi": 32.5, "atr": 150.0, "natr": 0.75, "macd_hist": -25.0},
                macro_sentiment={"score": -0.85, "summary": "Systemic contagion"},
                previous_candles_window=[
                    {"timestamp": 1600000000, "open": 20100, "high": 20150, "low": 20050, "close": 20080, "volume": 12.5}
                ],
            ),
            llm_interaction=LLMInteraction(
                agent_role="technical_agent",
                deployed_model="gemini/gemini-3.5-flash-lite",
                route_id="gemini-01-flash-lite",
                latency_ms=450,
                token_metrics={"prompt_tokens": 1200, "completion_tokens": 150, "reasoning_tokens": 80},
                system_prompt="You are a quantitative risk engine.",
                user_prompt="Evaluate BTC/USDT market data.",
                raw_response_text='{"signal": "SHORT", "confidence": 0.88}',
                extracted_cot_reasoning="Severe breakdown below support with negative momentum.",
                parsed_json={"signal": "SHORT", "confidence": 0.88},
            ),
            multi_agent_deliberation=MultiAgentDeliberation(
                technical_proposed_signal="SHORT",
                technical_confidence=0.88,
                risk_multiplier=1.8,
                vt_obpi_put_delta=0.85,
                qdt_router_approved=True,
                qdt_effective_confidence=0.88,
                azte_anomaly_detected=False,
                snn_scam_wick_absorbed=False,
                final_pm_decision="SHORT",
                pm_veto_enacted=False,
            ),
        )

        flat = record.to_flat_dict()
        assert flat["scenario_name"] == "ftx_collapse"
        assert flat["symbol"] == "BTC/USDT"
        assert flat["current_price"] == 20000.0
        assert flat["rsi"] == 32.5
        assert flat["sentiment_score"] == -0.85
        assert flat["sentiment_summary"] == "Systemic contagion"
        assert flat["technical_proposed_signal"] == "SHORT"
        assert flat["deployed_model"] == "gemini/gemini-3.5-flash-lite"
        
        # Verify JSON serialization in flat dict
        candles = json.loads(flat["recent_candles_json"])
        assert len(candles) == 1
        assert candles[0]["close"] == 20080

        parsed = json.loads(flat["parsed_json"])
        assert parsed["signal"] == "SHORT"


class TestTrajectoryCollector:
    def setup_method(self):
        self.temp_dir = tempfile.mkdtemp()
        self.collector = TrajectoryCollector(
            scenario_name="ftx_collapse_test",
            symbol="BTC/USDT",
            initial_capital=100_000.0,
            candle_window_size=20,
        )

    def teardown_method(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_sliding_candle_window(self):
        # Push 25 candles; maxlen=20 should keep only the latest 20
        base_time = 1700000000.0
        for i in range(25):
            candle = {
                "timestamp": base_time + (i * 60),
                "open": 30000.0 + i,
                "high": 30010.0 + i,
                "low": 29990.0 + i,
                "close": 30005.0 + i,
                "volume": 10.0,
            }
            self.collector.add_candle(candle)

        recent = self.collector.get_recent_candles()
        assert len(recent) == 20
        assert recent[0]["timestamp"] == base_time + (5 * 60)
        assert recent[-1]["timestamp"] == base_time + (24 * 60)

    def test_candle_deduplication(self):
        # Adding same timestamp twice should update in place
        c1 = {"timestamp": 1700000000.0, "open": 100, "high": 105, "low": 95, "close": 100, "volume": 1}
        c2 = {"timestamp": 1700000000.0, "open": 100, "high": 110, "low": 95, "close": 108, "volume": 2}
        self.collector.add_candle(c1)
        self.collector.add_candle(c2)
        recent = self.collector.get_recent_candles()
        assert len(recent) == 1
        assert recent[0]["close"] == 108
        assert recent[0]["volume"] == 2

    def test_deliberation_and_order_execution_flow(self):
        timestamp = 1700000000.0
        price = 30000.0

        traj_id = self.collector.capture_deliberation(
            current_price=price,
            current_timestamp=timestamp,
            indicators={"rsi": 65.0, "atr": 200.0, "macd_hist": 15.0},
            macro_sentiment={"score": 0.60, "summary": "Bullish expansion"},
            system_prompt="System Prompt",
            user_prompt="User Prompt with indicators",
            raw_response='{"signal": "BUY", "confidence": 0.85}',
            extracted_reasoning="Strong momentum breakout",
            parsed_json={"signal": "BUY", "confidence": 0.85},
            latency_ms=210,
            token_metrics={"prompt_tokens": 850, "completion_tokens": 120, "reasoning_tokens": 50},
            technical_proposed_signal="BUY",
            technical_confidence=0.85,
            final_pm_decision="BUY",
            risk_multiplier=2.0,
        )

        assert traj_id in self.collector._records
        rec = self.collector._records[traj_id]
        assert rec.ex_post_outcomes.status == "PENDING"
        assert rec.multi_agent_deliberation.final_pm_decision == "BUY"

        # Record trade execution
        self.collector.record_order_execution(
            trade_id="T-1",
            side="BUY",
            entry_price=30005.0,
            position_size_usd=5000.0,
            quantity=0.1666,
            kelly_fraction=0.25,
            stop_loss=29600.0,
            take_profit=30800.0,
            trajectory_id=traj_id,
        )

        assert rec.trade_execution.order_placed is True
        assert rec.trade_execution.trade_id == "T-1"
        assert rec.trade_execution.entry_price == 30005.0
        assert rec.ex_post_outcomes.status == "OPEN"

        # Simulate subsequent ticks to test forward returns and MFE/MAE
        # 1 min later: price moves up to 30300 (+0.98%)
        class MockTick:
            def __init__(self, close, t):
                self.close = close
                self.timestamp = t
                self.open = close
                self.high = close
                self.low = close
                self.volume = 1.0

        self.collector.on_tick(MockTick(30300.0, timestamp + 65), current_timestamp=timestamp + 65)
        assert rec.ex_post_outcomes.max_favorable_excursion_pct > 0.9
        assert rec.ex_post_outcomes.forward_returns["t_1m_pct"] is not None

        # Settle the trade (Take Profit hit)
        self.collector.settle_trade(
            trade_id="T-1",
            exit_price=30800.0,
            pnl_usd=132.50,
            pnl_pct=2.65,
            exit_reason="TAKE_PROFIT",
            exit_time=timestamp + 300,
        )

        assert rec.ex_post_outcomes.status == "WIN"
        assert rec.ex_post_outcomes.realized_pnl_usd == 132.50
        assert rec.ex_post_outcomes.realized_pnl_pct == 2.65
        assert rec.ex_post_outcomes.exit_reason == "TAKE_PROFIT"
        assert rec.ex_post_outcomes.holding_duration_seconds == 300

    def test_parquet_and_jsonl_export(self):
        # Capture two records: one winning trade and one hold
        t0 = 1700000000.0
        
        # 1. HOLD record
        self.collector.capture_deliberation(
            current_price=25000.0,
            current_timestamp=t0,
            indicators={"rsi": 50.0},
            macro_sentiment={"score": 0.0, "summary": "Chop"},
            system_prompt="Sys",
            user_prompt="User",
            raw_response='{"signal": "HOLD"}',
            extracted_reasoning="No clear trend",
            parsed_json={"signal": "HOLD"},
            final_pm_decision="HOLD",
        )

        # 2. TRADE record
        tid = self.collector.capture_deliberation(
            current_price=25200.0,
            current_timestamp=t0 + 60,
            indicators={"rsi": 70.0},
            macro_sentiment={"score": 0.7, "summary": "Bullish"},
            system_prompt="Sys",
            user_prompt="User",
            raw_response='{"signal": "BUY"}',
            extracted_reasoning="Breakout",
            parsed_json={"signal": "BUY"},
            final_pm_decision="BUY",
        )
        self.collector.record_order_execution("T-100", "BUY", 25205.0, 5000.0, 0.2, trajectory_id=tid)
        self.collector.settle_trade("T-100", 25500.0, 59.0, 1.17, "SIGNAL_EXIT", t0 + 180)

        # Finalize and export
        summary = self.collector.finalize_and_save(output_base_dir=self.temp_dir)

        assert summary["saved"] is True
        assert summary["total_records"] == 2
        assert summary["trades_count"] == 1
        assert summary["wins"] == 1
        assert summary["total_pnl_usd"] == 59.0
        assert summary["run_number"] == 1

        parquet_path = Path(summary["parquet_path"])
        jsonl_path = Path(summary["jsonl_path"])
        assert parquet_path.exists()
        assert jsonl_path.exists()
        assert parquet_path.name == "ftx_collapse_test_run_1.parquet"
        assert jsonl_path.name == "ftx_collapse_test_run_1.jsonl"

        # Read back Parquet with pandas/pyarrow
        df = pd.read_parquet(parquet_path)
        assert len(df) == 2
        assert "trajectory_id" in df.columns
        assert "user_prompt" in df.columns
        assert "realized_pnl_usd" in df.columns
        assert df["realized_pnl_usd"].iloc[1] == 59.0

        # Read back JSONL
        with open(jsonl_path, "r", encoding="utf-8") as f:
            lines = [json.loads(line) for line in f]
        assert len(lines) == 2
        assert lines[1]["trade_execution"]["trade_id"] == "T-100"

        # Second export to verify sequential incrementing to run 2
        collector2 = TrajectoryCollector(scenario_name="ftx_collapse_test")
        collector2.capture_deliberation(
            current_price=26000.0,
            current_timestamp=t0 + 300,
            indicators={"rsi": 55.0},
            macro_sentiment={"score": 0.2, "summary": "Chop"},
            system_prompt="Sys",
            user_prompt="User",
            raw_response='{"signal": "HOLD"}',
            extracted_reasoning="Consolidation",
            parsed_json={"signal": "HOLD"},
            final_pm_decision="HOLD",
        )
        summary2 = collector2.finalize_and_save(output_base_dir=self.temp_dir)
        assert summary2["run_number"] == 2
        assert Path(summary2["parquet_path"]).name == "ftx_collapse_test_run_2.parquet"
        assert Path(summary2["jsonl_path"]).name == "ftx_collapse_test_run_2.jsonl"


@pytest.mark.asyncio
class TestTradingLoopCollectorIntegration:
    async def test_trading_loop_lifecycle_telemetry(self):
        temp_dir = tempfile.mkdtemp()
        try:
            collector = TrajectoryCollector(
                scenario_name="integration_test",
                symbol="BTC/USDT",
                initial_capital=50_000.0,
            )

            broker = PaperTradingAdapter(initial_capital=50_000.0)
            loop = TradingLoop(
                broker=broker,
                capital=50_000.0,
                symbol="BTC/USDT",
                trade_quantity=1,
                collector=collector,
            )

            # 1. Simulate tick
            event1 = MarketEvent(
                symbol="BTC/USDT",
                timestamp=1700000000.0,
                open=40000.0,
                high=40050.0,
                low=39950.0,
                close=40000.0,
                volume=10.0,
            )

            # Record a deliberation before opening position
            traj_id = collector.capture_deliberation(
                current_price=40000.0,
                current_timestamp=event1.timestamp,
                indicators={"rsi": 60.0, "atr": 200.0},
                macro_sentiment={"score": 0.5, "summary": "Up"},
                system_prompt="Sys",
                user_prompt="User",
                raw_response='{"signal": "BUY"}',
                extracted_reasoning="Upward trend",
                parsed_json={"signal": "BUY"},
                final_pm_decision="BUY",
            )

            from quantioa.engine.signal_generator import SignalOutput
            from quantioa.models.enums import TradeSignal

            sig = SignalOutput(signal=TradeSignal.BUY, strength=0.85, confidence=0.85)

            # 2. Open position via TradingLoop
            await loop._open_position(event1, sig, atr=200.0, custom_qty=1)
            assert loop._in_position is True

            # Verify collector received execution
            rec = collector._records[traj_id]
            assert rec.trade_execution.order_placed is True
            assert rec.trade_execution.quantity == 1

            # 3. Close position via TradingLoop
            event2 = MarketEvent(
                symbol="BTC/USDT",
                timestamp=1700000300.0,
                open=40500.0,
                high=40600.0,
                low=40450.0,
                close=40500.0,
                volume=15.0,
            )
            pnl = await loop._close_position(event2, reason="TAKE_PROFIT")

            # Verify settlement in collector
            assert rec.ex_post_outcomes.status == "WIN"
            assert rec.ex_post_outcomes.exit_reason == "TAKE_PROFIT"
            assert rec.ex_post_outcomes.realized_pnl_usd == pytest.approx(pnl, 0.01)

            # 4. Finalize and save
            summary = collector.finalize_and_save(output_base_dir=temp_dir)
            assert summary["saved"] is True
            assert summary["wins"] == 1
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
