"""
Tests for Phase 8: Worker Agent parsing, PM evaluation, and orchestrator wiring.
All LLM calls are mocked — these tests verify the structural correctness of the
swarm pipeline without making any real API calls.
"""

import asyncio
import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from quantioa.engine.worker_agent import (
    _build_user_prompt,
    _hold_proposal,
    _parse_response,
    execute_deep_dive,
)
from quantioa.models.types import DeepDiveTask, TradeProposal


# ── Worker: JSON parsing ─────────────────────────────────────────────────────


class TestWorkerParsing:
    def test_valid_buy_json(self):
        raw = json.dumps({
            "action": "LONG",
            "confidence": 0.85,
            "entry_price": 2850.0,
            "stop_loss": 2800.0,
            "take_profit": 2950.0,
            "reasoning": "RSI oversold bounce",
        })
        p = _parse_response(raw, "RELIANCE", 0)
        assert p.action == "LONG"
        assert p.confidence == 0.85
        assert p.entry_price == 2850.0
        assert p.stop_loss == 2800.0
        assert p.take_profit == 2950.0
        assert p.symbol == "RELIANCE"

    def test_valid_sell_json(self):
        raw = json.dumps({
            "action": "SHORT",
            "confidence": 0.72,
            "entry_price": 1500.0,
            "stop_loss": 1530.0,
            "take_profit": 1420.0,
            "reasoning": "Bearish MACD cross",
        })
        p = _parse_response(raw, "TCS", 1)
        assert p.action == "SHORT"
        assert p.worker_id == 1

    def test_hold_json(self):
        raw = json.dumps({"action": "HOLD", "confidence": 0.0,
                          "entry_price": 0, "stop_loss": 0, "take_profit": 0,
                          "reasoning": "No signal"})
        p = _parse_response(raw, "INFY", 2)
        assert p.action == "HOLD"
        assert p.confidence == 0.0

    def test_markdown_fenced_json(self):
        raw = "```json\n" + json.dumps({
            "action": "LONG", "confidence": 0.65,
            "entry_price": 100.0, "stop_loss": 95.0, "take_profit": 115.0,
            "reasoning": "Test",
        }) + "\n```"
        p = _parse_response(raw, "X", 0)
        assert p.action == "LONG"

    def test_garbage_input_returns_hold(self):
        p = _parse_response("this is not json at all", "X", 0)
        assert p.action == "HOLD"
        assert p.confidence == 0.0

    def test_partial_json_with_preamble(self):
        raw = 'Here is my analysis:\n{"action": "LONG", "confidence": 0.7, "entry_price": 100.0, "stop_loss": 95.0, "take_profit": 110.0, "reasoning": "ok"}'
        p = _parse_response(raw, "Y", 0)
        assert p.action == "LONG"

    def test_invalid_action_defaults_to_hold(self):
        raw = json.dumps({"action": "BUY", "confidence": 0.5,
                          "entry_price": 100, "stop_loss": 95, "take_profit": 110,
                          "reasoning": "bad action"})
        p = _parse_response(raw, "Z", 0)
        assert p.action == "HOLD"

    def test_zero_prices_demoted_to_hold(self):
        raw = json.dumps({"action": "LONG", "confidence": 0.8,
                          "entry_price": 0, "stop_loss": 0, "take_profit": 0,
                          "reasoning": "missing prices"})
        p = _parse_response(raw, "A", 0)
        assert p.action == "HOLD"

    def test_confidence_clamped(self):
        raw = json.dumps({"action": "LONG", "confidence": 5.0,
                          "entry_price": 100, "stop_loss": 95, "take_profit": 110,
                          "reasoning": "over-confident"})
        p = _parse_response(raw, "B", 0)
        assert p.confidence == 1.0

    def test_negative_confidence_clamped(self):
        raw = json.dumps({"action": "LONG", "confidence": -0.5,
                          "entry_price": 100, "stop_loss": 95, "take_profit": 110,
                          "reasoning": "negative"})
        p = _parse_response(raw, "C", 0)
        assert p.confidence == 0.0

    def test_reasoning_truncated(self):
        raw = json.dumps({"action": "HOLD", "confidence": 0.0,
                          "entry_price": 0, "stop_loss": 0, "take_profit": 0,
                          "reasoning": "A" * 1000})
        p = _parse_response(raw, "D", 0)
        assert len(p.reasoning) <= 500


