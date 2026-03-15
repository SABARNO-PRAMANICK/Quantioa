"""
Tests for Phase 8: SwarmMemory — Mem0 wrapper with scoping, expiry, and consolidation.
All Mem0 SDK calls are mocked (no real API requests).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from functools import partial
from unittest.mock import MagicMock, patch, AsyncMock

import pytest

# ── Helpers ──────────────────────────────────────────────────────────────────

def _make_memory(
    mem_id: str = "mem-1",
    memory: str = "Bought RELIANCE at 2850",
    symbol: str = "RELIANCE",
    pnl: float | None = 1250.0,
    expiry_offset_days: int = 7,
    session: str | None = None,
    created_at: str | None = None,
) -> dict:
    """Build a fake Mem0 memory dict."""
    expiry = (datetime.now(tz=timezone.utc) + timedelta(days=expiry_offset_days)).isoformat()
    return {
        "id": mem_id,
        "memory": memory,
        "created_at": created_at or datetime.now(tz=timezone.utc).isoformat(),
        "metadata": {
            "symbol": symbol,
            "expiry": expiry,
            "pnl": pnl,
            "session": session or datetime.now(tz=timezone.utc).strftime("%Y-%m-%d"),
        },
    }


@pytest.fixture
def mock_mem0_client():
    """Return a mocked MemoryClient."""
    client = MagicMock()
    client.add = MagicMock(return_value={"id": "new-mem-123"})
    client.search = MagicMock(return_value={"results": []})
    client.delete = MagicMock(return_value=True)
    return client


@pytest.fixture
def memory(mock_mem0_client):
    """Return a SwarmMemory instance with a mocked Mem0 client."""
    with patch("quantioa.services.ai.memory.MemoryClient", return_value=mock_mem0_client):
        with patch("quantioa.services.ai.memory.settings") as mock_settings:
            mock_settings.mem0_api_key = "test-api-key"
            mock_settings.mem0_expiry_days_default = 14
            from quantioa.services.ai.memory import SwarmMemory
            mem = SwarmMemory(api_key="test-key")
    return mem


# ── Store Tests ──────────────────────────────────────────────────────────────


class TestStoreTradeMemory:
    @pytest.mark.asyncio
    async def test_calls_client_add(self, memory, mock_mem0_client):
        result = await memory.store_trade_memory(
            symbol="RELIANCE",
            trade_summary="Bought RELIANCE at 2850",
            user_id="user_abc",
        )

        assert result == "new-mem-123"
        assert mock_mem0_client.add.call_count == 1

    @pytest.mark.asyncio
    async def test_includes_correct_scoping(self, memory, mock_mem0_client):
        await memory.store_trade_memory(
            symbol="TCS",
            trade_summary="Sold TCS at 3500",
            user_id="user_abc",
            agent_id="worker_0",
        )

        call_kwargs = mock_mem0_client.add.call_args
        assert call_kwargs.kwargs["user_id"] == "user_abc"
        assert call_kwargs.kwargs["agent_id"] == "worker_0"

    @pytest.mark.asyncio
    async def test_includes_expiry_metadata(self, memory, mock_mem0_client):
        await memory.store_trade_memory(
            symbol="RELIANCE",
            trade_summary="test",
            user_id="u1",
            expiry_days=7,
        )

        call_kwargs = mock_mem0_client.add.call_args
        metadata = call_kwargs.kwargs["metadata"]
        assert "expiry" in metadata
        assert "symbol" in metadata
        assert metadata["symbol"] == "RELIANCE"

    @pytest.mark.asyncio
    async def test_includes_pnl_when_provided(self, memory, mock_mem0_client):
        await memory.store_trade_memory(
            symbol="RELIANCE",
            trade_summary="test",
            user_id="u1",
            pnl=500.0,
        )

        call_kwargs = mock_mem0_client.add.call_args
        metadata = call_kwargs.kwargs["metadata"]
        assert metadata["pnl"] == 500.0

    @pytest.mark.asyncio
    async def test_returns_none_on_failure(self, memory, mock_mem0_client):
        mock_mem0_client.add.side_effect = Exception("API error")

        result = await memory.store_trade_memory(
            symbol="X", trade_summary="t", user_id="u1",
        )
        assert result is None


# ── Retrieve Tests ───────────────────────────────────────────────────────────


class TestRetrieveSymbolHistory:
    @pytest.mark.asyncio
    async def test_calls_search(self, memory, mock_mem0_client):
        mock_mem0_client.search.return_value = {"results": []}

        result = await memory.retrieve_symbol_history(
            symbol="RELIANCE", user_id="u1"
        )

        assert mock_mem0_client.search.call_count == 1
        assert result == []

    @pytest.mark.asyncio
    async def test_filters_expired_memories(self, memory, mock_mem0_client):
        expired = _make_memory(mem_id="old", expiry_offset_days=-1)
        valid = _make_memory(mem_id="new", expiry_offset_days=7)
        mock_mem0_client.search.return_value = {"results": [expired, valid]}

        result = await memory.retrieve_symbol_history(
            symbol="RELIANCE", user_id="u1"
        )

        assert len(result) == 1
        assert result[0]["id"] == "new"

    @pytest.mark.asyncio
    async def test_keeps_unexpired_memories(self, memory, mock_mem0_client):
        m1 = _make_memory(mem_id="a", expiry_offset_days=5)
        m2 = _make_memory(mem_id="b", expiry_offset_days=10)
        mock_mem0_client.search.return_value = {"results": [m1, m2]}

        result = await memory.retrieve_symbol_history(
            symbol="RELIANCE", user_id="u1"
        )

        assert len(result) == 2

    @pytest.mark.asyncio
    async def test_handles_missing_expiry(self, memory, mock_mem0_client):
        m = _make_memory()
        del m["metadata"]["expiry"]  # No expiry — should be included
        mock_mem0_client.search.return_value = {"results": [m]}

        result = await memory.retrieve_symbol_history(
            symbol="RELIANCE", user_id="u1"
        )

        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_filters_wrong_symbol(self, memory, mock_mem0_client):
        wrong = _make_memory(symbol="TCS")
        right = _make_memory(symbol="RELIANCE")
        mock_mem0_client.search.return_value = {"results": [wrong, right]}

        result = await memory.retrieve_symbol_history(
            symbol="RELIANCE", user_id="u1"
        )

        assert len(result) == 1
        assert result[0]["metadata"]["symbol"] == "RELIANCE"


# ── Format Tests ─────────────────────────────────────────────────────────────


class TestFormatForPrompt:
    def test_returns_markdown_with_memories(self, memory):
        memories = [_make_memory(pnl=1250)]
        result = memory.format_for_prompt(memories)

        assert "### Prior Trade History" in result
        assert "RELIANCE" in result
        assert "₹+1250" in result

    def test_returns_fallback_when_empty(self, memory):
        result = memory.format_for_prompt([])
        assert "No prior trade history" in result


# ── Consolidation Tests ──────────────────────────────────────────────────────


class TestNightlyConsolidation:
    @pytest.mark.asyncio
    async def test_empty_day_returns_zero_stats(self, memory, mock_mem0_client):
        mock_mem0_client.search.return_value = {"results": []}

        stats = await memory.nightly_consolidation("u1")

        assert stats["symbols_consolidated"] == 0
        assert stats["memories_deleted"] == 0
        assert stats["memscenes_created"] == 0

    @pytest.mark.asyncio
    async def test_groups_by_symbol_and_consolidates(self, memory, mock_mem0_client):
        today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
        memories = [
            _make_memory(mem_id="r1", symbol="RELIANCE", session=today),
            _make_memory(mem_id="r2", symbol="RELIANCE", session=today),
            _make_memory(mem_id="t1", symbol="TCS", session=today),
        ]
        mock_mem0_client.search.return_value = {"results": memories}

        with patch("quantioa.llm.client.swarm_inference", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = {"content": "RELIANCE exhibited bullish momentum today with strong volume."}

            stats = await memory.nightly_consolidation("u1")

        assert stats["symbols_consolidated"] == 2
        assert stats["memscenes_created"] == 2
        # LLM called once per symbol group
        assert mock_llm.call_count == 2

    @pytest.mark.asyncio
    async def test_deletes_raw_memories(self, memory, mock_mem0_client):
        today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
        memories = [
            _make_memory(mem_id="r1", symbol="RELIANCE", session=today),
            _make_memory(mem_id="r2", symbol="RELIANCE", session=today),
        ]
        mock_mem0_client.search.return_value = {"results": memories}

        with patch("quantioa.llm.client.swarm_inference", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = {"content": "Consolidated MemScene paragraph."}

            await memory.nightly_consolidation("u1")

        # Delete should be called for each raw memory
        assert mock_mem0_client.delete.call_count == 2

    @pytest.mark.asyncio
    async def test_stores_memscene_with_correct_metadata(self, memory, mock_mem0_client):
        today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
        memories = [_make_memory(mem_id="r1", symbol="RELIANCE", session=today, pnl=500)]
        mock_mem0_client.search.return_value = {"results": memories}

        with patch("quantioa.llm.client.swarm_inference", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = {"content": "RELIANCE was bullish with strong OFI signals."}

            await memory.nightly_consolidation("u1")

        # The second call to client.add is the MemScene store (first was during setup if any)
        # Find the add call with agent_id="consolidator"
        add_calls = mock_mem0_client.add.call_args_list
        consolidation_call = [c for c in add_calls if c.kwargs.get("agent_id") == "consolidator"]
        assert len(consolidation_call) == 1
        meta = consolidation_call[0].kwargs["metadata"]
        assert meta["type"] == "memscene"
        assert meta["symbol"] == "RELIANCE"
