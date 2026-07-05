"""
LLM Router FastAPI service — owns all provider API keys and routes every LLM call.

Endpoints:
  Internal:
    POST /internal/llm/chat-with-reasoning
    POST /internal/llm/swarm-inference
    POST /internal/llm/sentiment-query
    POST /v1/chat/completions
  Admin:
    GET  /health
    GET  /routes
    GET  /routes/{route_id}
    POST /routes/{route_id}/reset
    POST /reload
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as aioredis
from fastapi import Depends, FastAPI, HTTPException, status

from quantioa.services.llm_router.lease_queue import LeaseQueue
from quantioa.services.llm_router.manifest import RouterManifest, load_manifest
from quantioa.services.llm_router.router import (
    ContextWindowError,
    LLMRouter,
    NoRouteAvailableError,
)
from quantioa.services.llm_router.schemas import (
    ChatRequest,
    ChatResponse,
    HealthResponse,
    OpenAIChatRequest,
    OpenAIChatResponse,
    RouterErrorResponse,
    RouteState,
    RouteStatus,
    SentimentQueryRequest,
    SentimentQueryResponse,
    SwarmInferenceRequest,
    SwarmInferenceResponse,
    UsageInfo,
)
from quantioa.services.llm_router.security import verify_internal_token
from quantioa.services.llm_router.state import RouteStateManager

logger = logging.getLogger(__name__)

# ─── Module-level singletons ──────────────────────────────────────────────────

_redis: aioredis.Redis | None = None
_manifest: RouterManifest | None = None
_router: LLMRouter | None = None
_state_manager: RouteStateManager | None = None
_lease_queue: LeaseQueue | None = None


def _get_redis_url() -> str:
    return os.environ.get("REDIS_URL", "redis://localhost:6379/8")


async def _init_components() -> None:
    global _redis, _manifest, _router, _state_manager, _lease_queue

    redis_url = _get_redis_url()
    _redis = aioredis.from_url(redis_url, decode_responses=False)
    await _redis.ping()
    logger.info("Redis connected: %s", redis_url)

    _manifest = load_manifest()
    _state_manager = RouteStateManager(_redis)
    _lease_queue = LeaseQueue(_redis, _state_manager)
    _router = LLMRouter(_manifest, _state_manager, _lease_queue)

    # Clear stale route states from previous runs.
    # Without this, DISABLED/EXHAUSTED routes from a crashed or
    # misconfigured previous session would permanently block routing.
    for route_id in _manifest.deployments:
        await _state_manager.reset_route(route_id)
    logger.info("Reset all %d route states to READY", len(_manifest.deployments))

    logger.info(
        "LLM Router initialized: %d deployments, %d aliases",
        len(_manifest.deployments),
        len(_manifest.aliases),
    )


async def _shutdown_components() -> None:
    global _redis
    if _redis:
        await _redis.aclose()
        _redis = None


# ─── Lifespan ──────────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _init_components()
    yield
    await _shutdown_components()


app = FastAPI(
    title="Quantioa LLM Router",
    version="1.0.0",
    description="429-aware lease queue LLM router",
    lifespan=lifespan,
)


# ─── Helpers ───────────────────────────────────────────────────────────────────


def _get_router() -> LLMRouter:
    if _router is None:
        raise HTTPException(status_code=503, detail="Router not initialized")
    return _router


async def _route_or_503(
    alias: str,
    messages: list[dict[str, Any]],
    temperature: float = 0.0,
    max_tokens: int = 4096,
    seed: int | None = 4299,
    extra_body: dict[str, Any] | None = None,
    response_format: dict[str, str] | None = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Route a request or raise 503 with retry_after."""
    router = _get_router()
    try:
        return await router.route_request(
            alias=alias,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            seed=seed,
            extra_body=extra_body,
            response_format=response_format,
            timeout=timeout,
        )
    except NoRouteAvailableError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "error": str(e),
                "retry_after_seconds": e.retry_after_seconds,
                "attempted_routes": e.attempted_routes,
            },
        )
    except ContextWindowError as e:
        raise HTTPException(status_code=400, detail={"error": f"Context window exceeded: {e}"})


# ─── Internal Endpoints ───────────────────────────────────────────────────────


