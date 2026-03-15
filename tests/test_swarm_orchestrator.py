"""
Tests for Phase 8: SwarmOrchestrator — the central swarm lifecycle loop.
All external dependencies (Broker, Redis, LLM, Mem0) are mocked.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from quantioa.engine.swarm_orchestrator import SwarmOrchestrator
from quantioa.models.types import DeepDiveTask, TradeProposal


# ── Helpers ──────────────────────────────────────────────────────────────────

@pytest.fixture
def mock_broker():
    """Returns an async mock for the broker executor callable."""
    broker = AsyncMock(return_value=True)
    broker.get_positions = AsyncMock(return_value=[])
    broker.get_equity = AsyncMock(return_value=100_000.0)
    return broker


@pytest.fixture
def orchestrator(mock_broker):
    """Returns an orchestrator with mock configurations."""
    with patch("quantioa.engine.swarm_orchestrator.settings") as mock_settings:
        mock_settings.swarm_heartbeat_interval_seconds = 0.01  # Fast for tests
        mock_settings.swarm_worker_count = 2
        mock_settings.swarm_heartbeat_top_n = 2
        mock_settings.swarm_market_open_time = "09:15"
        mock_settings.swarm_market_close_time = "15:30"
        
        orc = SwarmOrchestrator(
            redis_url="redis://localhost",
            ws_client=MagicMock(),
            user_id="test_user",
            symbols=["RELIANCE", "TCS"],
            broker_executor=mock_broker,
        )
        yield orc


def _set_market_time(mock_datetime, hour: int, minute: int, is_weekday: bool = True):
    """Helper to mock datetime.now() for market hours tests."""
    # Monday is 0, Sunday is 6
    day_offset = 0 if is_weekday else 5  # Saturday
    
    mock_now = datetime(2023, 10, 2 + day_offset, hour, minute, tzinfo=ZoneInfo("Asia/Kolkata"))
    mock_datetime.now.return_value = mock_now


# ── Market Hours Tests ───────────────────────────────────────────────────────


class TestMarketHours:
    @patch("quantioa.engine.swarm_orchestrator.datetime")
    def test_is_market_hours_weekday_during_session(self, mock_dt, orchestrator):
        _set_market_time(mock_dt, 11, 0, is_weekday=True)  # 11:00 AM Mon
        assert orchestrator._is_market_hours() is True

    @patch("quantioa.engine.swarm_orchestrator.datetime")
    def test_is_market_hours_weekend(self, mock_dt, orchestrator):
        _set_market_time(mock_dt, 11, 0, is_weekday=False)  # 11:00 AM Sat
        assert orchestrator._is_market_hours() is False

    @patch("quantioa.engine.swarm_orchestrator.datetime")
    def test_is_market_hours_early_morning(self, mock_dt, orchestrator):
        _set_market_time(mock_dt, 7, 0, is_weekday=True)  # 07:00 AM Mon
        assert orchestrator._is_market_hours() is False

    @patch("quantioa.engine.swarm_orchestrator.datetime")
    def test_is_market_hours_after_close(self, mock_dt, orchestrator):
        _set_market_time(mock_dt, 16, 0, is_weekday=True)  # 04:00 PM Mon
        assert orchestrator._is_market_hours() is False


# ── Heartbeat Loop Tests ────────────────────────────────────────────────────


class TestHeartbeatLoop:
    @pytest.mark.asyncio
    async def test_heartbeat_enqueues_tasks(self, orchestrator):
        orchestrator._running = True
        orchestrator._tick_buffer = MagicMock()
        orchestrator._tick_buffer.get_top_volatile_symbols = AsyncMock(return_value=["TCS"])
        orchestrator._circuit_breaker = MagicMock()
        orchestrator._circuit_breaker.is_call_permitted = AsyncMock(return_value=True)

        with patch.object(orchestrator, "_is_market_hours", return_value=True):
            # Run the loop for a tiny fraction of a second
            task = asyncio.create_task(orchestrator._heartbeat_loop())
            await asyncio.sleep(0.05)
            orchestrator._running = False
            await asyncio.gather(task, return_exceptions=True)

        # Should have enqueued 1 task
        assert orchestrator.task_queue.qsize() > 0
        queued_item = orchestrator.task_queue.get_nowait()
        # PriorityQueue yields (priority, element) tuples if constructed that way manually
        # OR simply the element if it provides __lt__. In our code, looks like it's a tuple.
        if isinstance(queued_item, tuple):
            enqueued_task = queued_item[1]
        else:
            enqueued_task = queued_item
            
        assert isinstance(enqueued_task, DeepDiveTask)
        assert enqueued_task.symbol == "TCS"
        assert enqueued_task.source == "heartbeat"

    @pytest.mark.asyncio
    async def test_heartbeat_skips_when_circuit_breaker_open(self, orchestrator):
        orchestrator._running = True
        orchestrator._circuit_breaker = MagicMock()
        orchestrator._circuit_breaker.is_call_permitted = AsyncMock(return_value=False)

        with patch.object(orchestrator, "_is_market_hours", return_value=True):
            task = asyncio.create_task(orchestrator._heartbeat_loop())
            await asyncio.sleep(0.05)
            orchestrator._running = False
            await asyncio.gather(task, return_exceptions=True)

        # No tasks should be enqueued
        assert orchestrator.task_queue.qsize() == 0

    @pytest.mark.asyncio
    async def test_heartbeat_skips_outside_market_hours(self, orchestrator):
        orchestrator._running = True
        orchestrator._circuit_breaker = MagicMock()
        orchestrator._circuit_breaker.is_call_permitted = AsyncMock(return_value=True)

        with patch.object(orchestrator, "_is_market_hours", return_value=False):
            task = asyncio.create_task(orchestrator._heartbeat_loop())
            await asyncio.sleep(0.05)
            orchestrator._running = False
            await asyncio.gather(task, return_exceptions=True)

        # No tasks should be enqueued
        assert orchestrator.task_queue.qsize() == 0


# ── Worker Pool Tests ───────────────────────────────────────────────────────


class TestWorkerPool:
    @pytest.mark.asyncio
    async def test_worker_discards_hold_proposals(self, orchestrator):
        orchestrator._running = True
        orchestrator._redis = MagicMock()
        orchestrator._memory = MagicMock()

        # Seed a task
        task = DeepDiveTask(symbol="TCS", priority=1, created_at=0.0, source="test")
        await orchestrator.task_queue.put((1, task))

        # Mock worker agent to return HOLD
        hold_proposal = TradeProposal(
            symbol="TCS", action="HOLD", confidence=0.5, entry_price=2500.0,
            stop_loss=0.0, take_profit=0.0, reasoning="...", worker_id=0, created_at=0.0
        )
        with patch("quantioa.engine.swarm_orchestrator.execute_deep_dive", new_callable=AsyncMock) as mock_exec:
            mock_exec.return_value = hold_proposal

            loop_task = asyncio.create_task(orchestrator._worker_loop(0))
            await asyncio.sleep(0.05)
            orchestrator._running = False
            await asyncio.gather(loop_task, return_exceptions=True)

        # Proposal queue should be empty (HOLD discarded)
        assert orchestrator.proposal_queue.qsize() == 0

    @pytest.mark.asyncio
    async def test_worker_forwards_buy_to_pm_queue(self, orchestrator):
        orchestrator._running = True
        orchestrator._redis = MagicMock()
        orchestrator._memory = MagicMock()

        task = DeepDiveTask(symbol="TCS", priority=1, created_at=0.0, source="test")
        await orchestrator.task_queue.put((1, task))

        buy_proposal = TradeProposal(
            symbol="TCS", action="BUY", confidence=0.8, entry_price=2500.0,
            stop_loss=2000.0, take_profit=3000.0, reasoning="...", worker_id=0, created_at=0.0
        )
        with patch("quantioa.engine.swarm_orchestrator.execute_deep_dive", new_callable=AsyncMock) as mock_exec:
            mock_exec.return_value = buy_proposal

            loop_task = asyncio.create_task(orchestrator._worker_loop(0))
            await asyncio.sleep(0.05)
            orchestrator._running = False
            await asyncio.gather(loop_task, return_exceptions=True)

        # Proposal should be forwarded to PM
        assert orchestrator.proposal_queue.qsize() == 1
        queued_proposal = orchestrator.proposal_queue.get_nowait()
        assert queued_proposal.action == "BUY"


# ── PM Gatekeeper Tests ─────────────────────────────────────────────────────


class TestPMGatekeeper:
    @pytest.mark.asyncio
    async def test_pm_gate_denies_over_cap(self, orchestrator, mock_broker):
        orchestrator._running = True
        orchestrator._vol_cap = MagicMock()
        orchestrator._vol_cap.can_trade = MagicMock(return_value=False)  # Vol cap hit!

        orchestrator._pm.evaluate_proposal = AsyncMock()

        proposal = TradeProposal(symbol="TCS", action="BUY", confidence=0.9, entry_price=2500.0, stop_loss=2000.0, take_profit=3000.0, reasoning="...", worker_id=0, created_at=0.0)
        await orchestrator.proposal_queue.put(proposal)

        task = asyncio.create_task(orchestrator._pm_gate_loop())
        await asyncio.sleep(0.05)
        orchestrator._running = False
        await asyncio.gather(task, return_exceptions=True)

        # PM evaluate_proposal should NOT be called
        assert orchestrator._pm.evaluate_proposal.call_count == 0 if hasattr(orchestrator._pm, "evaluate_proposal") else True
        # Broker should NOT be called
        assert mock_broker.call_count == 0

    @pytest.mark.asyncio
    async def test_pm_gate_executes_approved_trade(self, orchestrator, mock_broker):
        orchestrator._running = True
        orchestrator._vol_cap = MagicMock()
        orchestrator._vol_cap.can_trade = MagicMock(return_value=True)
        orchestrator._memory = MagicMock()
        orchestrator._memory.store_trade_memory = AsyncMock()

        # Mock PM to approve
        orchestrator._pm = MagicMock()
        orchestrator._pm.evaluate_proposal = AsyncMock(return_value={"approved": True, "reason": "Approved"})

        with patch.object(orchestrator, "_build_portfolio_state", return_value={}):
            proposal = TradeProposal(symbol="TCS", action="BUY", confidence=0.9, entry_price=2500.0, stop_loss=2000.0, take_profit=3000.0, reasoning="...", worker_id=0, created_at=0.0)
            await orchestrator.proposal_queue.put(proposal)

            task = asyncio.create_task(orchestrator._pm_gate_loop())
            await asyncio.sleep(0.05)
            orchestrator._running = False
            await asyncio.gather(task, return_exceptions=True)

        # Broker should be called
        assert mock_broker.call_count == 1
        # Memory should be written
        assert orchestrator._memory.store_trade_memory.call_count == 1
        call_args = orchestrator._memory.store_trade_memory.call_args[1]
        assert "BUY TCS" in call_args["trade_summary"]
        assert orchestrator._total_approved == 1

    @pytest.mark.asyncio
    async def test_pm_gate_denies_unsafe_trade(self, orchestrator, mock_broker):
        orchestrator._running = True
        orchestrator._vol_cap = MagicMock()
        orchestrator._vol_cap.can_trade = MagicMock(return_value=True)
        orchestrator._memory = MagicMock()
        orchestrator._memory.store_trade_memory = AsyncMock()

        # Mock PM to DENY
        orchestrator._pm = MagicMock()
        orchestrator._pm.evaluate_proposal = AsyncMock(return_value={"approved": False, "reason": "Too risky"})

        with patch.object(orchestrator, "_build_portfolio_state", return_value={}):
            proposal = TradeProposal(symbol="TCS", action="BUY", confidence=0.9, entry_price=2500.0, stop_loss=2000.0, take_profit=3000.0, reasoning="...", worker_id=0, created_at=0.0)
            await orchestrator.proposal_queue.put(proposal)

            task = asyncio.create_task(orchestrator._pm_gate_loop())
            await asyncio.sleep(0.05)
            orchestrator._running = False
            await asyncio.gather(task, return_exceptions=True)

        # Broker should NOT be called
        assert mock_broker.call_count == 0
        # Memory is NOT written for PM denials currently
        assert orchestrator._memory.store_trade_memory.call_count == 0
        assert orchestrator._total_approved == 0


# ── Portfolio Builder Tests ─────────────────────────────────────────────────


class TestBuildPortfolioState:
    @pytest.mark.asyncio
    async def test_build_portfolio_state_with_broker(self, orchestrator):
        orchestrator._broker_executor.get_equity = AsyncMock(return_value=100000.0)
        orchestrator._broker_executor.get_positions = AsyncMock(return_value=[{"symbol": "RELIANCE", "qty": 100, "value": 250000.0}])
        
        state = await orchestrator._build_portfolio_state(
            TradeProposal(symbol="RELIANCE", action="BUY", confidence=0.9, entry_price=2500.0, stop_loss=2000.0, take_profit=3000.0, reasoning="...", worker_id=0, created_at=0.0)
        )
        
        assert state["total_equity"] == 100000.0
        assert state["open_positions_count"] == 1
        assert "250.0%" in state["sector_exposure_text"]

    @pytest.mark.asyncio
    async def test_build_portfolio_state_empty(self, orchestrator):
        # Default mock_broker has empty positions
        state = await orchestrator._build_portfolio_state(
            TradeProposal(symbol="TCS", action="BUY", confidence=0.9, entry_price=2500.0, stop_loss=2000.0, take_profit=3000.0, reasoning="...", worker_id=0, created_at=0.0)
        )
        
        assert state["open_positions_count"] == 0
        assert state["sector_exposure_text"] == "_No positions open._"


# ── Lifecycle ───────────────────────────────────────────────────────────────

class TestOrchestratorLifecycle:
    @pytest.mark.asyncio
    async def test_stop_sets_running_false(self, orchestrator):
        orchestrator._running = True
        orchestrator._tick_buffer = AsyncMock()
        orchestrator._redis = AsyncMock()
        
        await orchestrator.stop()
        
        assert orchestrator._running is False
        orchestrator._tick_buffer.stop.assert_called_once()
        orchestrator._redis.aclose.assert_called_once()