class TestHoldProposal:
    def test_hold_proposal_factory(self):
        p = _hold_proposal("TEST", 3)
        assert p.action == "HOLD"
        assert p.symbol == "TEST"
        assert p.worker_id == 3
        assert p.confidence == 0.0


# ── Worker: context prompt construction ──────────────────────────────────────


class TestPromptConstruction:
    def test_prompt_contains_symbol(self):
        task = DeepDiveTask(symbol="RELIANCE", source="heartbeat", priority=1)
        prompt = _build_user_prompt(
            symbol="RELIANCE", task=task, tick_candles=[],
            memory_text="none", sentiment_text="none", briefing_text="none",
        )
        assert "RELIANCE" in prompt

    def test_prompt_contains_trigger_source(self):
        task = DeepDiveTask(symbol="TCS", source="anomaly", priority=0)
        prompt = _build_user_prompt(
            symbol="TCS", task=task, tick_candles=[],
            memory_text="", sentiment_text="", briefing_text="",
        )
        assert "anomaly" in prompt
        assert "URGENT" in prompt

    def test_prompt_includes_indicator_data(self):
        candles = [
            {"timestamp": time.time(), "close": 100.0, "rsi": 45.0,
             "macd_hist": 0.1, "atr": 2.0, "ofi": 0.5, "vwap": 100.5},
        ]
        task = DeepDiveTask(symbol="X", source="heartbeat", priority=1)
        prompt = _build_user_prompt(
            symbol="X", task=task, tick_candles=candles,
            memory_text="prior trades", sentiment_text="bullish",
            briefing_text="macro up",
        )
        assert "45.0" in prompt  # RSI
        assert "prior trades" in prompt
        assert "bullish" in prompt
        assert "macro up" in prompt


# ── Worker: execute_deep_dive mock integration ────────────────────────────────


class TestExecuteDeepDive:
    @pytest.mark.asyncio
    async def test_returns_proposal_or_none(self):
        task = DeepDiveTask(symbol="RELIANCE", source="heartbeat", priority=1)

        mock_redis = AsyncMock()
        mock_redis.zrangebyscore = AsyncMock(return_value=[])
        mock_redis.get = AsyncMock(return_value=None)

        mock_memory = MagicMock()
        mock_memory.retrieve_symbol_history = AsyncMock(return_value=[])
        mock_memory.format_for_prompt = MagicMock(return_value="none")

        buy_response = json.dumps({
            "action": "LONG", "confidence": 0.8,
            "entry_price": 2850.0, "stop_loss": 2800.0, "take_profit": 2950.0,
            "reasoning": "Mock test",
        })

        with patch(
            "quantioa.engine.worker_agent.swarm_inference",
            new_callable=AsyncMock,
            return_value={"content": buy_response, "usage": {}},
        ):
            result = await execute_deep_dive(
                task=task, worker_id=0,
                redis_client=mock_redis, memory=mock_memory, user_id="test",
            )

        assert isinstance(result, TradeProposal)
        assert result.action == "LONG"
        assert result.symbol == "RELIANCE"

    @pytest.mark.asyncio
    async def test_returns_none_on_hold(self):
        task = DeepDiveTask(symbol="TCS", source="heartbeat", priority=1)

        mock_redis = AsyncMock()
        mock_redis.zrangebyscore = AsyncMock(return_value=[])
        mock_redis.get = AsyncMock(return_value=None)

        mock_memory = MagicMock()
        mock_memory.retrieve_symbol_history = AsyncMock(return_value=[])
        mock_memory.format_for_prompt = MagicMock(return_value="none")

        hold_response = json.dumps({
            "action": "HOLD", "confidence": 0.0,
            "entry_price": 0, "stop_loss": 0, "take_profit": 0,
            "reasoning": "No signal",
        })

        with patch(
            "quantioa.engine.worker_agent.swarm_inference",
            new_callable=AsyncMock,
            return_value={"content": hold_response, "usage": {}},
        ):
            result = await execute_deep_dive(
                task=task, worker_id=1,
                redis_client=mock_redis, memory=mock_memory, user_id="test",
            )

        assert result is None  # HOLD proposals return None

    @pytest.mark.asyncio
    async def test_handles_inference_failure_gracefully(self):
        task = DeepDiveTask(symbol="X", source="anomaly", priority=0)

        mock_redis = AsyncMock()
        mock_redis.zrangebyscore = AsyncMock(return_value=[])
        mock_redis.get = AsyncMock(return_value=None)

        mock_memory = MagicMock()
        mock_memory.retrieve_symbol_history = AsyncMock(return_value=[])
        mock_memory.format_for_prompt = MagicMock(return_value="none")

        with patch(
            "quantioa.engine.worker_agent.swarm_inference",
            new_callable=AsyncMock,
            side_effect=RuntimeError("API down"),
        ):
            result = await execute_deep_dive(
                task=task, worker_id=0,
                redis_client=mock_redis, memory=mock_memory, user_id="test",
            )

        assert result is None  # Graceful failure


