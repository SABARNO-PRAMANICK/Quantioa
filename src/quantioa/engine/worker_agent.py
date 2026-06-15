"""
Phase 8 — Stateless Swarm Worker Agent.

Implements the single exported function ``execute_deep_dive()``, called by
each concurrent worker coroutine in the swarm orchestrator. Workers are
intentionally stateless — they pull all context from external shared stores
(Redis tick data, Mem0 memories, Redis sentiment cache) and push results to
the trade proposal queue.

Data flow within execute_deep_dive():
    1. Redis   → Last 60 minutes of enriched tick+indicator candles
    2. Mem0    → Prior trade memories for the symbol (filtered by expiry)
    3. Redis   → Cached Perplexity sentiment for the symbol
    4. Redis   → This morning's market briefing (overnight Perplexity run)
    5. Build   → ~4,500-token context prompt
    6. Gemini  → Single-shot inference via swarm_inference()
    7. Parse   → JSON response → TradeProposal or None (for HOLD)

The worker never modifies Redis, Mem0, or the broker. It only reads and
returns a structured proposal. All side effects belong to the PM gate loop.
"""

from __future__ import annotations

import json
import logging
import time

import redis.asyncio as aioredis

from quantioa.config import settings
from quantioa.llm.client import swarm_inference
from quantioa.models.types import DeepDiveTask, TradeProposal
from quantioa.services.ai.memory import SwarmMemory

logger = logging.getLogger(__name__)

# ── System prompt ─────────────────────────────────────────────────────────────
_WORKER_SYSTEM_PROMPT = """\
You are a thoughtful quantitative trading analyst for Quantioa, a crypto \
perpetual futures trading engine. You analyse perpetual contracts on Hyperliquid.

Your role is NOT to trade. Your role is to provide a carefully reasoned trade \
proposal based on the market data you receive. The default output is HOLD.

STRICT RULES:
1. Only recommend LONG or SHORT if the risk/reward ratio is greater than 2:1.
2. Entry price must be within 0.3% of the current mark price.
3. Stop-loss must be ATR-based and respect liquidation distance (min 2% cushion).
4. Consider funding rate cost — if you're paying > 0.03%/8h, factor it into R:R.
5. Confidence must reflect genuine conviction — not optimism.
6. Respond ONLY with valid JSON. No preamble, no explanation outside JSON.

OUTPUT FORMAT (strict JSON):
{
  "action": "LONG" | "SHORT" | "HOLD",
  "confidence": <float 0.0–1.0>,
  "entry_price": <float>,
  "stop_loss": <float>,
  "take_profit": <float>,
  "leverage": <int, 1-10>,
  "reasoning": "<concise rationale, max 200 chars>"
}
"""


