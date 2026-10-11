"""
LLM client — HTTP compatibility layer for the LLM Router.

Preserves the exact same function signatures as the original LiteLLM-direct
implementation, but routes all calls through the internal llm-router service
over HTTP. Falls back to direct LiteLLM if no router URL is configured
(local dev without Docker).

Uses litellm.Router to distribute load across fallback endpoints,
preventing API rate-limit exhaustion during high-volume backtests.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import httpx

from quantioa.config import settings

logger = logging.getLogger(__name__)

# ─── Router HTTP Client ──────────────────────────────────────────────────────

_http_client: httpx.AsyncClient | None = None


def _get_http_client() -> httpx.AsyncClient:
    """Get or create a shared httpx.AsyncClient for router calls."""
    global _http_client
    if _http_client is None or _http_client.is_closed:
        headers = {}
        if settings.llm_router_internal_token:
            headers["Authorization"] = f"Bearer {settings.llm_router_internal_token}"
        _http_client = httpx.AsyncClient(
            base_url=settings.llm_router_url,
            headers=headers,
            timeout=httpx.Timeout(settings.llm_router_timeout_seconds),
        )
    return _http_client


def _router_available() -> bool:
    """Check if the LLM Router URL is configured."""
    return bool(settings.llm_router_url)


# ─── Fallback: Direct LiteLLM (for dev without router) ───────────────────────

_fallback_router = None
_concurrency_limit = asyncio.Semaphore(50)


def _get_fallback_router():
    """Lazy-init the fallback LiteLLM Router for dev mode."""
    global _fallback_router
    if _fallback_router is not None:
        return _fallback_router

    import litellm
    from litellm.router import Router

    litellm.drop_params = True

    # Gather all available Gemini keys for multi-key pool load-balancing
    gemini_keys = []
    if settings.gemini_api_key:
        gemini_keys.append(settings.gemini_api_key)
    for i in range(1, 11):
        k = os.getenv(f"GEMINI_API_KEY_{i:02d}")
        if k and k not in gemini_keys:
            gemini_keys.append(k)

    _model_cluster = [
        {
            "model_name": "alpha-generator-routine",
            "litellm_params": {
                "model": "gemini/gemini-3.5-flash-lite",
                "api_key": k,
                "temperature": 0.0,
            },
        }
        for k in (gemini_keys or [""])
    ] + [
        {
            "model_name": "alpha-generator-anomaly",
            "litellm_params": {
                "model": "gemini/gemini-3.7-flash",
                "api_key": k,
                "temperature": 0.0,
                "thinking": {"type": "enabled", "budget_tokens": 1024},
            },
        }
        for k in (gemini_keys or [""])
    ] + [
        {
            "model_name": "alpha-generator-primary",
            "litellm_params": {
                "model": "gemini/gemini-3.5-flash-lite",
                "api_key": k,
                "temperature": 0.0,
            },
        }
        for k in (gemini_keys or [""])
    ] + [
        {
            "model_name": "alpha-generator-fallback-1",
            "litellm_params": {
                "model": "openrouter/google/gemini-3.5-flash-lite",
                "api_key": settings.openrouter_api_key,
            }
        },
        {
            "model_name": "alpha-generator-fallback-2",
            "litellm_params": {
                "model": "openrouter/x-ai/grok-4.3",
                "api_key": settings.openrouter_api_key,
            }
        },
        {
            "model_name": "alpha-generator-fallback-3",
            "litellm_params": {
                "model": "openrouter/qwen/qwen3.6-max-preview",
                "api_key": settings.openrouter_api_key,
            }
        },
        {
            "model_name": "sentiment-primary",
            "litellm_params": {
                "model": f"openrouter/{settings.perplexity_model}",
                "api_key": settings.openrouter_api_key,
            }
        },
    ]

    primary_fallbacks = []
    if settings.openrouter_api_key:
        primary_fallbacks.extend([
            "alpha-generator-fallback-1",
            "alpha-generator-fallback-2",
            "alpha-generator-fallback-3",
        ])

    fallbacks = [
        {"alpha-generator-primary": primary_fallbacks},
        {"alpha-generator-routine": primary_fallbacks},
        {"alpha-generator-anomaly": ["alpha-generator-routine"] + primary_fallbacks},
    ]

    _fallback_router = Router(
        model_list=_model_cluster,
        fallbacks=fallbacks,
        num_retries=1,
        retry_after=0.1,
        routing_strategy="simple-shuffle",
    )
    return _fallback_router


# ─── Alias Mapping (old model names → router aliases) ────────────────────────

_ALIAS_MAP = {
    "alpha-generator-primary": "alpha-generator",
    "alpha-generator-fallback-1": "alpha-generator",
    "alpha-generator-fallback-2": "alpha-generator",
    "alpha-generator-fallback-3": "alpha-generator",
    "alpha-generator-routine": "alpha-generator-routine",
    "alpha-generator-anomaly": "alpha-generator-anomaly",
    "sentiment-primary": "sentiment",
}


def _resolve_alias(model: str | None) -> str:
    """Map old LiteLLM model names to router aliases."""
    if model is None:
        return "alpha-generator"
    return _ALIAS_MAP.get(model, model)


# ─── Inference Functions ──────────────────────────────────────────────────────


async def chat_with_reasoning(
    messages: list[dict[str, Any]],
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 4096,
    enable_reasoning: bool = True,
) -> dict[str, Any]:
    """Call the configured AI model with resilience and deterministic settings.

    Supports multi-turn reasoning continuation natively.
    Uses temperature=0.0 and seed=4299 for mathematical determinism.
    """
    if _router_available():
        return await _chat_via_router(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            enable_reasoning=enable_reasoning,
        )
    return await _chat_via_fallback(
        messages=messages,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        enable_reasoning=enable_reasoning,
    )


async def _chat_via_router(
    messages: list[dict[str, Any]],
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 4096,
    enable_reasoning: bool = True,
) -> dict[str, Any]:
    """Route chat through the LLM Router service."""
    client = _get_http_client()
    alias = _resolve_alias(model)

    payload = {
        "messages": messages,
        "model": alias,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "enable_reasoning": enable_reasoning,
        "seed": 4299,
        "timeout": 12.0,
    }

    try:
        resp = await client.post("/internal/llm/chat-with-reasoning", json=payload)
        resp.raise_for_status()
        data = resp.json()
        return {
            "content": data.get("content", ""),
            "reasoning_details": data.get("reasoning_details"),
            "message": type("Msg", (), {
                "content": data.get("content", ""),
                "reasoning_details": data.get("reasoning_details"),
            })(),
            "model": data.get("model", alias),
            "usage": data.get("usage", {"prompt_tokens": 0, "completion_tokens": 0}),
            "route_id": data.get("route_id"),
        }
    except httpx.HTTPStatusError as e:
        logger.error("Router chat failed (HTTP %d): %s", e.response.status_code, e.response.text[:500])
        raise RuntimeError(f"LLM Router error: {e.response.status_code} — {e.response.text[:200]}") from e
    except httpx.RequestError as e:
        logger.error("Router chat connection error: %s", e)
        raise RuntimeError(f"LLM Router unreachable: {e}") from e


async def _chat_via_fallback(
    messages: list[dict[str, Any]],
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 4096,
    enable_reasoning: bool = True,
) -> dict[str, Any]:
    """Fallback: direct LiteLLM call (dev mode without router)."""
    router = _get_fallback_router()
    extra_body = {}
    if enable_reasoning:
        extra_body["reasoning"] = {"enabled": True}

    target_model = model or "alpha-generator-primary"

    # Resolve the actual provider model string for param filtering
    _resolved_model = target_model
    for m in router.model_list:
        if m["model_name"] == target_model:
            _resolved_model = m["litellm_params"]["model"]
            break

    # Strip unsupported params for native Gemini provider
    if _resolved_model.startswith("gemini/"):
        extra_body = {}

    try:
        async with _concurrency_limit:
            response = await router.acompletion(
                model=target_model,
                messages=messages,  # type: ignore
                temperature=temperature,
                seed=4299,
                max_tokens=max_tokens,
                extra_body=extra_body if extra_body else None,
                timeout=12.0,
            )

        msg = response.choices[0].message
        return {
            "content": msg.content or "",
            "reasoning_details": getattr(msg, "reasoning_details", None),
            "message": msg,
            "model": target_model,
            "usage": {
                "prompt_tokens": response.usage.prompt_tokens if response.usage else 0,
                "completion_tokens": response.usage.completion_tokens if response.usage else 0,
            },
        }
    except Exception as e:
        logger.error("LLM call failed (target=%s): %s", target_model, e)
        raise


async def chat_simple(
    prompt: str,
    system_prompt: str = "",
    model: str | None = None,
    temperature: float = 0.0,
) -> str:
    """Simple single-turn chat — returns content string only."""
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    result = await chat_with_reasoning(
        messages=messages,
        model=model,
        temperature=temperature,
        enable_reasoning=False,
    )
    return result["content"]


async def chat_continuation(
    initial_messages: list[dict[str, Any]],
    followup: str,
    previous_response: dict[str, Any],
    model: str | None = None,
) -> dict[str, Any]:
    """Continue a reasoning chain by preserving reasoning_details."""
    messages = list(initial_messages)

    # Preserve the assistant message with reasoning_details
    assistant_msg = {
        "role": "assistant",
        "content": previous_response["content"]
    }
    rd = previous_response.get("reasoning_details")
    if rd:
        assistant_msg["reasoning_details"] = rd

    messages.append(assistant_msg)
    messages.append({"role": "user", "content": followup})

    return await chat_with_reasoning(
        messages=messages,
        model=model,
        enable_reasoning=True,
    )


async def sentiment_query(
    prompt: str,
    system_prompt: str = "",
) -> str:
    """Query Perplexity Sonar Pro for sentiment / news analysis."""
    if _router_available():
        return await _sentiment_via_router(prompt, system_prompt)

    # Fallback: direct call
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    result = await chat_with_reasoning(
        messages=messages,
        model="sentiment-primary",
        enable_reasoning=False,
        temperature=0.0,
    )
    return result["content"]


async def _sentiment_via_router(prompt: str, system_prompt: str = "") -> str:
    """Route sentiment query through the LLM Router service."""
    client = _get_http_client()
    payload = {"prompt": prompt, "system_prompt": system_prompt, "timeout": 12.0}

    try:
        resp = await client.post("/internal/llm/sentiment-query", json=payload)
        resp.raise_for_status()
        return resp.json().get("content", "")
    except httpx.HTTPStatusError as e:
        logger.error("Router sentiment failed (HTTP %d): %s", e.response.status_code, e.response.text[:500])
        raise RuntimeError(f"LLM Router error: {e.response.status_code}") from e
    except httpx.RequestError as e:
        logger.error("Router sentiment connection error: %s", e)
        raise RuntimeError(f"LLM Router unreachable: {e}") from e


async def swarm_inference(
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    max_retries: int = 3,  # Kept for signature compatibility
    temperature: float = 0.0,
    max_tokens: int = 512,
) -> dict:
    """Single-shot LLM inference optimised for the swarm worker pool.

    Uses the LLM Router for failover and rate-limit handling.
    """
    if _router_available():
        return await _swarm_via_router(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    # Fallback: direct LiteLLM call
    return await _swarm_via_fallback(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
    )


async def _swarm_via_router(
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 512,
) -> dict:
    """Route swarm inference through the LLM Router service."""
    client = _get_http_client()
    alias = _resolve_alias(model) if model else "alpha-generator"

    payload = {
        "system_prompt": system_prompt,
        "user_prompt": user_prompt,
        "model": alias,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "seed": 4299,
        "timeout": 12.0,
    }

    if "json" in system_prompt.lower():
        payload["response_format"] = {"type": "json_object"}

    try:
        resp = await client.post("/internal/llm/swarm-inference", json=payload)
        resp.raise_for_status()
        data = resp.json()
        return {
            "content": data.get("content", ""),
            "usage": data.get("usage", {}),
        }
    except httpx.HTTPStatusError as e:
        logger.error("Router swarm failed (HTTP %d): %s", e.response.status_code, e.response.text[:500])
        raise RuntimeError(f"swarm_inference: exhausted retries. Last error: Router {e.response.status_code}") from e
    except httpx.RequestError as e:
        logger.error("Router swarm connection error: %s", e)
        raise RuntimeError(f"swarm_inference: exhausted retries. Last error: {e}") from e


async def _swarm_via_fallback(
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 512,
) -> dict:
    """Fallback: direct LiteLLM swarm call (dev mode)."""
    router = _get_fallback_router()
    target_model = model or "alpha-generator-primary"
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    try:
        async with _concurrency_limit:
            response = await router.acompletion(
                model=target_model,
                messages=messages,  # type: ignore
                temperature=temperature,
                seed=4299,
                max_tokens=max_tokens,
                response_format={"type": "json_object"} if "json" in system_prompt.lower() else None,
                timeout=12.0,
            )

        content = response.choices[0].message.content or ""
        usage = {}
        if response.usage:
            usage = {
                "prompt_tokens": response.usage.prompt_tokens,
                "completion_tokens": response.usage.completion_tokens,
            }
        return {"content": content, "usage": usage}

    except Exception as exc:
        logger.error("swarm_inference failed natively: %s", exc)
        raise RuntimeError(f"swarm_inference: exhausted retries. Last error: {exc}")
