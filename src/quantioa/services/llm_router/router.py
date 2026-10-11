"""
Main routing orchestrator for the LLM Router.

Handles alias resolution, route selection via lease queue,
LiteLLM attempt execution, and the fallback loop with 429-aware cooldowns.
"""

from __future__ import annotations

import logging
import random
import time
from typing import Any

from quantioa.services.llm_router.errors import (
    ErrorCategory,
    ClassifiedError,
    classify_error,
    DEFAULT_429_COOLDOWN,
    DEFAULT_5XX_COOLDOWN,
    DEFAULT_TIMEOUT_COOLDOWN,
    DEFAULT_JITTER_MAX,
)
from quantioa.services.llm_router.lease_queue import Lease, LeaseQueue
from quantioa.services.llm_router.litellm_adapter import call_provider
from quantioa.services.llm_router.manifest import Deployment, RouterManifest, DeploymentCapabilities
from quantioa.services.llm_router.state import RouteStateManager

logger = logging.getLogger(__name__)


from collections import deque
import numpy as np


class NoRouteAvailableError(Exception):
    """Raised when no route is currently usable for a request."""

    def __init__(self, message: str, retry_after_seconds: float = 0.0, attempted_routes: list[str] | None = None):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
        self.attempted_routes = attempted_routes or []


class ContextWindowError(Exception):
    """Raised when the request exceeds context window limits (not retryable)."""
    pass


class AdaptiveTimeoutTracker:
    """Tracks latency percentiles and computes adaptive p95 timeouts.
    
    Formula: Timeout = clamp(1.5 * p95 + 2 * sigma, 8s, 45s).
    """

    def __init__(self, window_size: int = 100, default_p95: float = 12.0, default_sigma: float = 2.0) -> None:
        self._samples: deque[float] = deque(maxlen=window_size)
        self._default_p95 = default_p95
        self._default_sigma = default_sigma

    def record_latency(self, latency_seconds: float) -> None:
        if latency_seconds > 0:
            self._samples.append(latency_seconds)

    def get_timeout(self) -> float:
        if len(self._samples) < 3:
            p95 = self._default_p95
            sigma = self._default_sigma
        else:
            p95 = float(np.percentile(list(self._samples), 95))
            sigma = float(np.std(list(self._samples)))

        calc = 1.5 * p95 + 2.0 * sigma
        return max(8.0, min(45.0, calc))


class RetryBudgetTracker:
    """Enforces retry budget: retries capped at 15% of first-attempt volume over rolling 60s."""

    def __init__(self, window_seconds: float = 60.0, retry_cap_fraction: float = 0.15) -> None:
        self._window_seconds = window_seconds
        self._retry_cap_fraction = retry_cap_fraction
        self._first_attempts: deque[float] = deque()
        self._retries: deque[float] = deque()

    def _evict_old(self, now: float) -> None:
        cutoff = now - self._window_seconds
        while self._first_attempts and self._first_attempts[0] < cutoff:
            self._first_attempts.popleft()
        while self._retries and self._retries[0] < cutoff:
            self._retries.popleft()

    def record_first_attempt(self) -> None:
        now = time.time()
        self._evict_old(now)
        self._first_attempts.append(now)

    def can_retry(self) -> bool:
        now = time.time()
        self._evict_old(now)
        first_attempts = len(self._first_attempts)
        current_retries = len(self._retries)
        if first_attempts == 0:
            return False
        return ((current_retries + 1) / first_attempts) <= self._retry_cap_fraction

    def record_retry(self) -> None:
        now = time.time()
        self._evict_old(now)
        self._retries.append(now)


