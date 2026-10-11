"""
Redis-backed route state management for the LLM Router.

Stores per-route operational state:
- ready / cooling_down / exhausted / disabled
- cooldown_until timestamps
- Last error and failure counts
- Quota scope cooldowns (shared across routes)

All state keys use Redis DB 8 with prefix `llm_router:`.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import redis.asyncio as aioredis

from quantioa.services.llm_router.schemas import RouteState

logger = logging.getLogger(__name__)

# Redis key prefixes
PREFIX = "llm_router:"
ROUTE_STATE_KEY = PREFIX + "route:{route_id}:state"
ROUTE_COOLDOWN_KEY = PREFIX + "route:{route_id}:cooldown_until"
ROUTE_ERROR_KEY = PREFIX + "route:{route_id}:last_error"
ROUTE_FAILURES_KEY = PREFIX + "route:{route_id}:failures"
SCOPE_COOLDOWN_KEY = PREFIX + "scope:{scope}:cooldown_until"
MODEL_COOLDOWN_KEY = PREFIX + "model:{model}:cooldown_until"
MODEL_CONSECUTIVE_503_KEY = PREFIX + "model:{model}:consecutive_503"


class RouteStateManager:
    """Manages operational state of deployment routes in Redis."""

    def __init__(self, redis_client: aioredis.Redis) -> None:
        self._redis = redis_client

    async def get_state(self, route_id: str) -> RouteState:
        """Get the current state of a route."""
        key = ROUTE_STATE_KEY.format(route_id=route_id)
        val = await self._redis.get(key)
        if val is None:
            return RouteState.READY
        try:
            return RouteState(val.decode() if isinstance(val, bytes) else val)
        except ValueError:
            return RouteState.READY

    async def set_state(self, route_id: str, state: RouteState) -> None:
        """Set the state of a route."""
        key = ROUTE_STATE_KEY.format(route_id=route_id)
        await self._redis.set(key, state.value)

    async def set_cooling_down(
        self,
        route_id: str,
        cooldown_until: float,
        error_msg: str = "",
    ) -> None:
        """Mark a route as cooling down until a specific timestamp."""
        now = time.time()
        ttl = max(int(cooldown_until - now) + 5, 10)  # +5s safety margin

        pipe = self._redis.pipeline()
        pipe.set(
            ROUTE_STATE_KEY.format(route_id=route_id),
            RouteState.COOLING_DOWN.value,
            ex=ttl,
        )
        pipe.set(
            ROUTE_COOLDOWN_KEY.format(route_id=route_id),
            str(cooldown_until),
            ex=ttl,
        )
        if error_msg:
            pipe.set(
                ROUTE_ERROR_KEY.format(route_id=route_id),
                error_msg[:500],
                ex=ttl,
            )
        pipe.incr(ROUTE_FAILURES_KEY.format(route_id=route_id))
        pipe.expire(ROUTE_FAILURES_KEY.format(route_id=route_id), 3600)
        await pipe.execute()

    async def set_scope_cooldown(
        self,
        scope: str,
        cooldown_until: float,
    ) -> None:
        """Cool down an entire quota scope (shared across routes)."""
        now = time.time()
        ttl = max(int(cooldown_until - now) + 5, 10)
        await self._redis.set(
            SCOPE_COOLDOWN_KEY.format(scope=scope),
            str(cooldown_until),
            ex=ttl,
        )

    async def get_cooldown_until(self, route_id: str) -> float:
        """Get the cooldown expiry timestamp for a route."""
        val = await self._redis.get(
            ROUTE_COOLDOWN_KEY.format(route_id=route_id)
        )
        if val is None:
            return 0.0
        try:
            return float(val.decode() if isinstance(val, bytes) else val)
        except (ValueError, TypeError):
            return 0.0

    async def get_scope_cooldown_until(self, scope: str) -> float:
        """Get the cooldown expiry timestamp for a quota scope."""
        val = await self._redis.get(
            SCOPE_COOLDOWN_KEY.format(scope=scope)
        )
        if val is None:
            return 0.0
        try:
            return float(val.decode() if isinstance(val, bytes) else val)
        except (ValueError, TypeError):
            return 0.0

    async def set_model_cooldown(
        self,
        model: str,
        cooldown_until: float,
        consecutive_count: int,
    ) -> None:
        """Cool down an entire upstream model and track consecutive 503 failures."""
        now = time.time()
        ttl = max(int(cooldown_until - now) + 5, 10)
        pipe = self._redis.pipeline()
        pipe.set(
            MODEL_COOLDOWN_KEY.format(model=model),
            str(cooldown_until),
            ex=ttl,
        )
        pipe.set(
            MODEL_CONSECUTIVE_503_KEY.format(model=model),
            str(consecutive_count),
            ex=3600,
        )
        await pipe.execute()

    async def get_model_cooldown_until(self, model: str) -> float:
        """Get the cooldown expiry timestamp for an upstream model."""
        val = await self._redis.get(
            MODEL_COOLDOWN_KEY.format(model=model)
        )
        if val is None:
            return 0.0
        try:
            return float(val.decode() if isinstance(val, bytes) else val)
        except (ValueError, TypeError):
            return 0.0

    async def get_model_consecutive_503(self, model: str) -> int:
        """Get consecutive 503 failure count for an upstream model."""
        val = await self._redis.get(
            MODEL_CONSECUTIVE_503_KEY.format(model=model)
        )
        if val is None:
            return 0
        try:
            return int(val.decode() if isinstance(val, bytes) else val)
        except (ValueError, TypeError):
            return 0

    async def reset_model_503(self, model: str) -> None:
        """Reset consecutive 503 counter and cooldown for a model upon recovery."""
        pipe = self._redis.pipeline()
        pipe.delete(MODEL_COOLDOWN_KEY.format(model=model))
        pipe.delete(MODEL_CONSECUTIVE_503_KEY.format(model=model))
        await pipe.execute()

    async def mark_exhausted(self, route_id: str, error_msg: str = "") -> None:
        """Mark a route as exhausted (402 insufficient credits)."""
        pipe = self._redis.pipeline()
        pipe.set(ROUTE_STATE_KEY.format(route_id=route_id), RouteState.EXHAUSTED.value)
        if error_msg:
            pipe.set(ROUTE_ERROR_KEY.format(route_id=route_id), error_msg[:500])
        await pipe.execute()

    async def mark_disabled(self, route_id: str, error_msg: str = "") -> None:
        """Mark a route as disabled (401 / invalid key)."""
        pipe = self._redis.pipeline()
        pipe.set(ROUTE_STATE_KEY.format(route_id=route_id), RouteState.DISABLED.value)
        if error_msg:
            pipe.set(ROUTE_ERROR_KEY.format(route_id=route_id), error_msg[:500])
        await pipe.execute()

    async def reset_route(self, route_id: str) -> None:
        """Admin reset: clear state, cooldown, errors for a route."""
        pipe = self._redis.pipeline()
        pipe.delete(ROUTE_STATE_KEY.format(route_id=route_id))
        pipe.delete(ROUTE_COOLDOWN_KEY.format(route_id=route_id))
        pipe.delete(ROUTE_ERROR_KEY.format(route_id=route_id))
        pipe.delete(ROUTE_FAILURES_KEY.format(route_id=route_id))
        await pipe.execute()

    async def get_route_info(self, route_id: str) -> dict[str, Any]:
        """Get all state info for a route (for admin API)."""
        pipe = self._redis.pipeline()
        pipe.get(ROUTE_STATE_KEY.format(route_id=route_id))
        pipe.get(ROUTE_COOLDOWN_KEY.format(route_id=route_id))
        pipe.get(ROUTE_ERROR_KEY.format(route_id=route_id))
        pipe.get(ROUTE_FAILURES_KEY.format(route_id=route_id))
        results = await pipe.execute()

        def _decode(v: Any) -> str | None:
            if v is None:
                return None
            return v.decode() if isinstance(v, bytes) else str(v)

        state_str = _decode(results[0])
        cooldown_str = _decode(results[1])
        error_str = _decode(results[2])
        failures_str = _decode(results[3])

        return {
            "state": state_str or RouteState.READY.value,
            "cooldown_until": float(cooldown_str) if cooldown_str else None,
            "last_error": error_str,
            "failure_count": int(failures_str) if failures_str else 0,
        }

    async def get_all_cooldown_until(self, route_ids: list[str]) -> dict[str, float]:
        """Batch fetch cooldown timestamps for multiple routes."""
        if not route_ids:
            return {}

        pipe = self._redis.pipeline()
        for rid in route_ids:
            pipe.get(ROUTE_COOLDOWN_KEY.format(route_id=rid))
        results = await pipe.execute()

        out: dict[str, float] = {}
        for rid, val in zip(route_ids, results):
            if val is not None:
                try:
                    out[rid] = float(val.decode() if isinstance(val, bytes) else val)
                except (ValueError, TypeError):
                    out[rid] = 0.0
            else:
                out[rid] = 0.0
        return out