async def execute_deep_dive(
    task: DeepDiveTask,
    worker_id: int,
    redis_client: aioredis.Redis,
    memory: SwarmMemory,
    user_id: str,
) -> TradeProposal | None:
    """Execute a full deep-dive analysis for a symbol and return a trade proposal.

    This function is the entire body of each worker coroutine. It is stateless
    — all inputs come from the arguments, all outputs are returned as a value.

    Args:
        task: The DeepDiveTask popped from the priority queue.
        worker_id: Integer index of the calling worker (0–N).
        redis_client: Async Redis client for data reads.
        memory: SwarmMemory instance for Mem0 retrieval.
        user_id: Quantioa platform user ID for memory scoping.

    Returns:
        A TradeProposal if action is BUY or SELL, None if the model returns HOLD.
    """
    symbol = task.symbol
    start_ts = time.time()
    logger.info("Worker-%d: starting deep-dive for %s (source=%s)", worker_id, symbol, task.source)

    # ── 1. Gather Redis tick history ────────────────────────────────────────
    if redis_client is not None:
        tick_candles = await _fetch_tick_history(redis_client, symbol, lookback_minutes=60)
    else:
        tick_candles = []

    # ── 2. Fetch Mem0 trade memories ────────────────────────────────────────
    if memory is not None:
        memories = await memory.retrieve_symbol_history(
            symbol=symbol,
            user_id=user_id,
            agent_id="pm",  # Workers read PM-stored trade history
        )
        memory_text = memory.format_for_prompt(memories)
    else:
        memory_text = "_No trade memory available (backtest mode)._"

    # ── 3. Fetch cached sentiment ────────────────────────────────────────────
    if redis_client is not None:
        sentiment_text = await _fetch_sentiment(redis_client, symbol)
    else:
        sentiment_text = "_Sentiment unavailable (backtest mode)._"

    # ── 4. Fetch morning briefing ────────────────────────────────────────────
    if redis_client is not None:
        briefing_text = await _fetch_morning_briefing(redis_client, user_id)
    else:
        briefing_text = "_Morning briefing unavailable (backtest mode)._"

    # ── 5. Build context prompt ──────────────────────────────────────────────
    user_prompt = _build_user_prompt(
        symbol=symbol,
        task=task,
        tick_candles=tick_candles,
        memory_text=memory_text,
        sentiment_text=sentiment_text,
        briefing_text=briefing_text,
    )

    # ── 6. LLM inference ─────────────────────────────────────────────────────
    try:
        result = await swarm_inference(
            system_prompt=_WORKER_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            model=settings.worker_model,
            temperature=0.3,
            max_tokens=512,
        )
        raw_content = result["content"]
    except Exception as exc:
        logger.error("Worker-%d: inference failed for %s: %s", worker_id, symbol, exc)
        return None

    # ── 7. Parse JSON response ────────────────────────────────────────────────
    proposal = _parse_response(raw_content, symbol, worker_id)

    elapsed = round(time.time() - start_ts, 2)
    if proposal is None or proposal.action == "HOLD":
        logger.info(
            "Worker-%d: %s → HOLD (%.2fs, source=%s)", worker_id, symbol, elapsed, task.source
        )
        return None

    logger.info(
        "Worker-%d: %s → %s conf=%.2f entry=%.2f (%.2fs)",
        worker_id, symbol, proposal.action, proposal.confidence, proposal.entry_price, elapsed,
    )
    return proposal


# ── Private helpers ───────────────────────────────────────────────────────────

async def _fetch_tick_history(
    redis: aioredis.Redis,
    symbol: str,
    lookback_minutes: int,
) -> list[dict]:
    """Fetch enriched tick candles from Redis sorted set."""
    import time as _time
    cutoff = _time.time() - (lookback_minutes * 60)
    try:
        raw_entries = await redis.zrangebyscore(
            f"ticks:{symbol}",
            min=cutoff,
            max="+inf",
        )
        result = []
        for raw in raw_entries:
            try:
                result.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
        return result[-60:]  # Cap at last 60 candles
    except Exception as exc:  # noqa: BLE001
        logger.warning("Worker: Redis tick fetch failed for %s: %s", symbol, exc)
        return []


async def _fetch_sentiment(redis: aioredis.Redis, symbol: str) -> str:
    """Fetch cached Perplexity sentiment from Redis."""
    try:
        data = await redis.get(f"sentiment:{symbol}")
        if data:
            return data if isinstance(data, str) else data.decode()
        return "_No cached sentiment available._"
    except Exception:  # noqa: BLE001
        return "_Sentiment unavailable._"


async def _fetch_morning_briefing(redis: aioredis.Redis, user_id: str) -> str:
    """Fetch today's overnight morning briefing from Redis."""
    try:
        data = await redis.get(f"morning_briefing:{user_id}")
        if data:
            return data if isinstance(data, str) else data.decode()
        return "_No morning briefing available for today._"
    except Exception:  # noqa: BLE001
        return "_Morning briefing unavailable._"