class LLMRouter:
    """Core routing engine with 429-aware lease queue fallback."""

    def __init__(
        self,
        manifest: RouterManifest,
        state_manager: RouteStateManager,
        lease_queue: LeaseQueue,
        retry_cap_fraction: float = 0.15,
    ) -> None:
        self._manifest = manifest
        self._state = state_manager
        self._queue = lease_queue
        self.timeout_tracker = AdaptiveTimeoutTracker()
        self.retry_budget = RetryBudgetTracker(retry_cap_fraction=retry_cap_fraction)

    async def route_request(
        self,
        alias: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.0,
        max_tokens: int = 4096,
        seed: int | None = 4299,
        extra_body: dict[str, Any] | None = None,
        response_format: dict[str, str] | None = None,
        timeout: float = 12.0,
    ) -> dict[str, Any]:
        """Route an LLM request through the lease queue with automatic failover.

        1. Resolve alias to ordered candidate deployments
        2. Select best ready route via lease queue
        3. Attempt call through LiteLLM with adaptive p95 timeout
        4. On 429: cool down key/scope, rotate to next ready route in pool
        5. On 503: cool down entire model with exponential jitter, DO NOT rotate keys
        6. On retry exhaustion or budget limit: return 503 with retry_after

        Returns dict with: content, reasoning_details, model, usage, route_id
        """
        candidates = self._manifest.get_routes_for_alias(alias)
        if not candidates:
            raise NoRouteAvailableError(f"No routes configured for alias {alias!r}")

        # Adaptive p95 timeout: clamp(1.5 * p95 + 2 * sigma, 8s, 45s) unless explicitly overridden
        effective_timeout = timeout if timeout != 12.0 else self.timeout_tracker.get_timeout()
        self.retry_budget.record_first_attempt()

        attempted: set[str] = set()
        attempted_list: list[str] = []

        req_caps = DeploymentCapabilities()
        if extra_body and extra_body.get("reasoning", {}).get("enabled"):
            req_caps.supports_reasoning = True
        if response_format and response_format.get("type") == "json_object":
            req_caps.supports_json_mode = True
        if extra_body:
            req_caps.supports_extra_body = True

        while True:
            if len(attempted) > 0:
                # Check retry budget: cap retries at 15% of first attempts over rolling 60s
                if not self.retry_budget.can_retry():
                    retry_after = await self._queue.get_earliest_retry_after(candidates)
                    logger.warning(
                        "Retry budget cap (15%%) exceeded over rolling 60s for alias %s. Aborting retries.",
                        alias,
                    )
                    raise NoRouteAvailableError(
                        f"Retry budget (15%) exceeded over rolling 60s for alias {alias!r}",
                        retry_after_seconds=retry_after or 5.0,
                        attempted_routes=attempted_list,
                    )
                self.retry_budget.record_retry()

            result = await self._queue.select_and_lease(
                candidates, 
                attempted,
                requested_capabilities=req_caps,
                estimated_tokens=1000
            )
            if result is None:
                # All routes exhausted for this request
                retry_after = await self._queue.get_earliest_retry_after(candidates)
                raise NoRouteAvailableError(
                    f"All routes exhausted for alias {alias!r}",
                    retry_after_seconds=retry_after,
                    attempted_routes=attempted_list,
                )

            deployment, lease = result
            attempted.add(deployment.route_id)
            attempted_list.append(deployment.route_id)

            t_start = time.time()
            try:
                response = await call_provider(
                    deployment=deployment,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    seed=seed,
                    extra_body=extra_body,
                    response_format=response_format,
                    timeout=effective_timeout,
                )
                latency = time.time() - t_start
                self.timeout_tracker.record_latency(latency)
                await self._state.reset_model_503(deployment.model)

                # Success — release lease and return
                response_dict = self._build_response(response, deployment)
                actual_tokens = response_dict.get("usage", {}).get("prompt_tokens", 0) + response_dict.get("usage", {}).get("completion_tokens", 0)
                await self._queue.release_lease(lease, actual_tokens=actual_tokens, estimated_tokens=1000)
                return response_dict

            except Exception as exc:
                # Release lease
                await self._queue.release_lease(lease)

                # Classify error
                classified = classify_error(exc)
                logger.warning(
                    "Route %s failed (%s): %s",
                    deployment.route_id,
                    classified.category.value,
                    classified.message[:200],
                )

                # Apply state transitions
                await self._handle_error(deployment, classified)

                # Context window errors are not retryable on any route
                if classified.category == ErrorCategory.CONTEXT_WINDOW:
                    raise ContextWindowError(classified.message) from exc

                # If 503 / SERVICE_UNAVAILABLE: upstream model outage!
                # Do NOT rotate keys within the same model/upstream (prevents 11x self-inflicted DDoS)
                if classified.category == ErrorCategory.SERVICE_UNAVAILABLE:
                    for cand in candidates:
                        if cand.model == deployment.model:
                            attempted.add(cand.route_id)
                    remaining_different = [
                        c for c in candidates if c.route_id not in attempted and c.model != deployment.model
                    ]
                    if not remaining_different:
                        retry_after = await self._queue.get_earliest_retry_after(candidates)
                        raise NoRouteAvailableError(
                            f"Upstream model {deployment.model!r} unavailable (503). Backing off without key rotation.",
                            retry_after_seconds=retry_after or 10.0,
                            attempted_routes=attempted_list,
                        ) from exc

                # If not retryable on other routes (and not 503 failover to alternate model), give up
                if not classified.retryable_on_other_route and classified.category != ErrorCategory.SERVICE_UNAVAILABLE:
                    raise

                # Otherwise: loop continues, trying next route

    async def _handle_error(self, deployment: Deployment, classified: ClassifiedError) -> None:
        """Apply state transitions based on error classification."""
        now = time.time()
        jitter = random.uniform(0, DEFAULT_JITTER_MAX)

        if classified.category == ErrorCategory.RATE_LIMITED:
            retry_after = classified.retry_after or DEFAULT_429_COOLDOWN
            cooldown_until = now + retry_after + jitter
            await self._state.set_cooling_down(deployment.route_id, cooldown_until, classified.message)
            # Cool down the shared quota scope too
            if deployment.quota_scope != deployment.route_id:
                await self._state.set_scope_cooldown(deployment.quota_scope, cooldown_until)
            logger.info("Route %s cooled down until +%.0fs (scope: %s)", deployment.route_id, retry_after + jitter, deployment.quota_scope)

        elif classified.category == ErrorCategory.SERVICE_UNAVAILABLE:
            # Model/upstream-scoped 503: exponential backoff with full jitter on the model
            consec = await self._state.get_model_consecutive_503(deployment.model)
            c = consec + 1
            base_backoff = 5.0
            max_backoff = 120.0
            backoff = min(max_backoff, base_backoff * (2 ** c))
            jittered_backoff = random.uniform(0.5 * backoff, backoff)
            cooldown_until = now + jittered_backoff
            await self._state.set_model_cooldown(deployment.model, cooldown_until, c)
            await self._state.set_cooling_down(deployment.route_id, cooldown_until, classified.message)
            logger.warning(
                "Upstream model %s returned 503 Service Unavailable. Backing off model with jitter for %.1fs (consecutive=%d). No key rotation.",
                deployment.model,
                jittered_backoff,
                c,
            )

        elif classified.category == ErrorCategory.INSUFFICIENT_CREDITS:
            await self._state.mark_exhausted(deployment.route_id, classified.message)
            logger.warning("Route %s marked EXHAUSTED (402)", deployment.route_id)

        elif classified.category == ErrorCategory.AUTH_ERROR:
            auth_cooldown = 300.0  # 5 minutes
            cooldown_until = now + auth_cooldown + jitter
            await self._state.set_cooling_down(deployment.route_id, cooldown_until, classified.message)
            logger.warning("Route %s cooled down for %.0fs (auth error)", deployment.route_id, auth_cooldown)

        elif classified.category in (ErrorCategory.SERVER_ERROR, ErrorCategory.TIMEOUT):
            cooldown_secs = DEFAULT_TIMEOUT_COOLDOWN if classified.category == ErrorCategory.TIMEOUT else DEFAULT_5XX_COOLDOWN
            cooldown_until = now + cooldown_secs + jitter
            await self._state.set_cooling_down(deployment.route_id, cooldown_until, classified.message)

        elif classified.category == ErrorCategory.UNKNOWN:
            cooldown_until = now + DEFAULT_5XX_COOLDOWN + jitter
            await self._state.set_cooling_down(deployment.route_id, cooldown_until, classified.message)

    @staticmethod
    def _build_response(response: Any, deployment: Deployment) -> dict[str, Any]:
        """Extract a normalized response dict from a LiteLLM response."""
        msg = response.choices[0].message
        usage = {}
        if response.usage:
            usage = {
                "prompt_tokens": response.usage.prompt_tokens,
                "completion_tokens": response.usage.completion_tokens,
            }
        return {
            "content": msg.content or "",
            "reasoning_details": getattr(msg, "reasoning_details", None) or getattr(msg, "reasoning_content", None),
            "message": msg,
            "model": deployment.model,
            "route_id": deployment.route_id,
            "usage": usage,
        }