@app.post(
    "/internal/llm/chat-with-reasoning",
    response_model=ChatResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def chat_with_reasoning(req: ChatRequest) -> ChatResponse:
    alias = req.model or "alpha-generator"
    extra_body = req.extra_body
    if req.enable_reasoning and extra_body is None:
        extra_body = {"reasoning": {"enabled": True}}

    result = await _route_or_503(
        alias=alias,
        messages=req.messages,
        temperature=req.temperature,
        max_tokens=req.max_tokens,
        seed=req.seed,
        extra_body=extra_body,
        timeout=req.timeout,
    )
    return ChatResponse(
        content=result["content"],
        reasoning_details=result.get("reasoning_details"),
        model=result.get("model", ""),
        usage=UsageInfo(**(result.get("usage", {}))),
        route_id=result.get("route_id", ""),
    )


@app.post(
    "/internal/llm/swarm-inference",
    response_model=SwarmInferenceResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def swarm_inference(req: SwarmInferenceRequest) -> SwarmInferenceResponse:
    alias = req.model or "alpha-generator"
    messages = [
        {"role": "system", "content": req.system_prompt},
        {"role": "user", "content": req.user_prompt},
    ]
    result = await _route_or_503(
        alias=alias,
        messages=messages,
        temperature=req.temperature,
        max_tokens=req.max_tokens,
        seed=req.seed,
        response_format=req.response_format,
        timeout=req.timeout,
    )
    return SwarmInferenceResponse(
        content=result["content"],
        usage=UsageInfo(**(result.get("usage", {}))),
        route_id=result.get("route_id", ""),
    )


@app.post(
    "/internal/llm/sentiment-query",
    response_model=SentimentQueryResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def sentiment_query(req: SentimentQueryRequest) -> SentimentQueryResponse:
    messages = []
    if req.system_prompt:
        messages.append({"role": "system", "content": req.system_prompt})
    messages.append({"role": "user", "content": req.prompt})

    result = await _route_or_503(
        alias="sentiment",
        messages=messages,
        temperature=0.0,
        timeout=req.timeout,
    )
    return SentimentQueryResponse(
        content=result["content"],
        route_id=result.get("route_id", ""),
    )


@app.post(
    "/v1/chat/completions",
    response_model=OpenAIChatResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def openai_chat_completions(req: OpenAIChatRequest) -> OpenAIChatResponse:
    alias = req.model
    result = await _route_or_503(
        alias=alias,
        messages=req.messages,
        temperature=req.temperature or 0.0,
        max_tokens=req.max_tokens or 4096,
        seed=req.seed,
        extra_body=req.extra_body,
        response_format=req.response_format,
    )
    return OpenAIChatResponse(
        model=result.get("model", alias),
        choices=[{
            "index": 0,
            "message": {"role": "assistant", "content": result["content"]},
            "finish_reason": "stop",
        }],
        usage=UsageInfo(**(result.get("usage", {}))),
    )


# ─── Admin Endpoints ──────────────────────────────────────────────────────────


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    redis_ok = False
    if _redis:
        try:
            await _redis.ping()
            redis_ok = True
        except Exception:
            pass

    if _manifest is None:
        return HealthResponse(status="unhealthy", redis_connected=redis_ok)

    # Count states
    ready = cooling = exhausted = disabled = 0
    if _state_manager:
        for route_id in _manifest.deployments:
            state = await _state_manager.get_state(route_id)
            if state == RouteState.READY:
                ready += 1
            elif state == RouteState.COOLING_DOWN:
                cooling += 1
            elif state == RouteState.EXHAUSTED:
                exhausted += 1
            elif state == RouteState.DISABLED:
                disabled += 1

    return HealthResponse(
        status="healthy" if redis_ok else "degraded",
        redis_connected=redis_ok,
        total_routes=len(_manifest.deployments),
        ready_routes=ready,
        cooling_routes=cooling,
        exhausted_routes=exhausted,
        disabled_routes=disabled,
    )


@app.get(
    "/routes",
    response_model=list[RouteStatus],
    dependencies=[Depends(verify_internal_token)],
)
async def list_routes() -> list[RouteStatus]:
    if _manifest is None or _state_manager is None or _lease_queue is None:
        raise HTTPException(status_code=503, detail="Router not initialized")

    statuses = []
    for route_id, dep in _manifest.deployments.items():
        info = await _state_manager.get_route_info(route_id)
        in_flight = await _lease_queue._get_in_flight(route_id)
        statuses.append(RouteStatus(
            route_id=route_id,
            provider=dep.provider,
            model=dep.model,
            alias_group=dep.alias_group,
            state=RouteState(info["state"]),
            priority=dep.priority,
            max_concurrency=dep.max_concurrency,
            in_flight=in_flight,
            cooldown_until=info.get("cooldown_until"),
            quota_scope=dep.quota_scope,
            last_error=info.get("last_error"),
            enabled=dep.enabled,
        ))
    return statuses


@app.get(
    "/routes/{route_id}",
    response_model=RouteStatus,
    dependencies=[Depends(verify_internal_token)],
)
async def get_route(route_id: str) -> RouteStatus:
    if _manifest is None or _state_manager is None or _lease_queue is None:
        raise HTTPException(status_code=503, detail="Router not initialized")
    dep = _manifest.deployments.get(route_id)
    if not dep:
        raise HTTPException(status_code=404, detail=f"Route {route_id!r} not found")
    info = await _state_manager.get_route_info(route_id)
    in_flight = await _lease_queue._get_in_flight(route_id)
    return RouteStatus(
        route_id=route_id,
        provider=dep.provider,
        model=dep.model,
        alias_group=dep.alias_group,
        state=RouteState(info["state"]),
        priority=dep.priority,
        max_concurrency=dep.max_concurrency,
        in_flight=in_flight,
        cooldown_until=info.get("cooldown_until"),
        quota_scope=dep.quota_scope,
        last_error=info.get("last_error"),
        enabled=dep.enabled,
    )


@app.post(
    "/routes/{route_id}/reset",
    dependencies=[Depends(verify_internal_token)],
)
async def reset_route(route_id: str) -> dict[str, str]:
    if _state_manager is None:
        raise HTTPException(status_code=503, detail="Router not initialized")
    if _manifest and route_id not in _manifest.deployments:
        raise HTTPException(status_code=404, detail=f"Route {route_id!r} not found")
    await _state_manager.reset_route(route_id)
    return {"status": "reset", "route_id": route_id}


@app.post(
    "/routes/{route_id}/test",
    dependencies=[Depends(verify_internal_token)],
)
async def test_route(route_id: str) -> dict[str, Any]:
    """Proactively test a route to prove recovery (e.g. from 402 Insufficient Credits)."""
    if _manifest is None or _state_manager is None or _router is None:
        raise HTTPException(status_code=503, detail="Router not initialized")
    dep = _manifest.deployments.get(route_id)
    if not dep:
        raise HTTPException(status_code=404, detail=f"Route {route_id!r} not found")

    try:
        from quantioa.services.llm_router.litellm_adapter import call_provider
        await call_provider(
            deployment=dep,
            messages=[{"role": "user", "content": "Ping"}],
            max_tokens=5,
        )
        
        # If successful, check if it was exhausted/disabled and recover it
        state = await _state_manager.get_state(route_id)
        if state in (RouteState.EXHAUSTED, RouteState.DISABLED, RouteState.COOLING_DOWN):
            await _state_manager.reset_route(route_id)
            return {"status": "recovered", "route_id": route_id}
            
        return {"status": "ok", "route_id": route_id}
    except Exception as e:
        from quantioa.services.llm_router.errors import classify_error
        classified = classify_error(e)
        return {"status": "error", "route_id": route_id, "error": classified.message}


@app.post("/reload", dependencies=[Depends(verify_internal_token)])
async def reload_manifest() -> dict[str, Any]:
    global _manifest, _router
    if _state_manager is None or _lease_queue is None:
        raise HTTPException(status_code=503, detail="Router not initialized")
    try:
        _manifest = load_manifest()
        _router = LLMRouter(_manifest, _state_manager, _lease_queue)
        return {
            "status": "reloaded",
            "deployments": len(_manifest.deployments),
            "aliases": len(_manifest.aliases),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Reload failed: {e}")
