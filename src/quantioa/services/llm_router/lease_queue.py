"""
Redis-backed lease queue for the LLM Router.

Manages concurrent access to deployment routes with atomic leasing,
priority-based selection, and crash-safe TTL leases.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass

import redis.asyncio as aioredis

from quantioa.services.llm_router.manifest import Deployment, DeploymentCapabilities
from quantioa.services.llm_router.schemas import RouteState
from quantioa.services.llm_router.state import RouteStateManager

logger = logging.getLogger(__name__)

PREFIX = "llm_router:"
IN_FLIGHT_KEY = PREFIX + "route:{route_id}:in_flight"
LEASE_KEY = PREFIX + "lease:{lease_id}"
LAST_USED_KEY = PREFIX + "route:{route_id}:last_used"
DEFAULT_LEASE_TTL = 30


@dataclass
class Lease:
    lease_id: str
    route_id: str
    created_at: float


class LeaseQueue:
    def __init__(self, redis_client: aioredis.Redis, state_manager: RouteStateManager, lease_ttl: int = DEFAULT_LEASE_TTL) -> None:
        self._redis = redis_client
        self._state = state_manager
        self._lease_ttl = lease_ttl

    async def select_and_lease(
        self,
        candidates: list[Deployment],
        attempted_route_ids: set[str] | None = None,
        requested_capabilities: DeploymentCapabilities | None = None,
        estimated_tokens: int = 1000,
    ) -> tuple[Deployment, Lease] | None:
        attempted = attempted_route_ids or set()
        now = time.time()
        available = [d for d in candidates if d.route_id not in attempted and d.enabled]
        if not available:
            return None
        scored = await self._score_candidates(available, now, requested_capabilities, estimated_tokens)
        for deployment, _ in scored:
            lease = await self._try_lease(deployment, estimated_tokens)
            if lease is not None:
                return deployment, lease
        return None

    async def _score_candidates(
        self,
        candidates: list[Deployment],
        now: float,
        requested_capabilities: DeploymentCapabilities | None,
        estimated_tokens: int,
    ) -> list[tuple[Deployment, float]]:
        scored: list[tuple[Deployment, float]] = []
        for d in candidates:
            if not await self._is_ready(d, now, requested_capabilities, estimated_tokens):
                continue
            in_flight = await self._get_in_flight(d.route_id)
            last_used = await self._get_last_used(d.route_id)
            score = d.priority * 1_000_000 + in_flight * 1_000 + (last_used / 1e9 if last_used > 0 else 0)
            scored.append((d, score))
        scored.sort(key=lambda x: x[1])
        return scored

    async def _is_ready(
        self,
        deployment: Deployment,
        now: float,
        req_caps: DeploymentCapabilities | None = None,
        estimated_tokens: int = 0,
    ) -> bool:
        if not deployment.enabled:
            return False

        if req_caps:
            if req_caps.supports_reasoning and not deployment.capabilities.supports_reasoning:
                return False
            if req_caps.supports_json_mode and not deployment.capabilities.supports_json_mode:
                return False

        state = await self._state.get_state(deployment.route_id)
        if state in (RouteState.EXHAUSTED, RouteState.DISABLED):
            return False
        if state == RouteState.COOLING_DOWN:
            cooldown_until = await self._state.get_cooldown_until(deployment.route_id)
            if now < cooldown_until:
                return False
        scope_cooldown = await self._state.get_scope_cooldown_until(deployment.quota_scope)
        if now < scope_cooldown:
            return False
        model_cooldown = await self._state.get_model_cooldown_until(deployment.model)
        if now < model_cooldown:
            return False
        in_flight = await self._get_in_flight(deployment.route_id)
        if in_flight >= deployment.max_concurrency:
            return False

        # RPM / TPM checks
        current_min = int(now / 60)
        if deployment.rpm > 0 or deployment.tpm > 0:
            pipe = self._redis.pipeline()
            pipe.get(f"{PREFIX}route:{deployment.route_id}:rpm:{current_min}")
            pipe.get(f"{PREFIX}route:{deployment.route_id}:tpm:{current_min}")
            res = await pipe.execute()
            rpm = int(res[0]) if res[0] else 0
            tpm = int(res[1]) if res[1] else 0
            if deployment.rpm > 0 and rpm >= deployment.rpm:
                return False
            if deployment.tpm > 0 and (tpm + estimated_tokens) > deployment.tpm:
                return False

        return True

    async def _try_lease(self, deployment: Deployment, estimated_tokens: int = 1000) -> Lease | None:
        route_id = deployment.route_id
        in_flight_key = IN_FLIGHT_KEY.format(route_id=route_id)
        new_count = await self._redis.incr(in_flight_key)
        await self._redis.expire(in_flight_key, self._lease_ttl * 2)
        if new_count > deployment.max_concurrency:
            await self._redis.decr(in_flight_key)
            return None
        lease_id = f"{route_id}:{uuid.uuid4().hex[:12]}"
        lease = Lease(lease_id=lease_id, route_id=route_id, created_at=time.time())
        
        current_min = int(time.time() / 60)
        pipe = self._redis.pipeline()
        pipe.set(LEASE_KEY.format(lease_id=lease_id), route_id, ex=self._lease_ttl)
        pipe.set(LAST_USED_KEY.format(route_id=route_id), str(time.time()))
        if deployment.rpm > 0:
            rpm_key = f"{PREFIX}route:{route_id}:rpm:{current_min}"
            pipe.incr(rpm_key)
            pipe.expire(rpm_key, 120)
        if deployment.tpm > 0:
            tpm_key = f"{PREFIX}route:{route_id}:tpm:{current_min}"
            pipe.incrby(tpm_key, estimated_tokens)
            pipe.expire(tpm_key, 120)
        await pipe.execute()
        
        return lease

    async def release_lease(self, lease: Lease, actual_tokens: int = 0, estimated_tokens: int = 1000) -> None:
        in_flight_key = IN_FLIGHT_KEY.format(route_id=lease.route_id)
        lease_key = LEASE_KEY.format(lease_id=lease.lease_id)
        
        pipe = self._redis.pipeline()
        pipe.decr(in_flight_key)
        pipe.delete(lease_key)
        
        # Adjust TPM if actual usage was different from estimate
        if actual_tokens > 0 and actual_tokens != estimated_tokens:
            diff = actual_tokens - estimated_tokens
            current_min = int(time.time() / 60)
            tpm_key = f"{PREFIX}route:{lease.route_id}:tpm:{current_min}"
            pipe.incrby(tpm_key, diff)
            
        results = await pipe.execute()
        if isinstance(results[0], int) and results[0] < 0:
            await self._redis.set(in_flight_key, 0)

    async def _get_in_flight(self, route_id: str) -> int:
        val = await self._redis.get(IN_FLIGHT_KEY.format(route_id=route_id))
        if val is None:
            return 0
        try:
            return max(0, int(val))
        except (ValueError, TypeError):
            return 0

    async def _get_last_used(self, route_id: str) -> float:
        val = await self._redis.get(LAST_USED_KEY.format(route_id=route_id))
        if val is None:
            return 0.0
        try:
            return float(val.decode() if isinstance(val, bytes) else val)
        except (ValueError, TypeError):
            return 0.0

    async def get_earliest_retry_after(self, candidates: list[Deployment]) -> float:
        now = time.time()
        earliest = float("inf")
        route_ids = [d.route_id for d in candidates if d.enabled]
        cooldowns = await self._state.get_all_cooldown_until(route_ids)
        for _, cooldown_until in cooldowns.items():
            if cooldown_until > now:
                earliest = min(earliest, cooldown_until - now)
        seen_scopes: set[str] = set()
        for d in candidates:
            if d.enabled and d.quota_scope not in seen_scopes:
                seen_scopes.add(d.quota_scope)
                sc = await self._state.get_scope_cooldown_until(d.quota_scope)
                if sc > now:
                    earliest = min(earliest, sc - now)
        return max(0.0, earliest) if earliest != float("inf") else 0.0
