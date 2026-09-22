"""
Phase 8 — Mem0 Hive Mind Integration (Layer 4).

Wraps the ``mem0ai`` Python SDK (``MemoryClient``) to provide structured,
scoped, and temporally-bounded episodic memory for the swarm.

Memory scoping dimensions:
    user_id    : The Quantioa platform user — isolates memories between users.
    agent_id   : "pm", "worker_0" … "worker_4" — prevents context pollution
                 between worker reasoning and PM risk analysis.
    session_id : Today's date ("YYYY-MM-DD") — enforces session isolation so
                 yesterday's macro thesis does not bleed into today's trades.
    metadata   : {"symbol": str, "expiry": str, "pnl": float, ...}
                 Python-side expiry filtering implements EverMemOS temporal
                 constraints (Mem0 itself has no native TTL per memory).

How it works:
    1. After a trade is approved and executed, the PM calls
       ``store_trade_memory()`` with a natural-language summary of the trade.
       Mem0 extracts atomic facts from the message (infer=True by default).

    2. When a worker agent assembles context for Gemini, it calls
       ``retrieve_symbol_history()`` which semantically searches for memories
       related to the symbol. Expired memories are filtered out in Python.

    3. The returned memory list is formatted as a markdown table and injected
       into the worker's ~4,500-token context prompt.

Dependency: ``pip install mem0ai``
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from functools import partial

from mem0 import MemoryClient  # type: ignore[import]

from quantioa.config import settings

logger = logging.getLogger(__name__)


class SwarmMemory:
    """Scoped episodic memory layer for the swarm, backed by Mem0 cloud.

    Usage::

        mem = SwarmMemory()

        # After a trade executes:
        await mem.store_trade_memory(
            symbol="ETH/USDC:USDC",
            trade_summary="Went long ETH at $2850. RSI was 28, MACD bullish cross. "
                          "On-chain flows bullish per rolling briefing.",
            user_id="user_abc",
            pnl=1250.0,
        )

        # Before a worker invokes Gemini:
        history = await mem.retrieve_symbol_history("ETH/USDC:USDC", user_id="user_abc")
    """

    def __init__(self, api_key: str | None = None) -> None:
        """Initialise the Mem0 client.

        Args:
            api_key: Mem0 platform API key. Falls back to
                ``settings.mem0_api_key`` if not provided.
        """
        key = api_key or settings.mem0_api_key
        if not key:
            raise ValueError(
                "MEM0_API_KEY is not set. Please add it to your .env file."
            )
        self._client = MemoryClient(api_key=key)
        self._expiry_days = settings.mem0_expiry_days_default
        logger.info("SwarmMemory: Mem0 client initialised")

    # ── Write ──────────────────────────────────────────────────────────────

    async def store_trade_memory(
        self,
        symbol: str,
        trade_summary: str,
        user_id: str,
        agent_id: str = "pm",
        pnl: float | None = None,
        expiry_days: int | None = None,
    ) -> str | None:
        """Store a trade episode as a Mem0 memory.

        Mem0 automatically extracts atomic facts from the ``trade_summary``
        text (e.g., "RSI was oversold", "stop loss at $2800").

        Args:
            symbol: Trading pair symbol (e.g., "ETH/USDC:USDC").
            trade_summary: Natural-language summary of the trade context and
                outcome. Include price, reasoning, and result.
            user_id: Quantioa user ID for isolation.
            agent_id: Who is storing this memory ("pm" or "worker_N").
            pnl: Realised P&L in USDC, if available at storage time.
            expiry_days: Days until this memory expires. Defaults to
                ``settings.mem0_expiry_days_default``.

        Returns:
            The Mem0 memory ID, or None on failure.
        """
        days = expiry_days if expiry_days is not None else self._expiry_days
        expiry_ts = (datetime.now(tz=timezone.utc) + timedelta(days=days)).isoformat()
        session_id = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")

        messages = [
            {
                "role": "user",
                "content": trade_summary,
            },
            {
                "role": "assistant",
                "content": (
                    f"Memory stored for {symbol}. "
                    f"PnL: {'$' + str(pnl) if pnl is not None else 'pending'}. "
                    f"Expires: {expiry_ts[:10]}."
                ),
            },
        ]

        metadata: dict = {
            "symbol": symbol,
            "expiry": expiry_ts,
            "session": session_id,
        }
        if pnl is not None:
            metadata["pnl"] = pnl

        try:
            loop = asyncio.get_running_loop()
            add_call = partial(
                self._client.add,
                messages=messages,
                user_id=user_id,
                agent_id=agent_id,
                run_id=session_id,
                metadata=metadata,
            )
            result = await loop.run_in_executor(None, add_call)
            memory_id = result.get("id") if isinstance(result, dict) else None
            logger.debug(
                "SwarmMemory: stored memory for %s (agent=%s, id=%s)",
                symbol, agent_id, memory_id,
            )
            return memory_id
        except Exception as exc:  # noqa: BLE001
            logger.error("SwarmMemory: store_trade_memory failed: %s", exc)
            return None

    # ── Read ───────────────────────────────────────────────────────────────

    async def retrieve_symbol_history(
        self,
        symbol: str,
        user_id: str,
        agent_id: str | None = "pm",
        max_results: int = 10,
    ) -> list[dict]:
        """Retrieve relevant trade memories for a symbol (semantic search).

        Searches Mem0's vector store for memories related to the symbol,
        then filters out any memories whose ``metadata.expiry`` has passed.
        The returned list is sorted by recency (newest first).

        Args:
            symbol: Symbol to search for.
            user_id: Quantioa user ID.
            agent_id: Restrict search to memories from a specific agent role.
                Pass ``None`` to search across all agents.
            max_results: Maximum number of memories to return.

        Returns:
            List of memory dicts, each with keys: memory, created_at,
            metadata.symbol, metadata.pnl, score.
        """
        filters: dict = {"user_id": user_id}
        if agent_id:
            filters["agent_id"] = agent_id

        try:
            loop = asyncio.get_running_loop()
            search_call = partial(
                self._client.search,
                query=f"{symbol} trade history analysis",
                filters=filters,
                limit=max_results * 2,  # Fetch extra to account for expiry filtering
            )
            results = await loop.run_in_executor(None, search_call)
        except Exception as exc:  # noqa: BLE001
            logger.error("SwarmMemory: retrieve_symbol_history failed: %s", exc)
            return []

        memories = results.get("results", []) if isinstance(results, dict) else results

        # Filter by symbol and expiry
        now = datetime.now(tz=timezone.utc)
        valid = []
        for m in memories:
            meta = m.get("metadata", {})
            # Symbol filter (Mem0 semantic search may return related symbols)
            if meta.get("symbol") and meta["symbol"] != symbol:
                continue
            # Expiry filter
            expiry_str = meta.get("expiry")
            if expiry_str:
                try:
                    expiry_dt = datetime.fromisoformat(expiry_str)
                    # Ensure timezone-aware comparison
                    if expiry_dt.tzinfo is None:
                        expiry_dt = expiry_dt.replace(tzinfo=timezone.utc)
                    if expiry_dt < now:
                        continue  # Memory expired — skip
                except ValueError:
                    pass  # Invalid expiry format — include anyway

            valid.append(m)

        # Sort by creation date (newest first)
        valid.sort(key=lambda m: m.get("created_at", ""), reverse=True)
        return valid[:max_results]

    def format_for_prompt(self, memories: list[dict]) -> str:
        """Format retrieved memories into a markdown string for LLM injection.

        Args:
            memories: List of memory dicts from ``retrieve_symbol_history()``.

        Returns:
            Formatted markdown table string. Empty string if no memories.
        """
        if not memories:
            return "_No prior trade history found for this symbol._"

        lines = [
            "### Prior Trade History (from Swarm Memory)",
            "| Date | Memory | P&L |",
            "|---|---|---|",
        ]
        for m in memories:
            meta = m.get("metadata", {})
            date = m.get("created_at", "")[:10]  # YYYY-MM-DD
            memory_text = m.get("memory", "").replace("|", "\\|")[:120]
            pnl = meta.get("pnl")
            pnl_str = f"${pnl:+.0f}" if pnl is not None else "—"
            lines.append(f"| {date} | {memory_text} | {pnl_str} |")

        return "\n".join(lines)

    # ── Post-session: Nightly Memory Consolidation ──────────────────────────

    _CONSOLIDATION_SYSTEM_PROMPT = (
        "You are a quantitative trading memory archivist. You receive a batch "
        "of raw episodic trade memories for a single stock symbol from today's "
        "trading session. Your job is to compress them into ONE concise "
        "paragraph (the 'MemScene') that captures:\n"
        "1. Net directional bias observed (bullish / bearish / mixed).\n"
        "2. Key indicator patterns that led to trades (RSI, MACD, OFI, regime).\n"
        "3. Aggregate P&L outcome if available.\n"
        "4. Any recurring pattern the swarm should remember for future sessions.\n\n"
        "Rules:\n"
        "- Max 200 words.\n"
        "- Do NOT invent facts not present in the raw memories.\n"
        "- Write in third person past tense (e.g., 'ETH exhibited…').\n"
        "- Output ONLY the MemScene paragraph, no preamble or formatting."
    )

    async def nightly_consolidation(self, user_id: str) -> dict:
        """Post-market memory consolidation: compress today's episodic memories.

        Pipeline:
            1. Fetch all of today's memories for the user (across all agents).
            2. Group raw memories by symbol.
            3. For each symbol group, call Gemini to compress into a single
               MemScene paragraph (~200 words).
            4. Store the MemScene as a long-term memory with 90-day expiry.
            5. Delete the raw episodic memories that were consolidated.

        This reduces retrieval noise — tomorrow's workers will find one clean
        MemScene per symbol instead of 20+ noisy raw trade snippets.

        Should be scheduled to run every 24 hours (rolling UTC cycle)
        or via a cron job / APScheduler task.

        Args:
            user_id: Quantioa platform user ID.

        Returns:
            Dict with consolidation stats:
                symbols_consolidated (int), memories_deleted (int),
                memscenes_created (int), errors (list[str]).
        """
        today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
        logger.info(
            "SwarmMemory: nightly_consolidation starting for user=%s date=%s",
            user_id, today,
        )

        stats = {
            "symbols_consolidated": 0,
            "memories_deleted": 0,
            "memscenes_created": 0,
            "errors": [],
        }

        # ── Step 1: Fetch today's raw episodic memories ────────────────────
        raw_memories = await self._fetch_todays_memories(user_id, today)
        if not raw_memories:
            logger.info("SwarmMemory: no memories to consolidate for %s", today)
            return stats

        logger.info(
            "SwarmMemory: found %d raw memories to consolidate", len(raw_memories)
        )

        # ── Step 2: Group by symbol ────────────────────────────────────────
        symbol_groups: dict[str, list[dict]] = {}
        for m in raw_memories:
            symbol = m.get("metadata", {}).get("symbol", "_unknown_")
            symbol_groups.setdefault(symbol, []).append(m)

        # ── Step 3–5: Consolidate each symbol group ────────────────────────
        for symbol, memories in symbol_groups.items():
            try:
                success = await self._consolidate_symbol_group(
                    user_id=user_id,
                    symbol=symbol,
                    memories=memories,
                    session_date=today,
                )
                if success:
                    stats["symbols_consolidated"] += 1
                    stats["memscenes_created"] += 1
                    stats["memories_deleted"] += len(memories)
            except Exception as exc:  # noqa: BLE001
                error_msg = f"{symbol}: {exc}"
                stats["errors"].append(error_msg)
                logger.error(
                    "SwarmMemory: consolidation failed for %s: %s", symbol, exc
                )

        logger.info(
            "SwarmMemory: nightly_consolidation complete. "
            "symbols=%d memscenes=%d deleted=%d errors=%d",
            stats["symbols_consolidated"],
            stats["memscenes_created"],
            stats["memories_deleted"],
            len(stats["errors"]),
        )
        return stats

    async def _fetch_todays_memories(
        self, user_id: str, session_date: str
    ) -> list[dict]:
        """Fetch all memories created today for the user across all agents.

        Uses a broad semantic search query and then filters by session date
        in the metadata. Returns raw memory dicts.
        """
        try:
            loop = asyncio.get_running_loop()
            search_call = partial(
                self._client.search,
                query="today's trade history analysis results",
                filters={"user_id": user_id},
                limit=200,  # Upper bound — most trading days produce < 100 memories
            )
            results = await loop.run_in_executor(None, search_call)
        except Exception as exc:  # noqa: BLE001
            logger.error("SwarmMemory: _fetch_todays_memories failed: %s", exc)
            return []

        all_memories = (
            results.get("results", []) if isinstance(results, dict) else results
        )

        # Filter to today's session only
        todays = []
        for m in all_memories:
            meta = m.get("metadata", {})
            # Match by session date stored during store_trade_memory()
            if meta.get("session") == session_date:
                todays.append(m)
            # Fallback: match by created_at date prefix
            elif m.get("created_at", "").startswith(session_date):
                todays.append(m)

        return todays

    async def _consolidate_symbol_group(
        self,
        user_id: str,
        symbol: str,
        memories: list[dict],
        session_date: str,
    ) -> bool:
        """Consolidate a batch of raw memories for one symbol into a MemScene.

        1. Build a text dump of all raw memories for the symbol.
        2. Call Gemini to compress them into a MemScene paragraph.
        3. Store the MemScene as a long-term memory (90-day expiry).
        4. Delete the original raw episodic memories.

        Returns True on success, raises on failure.
        """
        # ── Build raw memory dump for LLM ──────────────────────────────────
        dump_lines = []
        memory_ids = []
        total_pnl = 0.0
        pnl_count = 0

        for m in memories:
            mem_id = m.get("id")
            if mem_id:
                memory_ids.append(mem_id)

            text = m.get("memory", "")
            meta = m.get("metadata", {})
            created = m.get("created_at", "?")[:19]
            pnl = meta.get("pnl")
            if pnl is not None:
                total_pnl += float(pnl)
                pnl_count += 1

            dump_lines.append(f"[{created}] {text}")
            if pnl is not None:
                dump_lines[-1] += f" (PnL: ${pnl:+.0f})"

        raw_dump = "\n".join(dump_lines)
        pnl_summary = (
            f"Aggregate PnL: ${total_pnl:+.0f} across {pnl_count} trades."
            if pnl_count > 0
            else "No PnL data recorded."
        )

        user_prompt = (
            f"## Symbol: {symbol}\n"
            f"## Session: {session_date}\n"
            f"## {pnl_summary}\n"
            f"## Raw episodic memories ({len(memories)} entries):\n\n"
            f"{raw_dump}\n\n"
            f"Compress the above into a single MemScene paragraph."
        )

        # ── LLM summarization ─────────────────────────────────────────────
        from quantioa.llm.client import swarm_inference

        result = await swarm_inference(
            system_prompt=self._CONSOLIDATION_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            temperature=0.2,  # Near-deterministic summary
            max_tokens=400,
        )
        memscene_text = result["content"].strip()

        if not memscene_text or len(memscene_text) < 20:
            logger.warning(
                "SwarmMemory: LLM returned empty/short MemScene for %s, skipping",
                symbol,
            )
            return False

        # ── Store consolidated MemScene as long-term memory ────────────────
        long_term_expiry = (
            datetime.now(tz=timezone.utc) + timedelta(days=90)
        ).isoformat()

        memscene_messages = [
            {
                "role": "user",
                "content": (
                    f"Consolidated MemScene for {symbol} on {session_date}: "
                    f"{memscene_text}"
                ),
            },
            {
                "role": "assistant",
                "content": (
                    f"MemScene stored. {pnl_summary} "
                    f"Compressed from {len(memories)} raw memories."
                ),
            },
        ]

        loop = asyncio.get_running_loop()
        store_call = partial(
            self._client.add,
            messages=memscene_messages,
            user_id=user_id,
            agent_id="consolidator",
            run_id=session_date,
            metadata={
                "symbol": symbol,
                "type": "memscene",
                "session": session_date,
                "expiry": long_term_expiry,
                "source_count": len(memories),
                "aggregate_pnl": total_pnl if pnl_count > 0 else None,
            },
        )
        await loop.run_in_executor(None, store_call)

        logger.info(
            "SwarmMemory: MemScene created for %s (%d memories → 1 scene, PnL=$%.0f)",
            symbol, len(memories), total_pnl,
        )

        # ── Delete raw episodic memories ───────────────────────────────────
        deleted = 0
        for mem_id in memory_ids:
            try:
                delete_call = partial(self._client.delete, memory_id=mem_id)
                await loop.run_in_executor(None, delete_call)
                deleted += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "SwarmMemory: failed to delete memory %s: %s", mem_id, exc
                )

        logger.info(
            "SwarmMemory: deleted %d/%d raw memories for %s",
            deleted, len(memory_ids), symbol,
        )
        return True
