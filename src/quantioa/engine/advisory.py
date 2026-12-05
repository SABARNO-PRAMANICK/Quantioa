"""
Advisory State, Cache, and Degradation Ladder for Decoupled AI Trading (Phase 0).

Decouples the tick-processing hot path from upstream AI inference by caching
multi-agent regime assessments in Redis with a 2-hour TTL and maintaining an
in-memory cache for sub-millisecond retrieval (<1ms).

Implements the L0-L4 Degradation Ladder:
- L0 (Full AI Active): Fresh advisory (<60 min old); full risk sizing.
- L1 (Cached Advisory): Age 60-120 min; continue trading with existing bias.
- L2 (Stale Advisory): Age > 120 min; scale active position sizing down by 50%.
- L3 (Deterministic-Only): Gemini unreachable/expired; fallback to local math indicators & SNN.
- L4 (Emergency Defense): Data/broker anomaly; freeze all new entries, hard stops only.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import redis.asyncio as aioredis

logger = logging.getLogger(__name__)


class DegradationLevel(str, Enum):
    """Operational degradation ladder levels."""

    L0_FULL_AI = "L0_FULL_AI"                    # Fresh advisory state (<60 min old)
    L1_CACHED = "L1_CACHED"                      # Cached advisory (60 - 120 min old)
    L2_STALE = "L2_STALE"                        # Stale advisory (>120 min old, 50% risk cut)
    L3_DETERMINISTIC = "L3_DETERMINISTIC"        # Deterministic-only fallback (pure math indicators)
    L4_EMERGENCY_DEFENSE = "L4_EMERGENCY_DEFENSE"# Emergency defense (freeze all new entries)


@dataclass
class AdvisoryState:
    """Multi-agent regime assessment cached with TTL."""

    symbol: str
    regime: str = "NEUTRAL"                      # BULLISH, BEARISH, NEUTRAL, RANGE_BOUND
    bias: str = "NEUTRAL"                        # LONG_ONLY, SHORT_ONLY, NEUTRAL
    sentiment_score: float = 0.0
    confidence: float = 0.0
    risk_multiplier: float = 1.0
    invalidation_price: float | None = None
    reasoning: str = ""                          # Real multi-agent Chain-of-Thought rationale
    ttl_seconds: int = 7200                      # 2 hours
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "regime": self.regime,
            "bias": self.bias,
            "sentiment_score": self.sentiment_score,
            "confidence": self.confidence,
            "risk_multiplier": self.risk_multiplier,
            "invalidation_price": self.invalidation_price,
            "reasoning": self.reasoning,
            "ttl_seconds": self.ttl_seconds,
            "timestamp": self.timestamp,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AdvisoryState:
        return cls(
            symbol=data.get("symbol", ""),
            regime=data.get("regime", "NEUTRAL"),
            bias=data.get("bias", "NEUTRAL"),
            sentiment_score=float(data.get("sentiment_score", 0.0)),
            confidence=float(data.get("confidence", 0.0)),
            risk_multiplier=float(data.get("risk_multiplier", 1.0)),
            invalidation_price=float(data["invalidation_price"]) if data.get("invalidation_price") is not None else None,
            reasoning=str(data.get("reasoning", "")),
            ttl_seconds=int(data.get("ttl_seconds", 7200)),
            timestamp=float(data.get("timestamp", time.time())),
        )


class AdvisoryCache:
    """Manages Redis and in-memory advisory state with degradation ladder resolution."""

    REDIS_KEY_PREFIX = "advisory:"

    def __init__(self, redis_client: aioredis.Redis | None = None) -> None:
        self._redis = redis_client
        self._local_cache: dict[str, AdvisoryState] = {}
        self._emergency_mode: bool = False

    def set_emergency_defense(self, enabled: bool) -> None:
        """Manually trigger or disarm Level 4 Emergency Defense."""
        self._emergency_mode = enabled
        logger.warning("Emergency Defense (L4) set to: %s", enabled)

    @property
    def is_emergency_defense_active(self) -> bool:
        return self._emergency_mode

    async def get_advisory(self, symbol: str) -> tuple[AdvisoryState | None, DegradationLevel, float]:
        """Retrieve advisory and evaluate current degradation level in <1ms.

        Returns:
            (advisory, degradation_level, effective_risk_multiplier)
        """
        now = time.time()

        # Check L4 Emergency Defense first
        if self._emergency_mode:
            advisory = self._local_cache.get(symbol)
            return advisory, DegradationLevel.L4_EMERGENCY_DEFENSE, 0.0

        advisory = self._local_cache.get(symbol)

        # If not in local memory, try loading from Redis once
        if advisory is None and self._redis is not None:
            try:
                raw = await self._redis.get(f"{self.REDIS_KEY_PREFIX}{symbol}")
                if raw:
                    data = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8"))
                    advisory = AdvisoryState.from_dict(data)
                    self._local_cache[symbol] = advisory
            except Exception as e:
                logger.debug("Redis advisory fetch error for %s: %s", symbol, e)

        # L3 Fallback: No advisory available or expired beyond 4 hours
        if advisory is None:
            return None, DegradationLevel.L3_DETERMINISTIC, 0.5

        age_seconds = now - advisory.timestamp

        # L0: Fresh (<60 min)
        if age_seconds < 3600.0:
            return advisory, DegradationLevel.L0_FULL_AI, advisory.risk_multiplier

        # L1: Cached (60 to 120 min)
        if 3600.0 <= age_seconds < 7200.0:
            return advisory, DegradationLevel.L1_CACHED, advisory.risk_multiplier

        # L2: Stale (120 min to 4 hours) - scale risk down by 50%
        if 7200.0 <= age_seconds < 14400.0:
            return advisory, DegradationLevel.L2_STALE, advisory.risk_multiplier * 0.5

        # Beyond 4 hours: Drop to L3 Deterministic-Only
        return advisory, DegradationLevel.L3_DETERMINISTIC, 0.5

    async def set_advisory(self, advisory: AdvisoryState) -> None:
        """Store advisory state in both in-memory cache and Redis with TTL."""
        self._local_cache[advisory.symbol] = advisory

        if self._redis is not None:
            try:
                payload = json.dumps(advisory.to_dict())
                await self._redis.set(
                    f"{self.REDIS_KEY_PREFIX}{advisory.symbol}",
                    payload,
                    ex=advisory.ttl_seconds,
                )
            except Exception as e:
                logger.error("Failed to write advisory to Redis for %s: %s", advisory.symbol, e)

    def set_local_advisory(self, advisory: AdvisoryState) -> None:
        """Directly update the in-memory cache (for synchronous test harness)."""
        self._local_cache[advisory.symbol] = advisory

    async def clear(self, symbols: list[str] | None = None) -> None:
        """Drop advisory state (in-memory + Redis) so a cold start shows no stale AI output.

        Passing `symbols` clears just those keys; `None` scans and clears every
        `advisory:*` key. Never touches the news/sentiment caches.
        """
        self._local_cache.clear()
        self._emergency_mode = False
        if self._redis is None:
            return
        try:
            if symbols:
                keys = [f"{self.REDIS_KEY_PREFIX}{s}" for s in symbols]
            else:
                keys = []
                async for k in self._redis.scan_iter(match=f"{self.REDIS_KEY_PREFIX}*"):
                    keys.append(k)
            if keys:
                await self._redis.delete(*keys)
            logger.info("Advisory cache cleared (%d keys)", len(keys))
        except Exception as e:
            logger.warning("Failed to clear advisory cache: %s", e)
