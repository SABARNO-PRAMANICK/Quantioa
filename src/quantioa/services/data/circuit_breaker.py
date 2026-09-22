"""
Redis-Backed Async Circuit Breaker for WebSocket data feeds.

Implements the classic three-state circuit breaker pattern (CLOSED → OPEN →
HALF_OPEN → CLOSED) backed by a Redis hash so that state is shared across
all processes and worker nodes. This prevents "split brain" where one worker
thinks the feed is healthy while another has detected failures.

States:
    CLOSED   — Normal operation. Ticks are flowing, trading proceeds.
    OPEN     — Too many consecutive failures. ALL trading halted. No
               reconnection attempts for ``timeout_seconds``.
    HALF_OPEN — Timeout expired. Allow exactly one test connection. If it
                succeeds → CLOSED. If it fails → OPEN again.

Redis key: ``circuit_breaker:{broker_name}``
Hash fields:
    state       : "CLOSED" | "OPEN" | "HALF_OPEN"
    failures    : int (consecutive failure count)
    opened_at   : float (Unix timestamp when OPEN was set)
    test_sent   : "1" | "0" (prevents multiple HALF_OPEN test connections)
"""

from __future__ import annotations

import logging
import time

import redis.asyncio as aioredis

from quantioa.config import settings

logger = logging.getLogger(__name__)

STATE_CLOSED = "CLOSED"
STATE_OPEN = "OPEN"
STATE_HALF_OPEN = "HALF_OPEN"


def _to_str(value) -> str:
    """Safely decode Redis value to str (handles both bytes and str)."""
    return value.decode() if isinstance(value, bytes) else str(value)


class DataFeedCircuitBreaker:
    """Redis-backed circuit breaker for a named broker WebSocket feed.

    Usage::

        breaker = DataFeedCircuitBreaker(redis_client, "hyperliquid")

        # In the WebSocket receive loop:
        try:
            msg = await ws.recv()
            await breaker.record_success()
        except Exception:
            await breaker.record_failure()

        # Before any trading decision or reconnect attempt:
        if not await breaker.is_call_permitted():
            await asyncio.sleep(5)
            continue
    """

    def __init__(
        self,
        redis_client: aioredis.Redis,
        broker_name: str = "hyperliquid",
        fail_max: int | None = None,
        timeout_seconds: int | None = None,
    ) -> None:
        """Initialise the circuit breaker.

        Args:
            redis_client: Async Redis client (shared with tick buffer).
            broker_name: Logical name of the broker feed, used as key suffix.
            fail_max: Number of consecutive failures before tripping OPEN.
            timeout_seconds: Seconds to stay OPEN before allowing a test.
        """
        self._redis = redis_client
        self._key = f"circuit_breaker:{broker_name}"
        self._fail_max = fail_max or settings.circuit_breaker_fail_max
        self._timeout = timeout_seconds or settings.circuit_breaker_timeout_seconds

    # ── State inspection ───────────────────────────────────────────────────

    async def get_state(self) -> str:
        """Return the current circuit breaker state from Redis."""
        state = await self._redis.hget(self._key, "state") # type: ignore
        return _to_str(state) if state else STATE_CLOSED

    async def is_call_permitted(self) -> bool:
        """Return True if trading / reconnection is currently allowed.

        Called before every loop iteration in the swarm orchestrator and
        before every WebSocket reconnect attempt.
        """
        state = await self.get_state()

        if state == STATE_CLOSED:
            return True

        if state == STATE_OPEN:
            # Check if the OPEN timeout has elapsed → transition to HALF_OPEN
            raw = await self._redis.hget(self._key, "opened_at") # type: ignore
            opened_at = float(_to_str(raw)) if raw else 0.0
            elapsed = time.time() - opened_at

            if elapsed >= self._timeout:
                # Only one test connection allowed in HALF_OPEN
                test_sent = await self._redis.hget(self._key, "test_sent") # type: ignore
                if test_sent and _to_str(test_sent) == "1":
                    return False  # Already waiting for test result
                await self._redis.hmset(  # type: ignore[attr-defined]
                    self._key,
                    {"state": STATE_HALF_OPEN, "test_sent": "0"},
                )
                logger.warning(
                    "CircuitBreaker[%s]: OPEN → HALF_OPEN after %ds",
                    self._key,
                    int(elapsed),
                )
                return True  # Allow the single test call
            return False  # Still OPEN, timeout not elapsed

        if state == STATE_HALF_OPEN:
            # Allow only one test; mark it sent so subsequent calls are blocked
            test_sent = await self._redis.hget(self._key, "test_sent") # type: ignore
            if test_sent and _to_str(test_sent) == "1":
                return False
            return True

        return True  # Unknown state → fail-open (conservative choice)

    # ── State transitions ──────────────────────────────────────────────────

    async def record_success(self) -> None:
        """Call after a successful WebSocket message is received.

        Resets failure count. If in HALF_OPEN, transitions to CLOSED.
        """
        state = await self.get_state()
        if state == STATE_HALF_OPEN:
            await self._redis.hmset(  # type: ignore[attr-defined]
                self._key,
                {"state": STATE_CLOSED, "failures": 0, "test_sent": "0"},
            )
            logger.info("CircuitBreaker[%s]: HALF_OPEN → CLOSED (test succeeded)", self._key)
        elif state == STATE_CLOSED:
            # Just reset the failure counter (no state change needed)
            await self._redis.hset(self._key, "failures", "0") # type: ignore

    async def record_failure(self) -> None:
        """Call after a WebSocket error, timeout, or connection drop.

        Increments the failure counter. Trips to OPEN when ``fail_max`` is
        reached. From HALF_OPEN, any failure immediately returns to OPEN.
        """
        state = await self.get_state()

        if state == STATE_HALF_OPEN:
            # Test connection failed → back to OPEN immediately
            await self._redis.hmset(  # type: ignore[attr-defined]
                self._key,
                {
                    "state": STATE_OPEN,
                    "opened_at": str(time.time()),
                    "test_sent": "0",
                    "failures": str(self._fail_max),
                },
            )
            logger.error(
                "CircuitBreaker[%s]: HALF_OPEN → OPEN (test failed)", self._key
            )
            return

        # Increment failure count atomically
        new_count = int(await self._redis.hincrby(self._key, "failures", 1)) # type: ignore

        if new_count >= self._fail_max:
            await self._redis.hmset(  # type: ignore[attr-defined]
                self._key,
                {
                    "state": STATE_OPEN,
                    "opened_at": str(time.time()),
                    "test_sent": "0",
                },
            )
            logger.critical(
                "CircuitBreaker[%s]: CLOSED → OPEN after %d failures. "
                "ALL TRADING HALTED.",
                self._key,
                new_count,
            )

    async def force_close(self) -> None:
        """Manually reset the breaker to CLOSED (for ops/admin use)."""
        await self._redis.hmset(  # type: ignore[attr-defined]
            self._key,
            {"state": STATE_CLOSED, "failures": "0", "test_sent": "0"},
        )
        logger.warning("CircuitBreaker[%s]: Manually reset to CLOSED", self._key)

    async def get_diagnostics(self) -> dict:
        """Return the full Redis hash as a diagnostic dict."""
        raw = await self._redis.hgetall(self._key) # type: ignore
        return {_to_str(k): _to_str(v) for k, v in raw.items()}