def _build_user_prompt(
    symbol: str,
    task: DeepDiveTask,
    tick_candles: list[dict],
    memory_text: str,
    sentiment_text: str,
    briefing_text: str,
) -> str:
    """Assemble the ~4,500-token user prompt from all context sources."""
    # Latest snapshot (last candle)
    latest = tick_candles[-1] if tick_candles else {}

    # Build indicator table (last 10 candles for brevity)
    sample = tick_candles[-10:] if tick_candles else []
    rows = []
    for c in sample:
        ts = str(c.get("timestamp", "?"))[:16]
        rows.append(
            f"| {ts} | {c.get('close', '?')} | {c.get('rsi', '?')} | "
            f"{c.get('macd_hist', '?')} | {c.get('atr', '?')} | "
            f"{c.get('ofi', '?')} | {c.get('vwap', '?')} |"
        )
    indicator_table = "\n".join(rows) if rows else "_No indicator history available._"

    return f"""## Deep-Dive Analysis Request: {symbol}

**Trigger source:** {task.source}
**Task priority:** {'URGENT (anomaly)' if task.priority == 0 else 'Normal (heartbeat)'}

---

### Current Market Snapshot
- Close: {latest.get('close', 'N/A')}
- RSI(14): {latest.get('rsi', 'N/A')}
- MACD Hist: {latest.get('macd_hist', 'N/A')}
- ATR: {latest.get('atr', 'N/A')} ({latest.get('atr_pct', 'N/A')}%)
- OFI: {latest.get('ofi', 'N/A')}
- VWAP: {latest.get('vwap', 'N/A')}
- EMA9/EMA21: {latest.get('ema_9', 'N/A')} / {latest.get('ema_21', 'N/A')}

---

### Last 10 Indicator Candles
| Timestamp | Close | RSI | MACD_Hist | ATR | OFI | VWAP |
|---|---|---|---|---|---|---|
{indicator_table}

---

### Sentiment Analysis
{sentiment_text}

---

### Morning Briefing
{briefing_text}

---

{memory_text}

---

Based on all of the above, provide your trade recommendation for {symbol}.
Remember: default is HOLD. Only recommend BUY/SELL if risk/reward > 2:1.
"""


def _parse_response(raw: str, symbol: str, worker_id: int) -> TradeProposal | None:
    """Parse the LLM JSON response into a TradeProposal.

    Handles markdown fencing and partial JSON. Falls back to HOLD on any
    parse error — never crash the worker on bad model output.
    """
    # Strip markdown code fences if present
    text = raw.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        text = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Try to find first { ... } block
        start = text.find("{")
        end = text.rfind("}") + 1
        if start >= 0 and end > start:
            try:
                data = json.loads(text[start:end])
            except json.JSONDecodeError:
                logger.warning("Worker-%d: could not parse JSON for %s, defaulting to HOLD", worker_id, symbol)
                return _hold_proposal(symbol, worker_id)
        else:
            logger.warning("Worker-%d: no JSON found in response for %s", worker_id, symbol)
            return _hold_proposal(symbol, worker_id)

    action = str(data.get("action", "HOLD")).upper()
    if action not in ("LONG", "SHORT", "HOLD"):
        action = "HOLD"

    confidence = float(data.get("confidence", 0.0))
    confidence = max(0.0, min(1.0, confidence))

    entry_price = float(data.get("entry_price", 0.0))
    stop_loss = float(data.get("stop_loss", 0.0))
    take_profit = float(data.get("take_profit", 0.0))
    reasoning = str(data.get("reasoning", ""))[:500]

    # Sanity check prices
    if action in ("LONG", "SHORT") and (entry_price <= 0 or stop_loss <= 0 or take_profit <= 0):
        logger.warning(
            "Worker-%d: invalid prices for %s (%s entry=%.2f sl=%.2f tp=%.2f) → HOLD",
            worker_id, symbol, action, entry_price, stop_loss, take_profit,
        )
        action = "HOLD"

    return TradeProposal(
        symbol=symbol,
        action=action,
        confidence=confidence,
        entry_price=entry_price,
        stop_loss=stop_loss,
        take_profit=take_profit,
        reasoning=reasoning,
        worker_id=worker_id,
    )


def _hold_proposal(symbol: str, worker_id: int) -> TradeProposal:
    """Return a safe HOLD proposal as a fallback on parse errors."""
    return TradeProposal(
        symbol=symbol,
        action="HOLD",
        confidence=0.0,
        entry_price=0.0,
        stop_loss=0.0,
        take_profit=0.0,
        reasoning="Parse error fallback",
        worker_id=worker_id,
    )