# ── PM Evaluation (mocked LLM) ───────────────────────────────────────────────


class TestPMEvaluation:
    @pytest.mark.asyncio
    async def test_approve_flow(self):
        from quantioa.portfolio.manager import PortfolioManager

        pm = PortfolioManager()
        proposal = TradeProposal(
            symbol="TCS", action="BUY", confidence=0.85,
            entry_price=3500.0, stop_loss=3400.0, take_profit=3700.0,
            reasoning="Strong setup", worker_id=0,
        )
        portfolio_state = {
            "total_equity": 500_000,
            "available_margin": 300_000,
            "margin_pct": 60.0,
            "open_positions_count": 2,
            "sector_exposure_text": "- IT: 10.0%",
            "symbol_trades_today": 0,
        }

        with patch(
            "quantioa.llm.client.swarm_inference",
            new_callable=AsyncMock,
            return_value={"content": json.dumps(
                {"decision": "APPROVE", "reason": "R/R is 2.0, within limits"}
            ), "usage": {}},
        ):
            result = await pm.evaluate_proposal(proposal, portfolio_state)

        assert result["approved"] is True
        assert "R/R" in result["reason"]

    @pytest.mark.asyncio
    async def test_deny_flow(self):
        from quantioa.portfolio.manager import PortfolioManager

        pm = PortfolioManager()
        proposal = TradeProposal(
            symbol="HDFC", action="BUY", confidence=0.5,
            entry_price=1500.0, stop_loss=1480.0, take_profit=1520.0,
            reasoning="Weak signal", worker_id=1,
        )
        portfolio_state = {
            "total_equity": 100_000,
            "available_margin": 10_000,
            "margin_pct": 10.0,
            "open_positions_count": 6,
            "sector_exposure_text": "- Finance: 40.0%",
            "symbol_trades_today": 3,
        }

        with patch(
            "quantioa.llm.client.swarm_inference",
            new_callable=AsyncMock,
            return_value={"content": json.dumps(
                {"decision": "DENY", "reason": "Max positions reached, low margin"}
            ), "usage": {}},
        ):
            result = await pm.evaluate_proposal(proposal, portfolio_state)

        assert result["approved"] is False

    @pytest.mark.asyncio
    async def test_llm_failure_defaults_to_deny(self):
        from quantioa.portfolio.manager import PortfolioManager

        pm = PortfolioManager()
        proposal = TradeProposal(
            symbol="INFY", action="BUY", confidence=0.9,
            entry_price=1800.0, stop_loss=1750.0, take_profit=1900.0,
            reasoning="Strong", worker_id=0,
        )

        with patch(
            "quantioa.llm.client.swarm_inference",
            new_callable=AsyncMock,
            side_effect=RuntimeError("timeout"),
        ):
            result = await pm.evaluate_proposal(proposal, {"total_equity": 100_000})

        assert result["approved"] is False  # Safe default


class TestPortfolioState:
    def test_get_portfolio_state_builds_dict(self):
        from quantioa.portfolio.manager import PortfolioManager

        positions = [
            {"symbol": "RELIANCE", "value": 50_000},
            {"symbol": "TCS", "value": 30_000},
        ]

        class MockUniverse:
            def get_sector(self, sym):
                return "Energy" if sym == "RELIANCE" else "IT"

        state = PortfolioManager.get_portfolio_state(
            broker_positions=positions,
            total_equity=200_000,
            universe=MockUniverse(),
        )

        assert state["total_equity"] == 200_000
        assert state["available_margin"] == 120_000
        assert state["margin_pct"] == pytest.approx(60.0)
        assert state["open_positions_count"] == 2
        assert "Energy" in state["sector_exposure_text"]
        assert "IT" in state["sector_exposure_text"]

    def test_empty_portfolio(self):
        from quantioa.portfolio.manager import PortfolioManager

        state = PortfolioManager.get_portfolio_state(
            broker_positions=[],
            total_equity=100_000,
            universe=MagicMock(),
        )
        assert state["open_positions_count"] == 0
        assert state["margin_pct"] == pytest.approx(100.0)
