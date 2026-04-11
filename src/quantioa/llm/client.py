"""
LLM client — LiteLLM proxy and OpenRouter gateway.

Uses litellm.Router to distribute load across fallback endpoints,
preventing API rate-limit exhaustion during high-volume backtests.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import litellm
from litellm import Router, RateLimitError, ContextWindowExceededError

from quantioa.config import settings

logger = logging.getLogger(__name__)

# Enforce globally for inference to strictly match provider capabilities.
litellm.drop_params = True 

# ─── Resilient Routing Configuration ──────────────────────────────────────────

# Define the distributed pool of endpoints
_model_cluster = [
    {
        "model_name": "alpha-generator-primary",
        "litellm_params": {
            "model": "openrouter/google/gemini-3.1-flash-lite-preview",
            "api_key": settings.openrouter_api_key,
        }
    },
    {
        "model_name": "alpha-generator-fallback-1",
        "litellm_params": {
            "model": "openrouter/arcee-ai/trinity-large-thinking",
            "api_key": settings.openrouter_api_key,
        }
    },
    {
        "model_name": "alpha-generator-fallback-2",
        "litellm_params": {
            "model": "gemini/gemini-3.1-flash-lite-preview",
            "api_key": settings.gemini_api_key,
        }
    },
    {
        "model_name": "alpha-generator-fallback-3",
        "litellm_params": {
            "model": "gemini/gemini-3-flash-preview",
            "api_key": settings.gemini_api_key,
        }
    },
    {
        "model_name": "alpha-generator-fallback-4",
        "litellm_params": {
            "model": "groq/openai/gpt-oss-120b",
            "api_key": settings.groq_api_key,
        }
    },
    {
        "model_name": "alpha-generator-fallback-5",
        "litellm_params": {
            "model": "groq/llama-3.3-70b-versatile",
            "api_key": settings.groq_api_key,
        }
    },
    {
        "model_name": "sentiment-primary",
        "litellm_params": {
            "model": f"openrouter/{settings.perplexity_model}",
            "api_key": settings.openrouter_api_key,
        }
    }
]

# Initialize global scalable Router
quant_router = Router(
    model_list=_model_cluster,
    fallbacks=[
        {"google/gemini-3.1-flash-lite-preview": [
            "alpha-generator-fallback-1", 
            "alpha-generator-fallback-2",
            "alpha-generator-fallback-3",
            "alpha-generator-fallback-4",
            "alpha-generator-fallback-5"
        ]}
    ],
    num_retries=3,
    retry_after=5,  # Exponential backoff base
    routing_strategy="simple-shuffle"
)

# Concurrency semaphore to avoid overwhelming TCP connections across the asyncio loop
_concurrency_limit = asyncio.Semaphore(50)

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
    extra_body = {}
    if enable_reasoning:
        extra_body["reasoning"] = {"enabled": True}

    target_model = model or "alpha-generator-primary"

    try:
        async with _concurrency_limit:
            response = await quant_router.acompletion(
                model=target_model,
                messages=messages,
                temperature=temperature,
                seed=4299,
                max_tokens=max_tokens,
                extra_body=extra_body if extra_body else None,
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


async def swarm_inference(
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    max_retries: int = 3, # Handled natively by Router now, but kept for signature compatibility
    temperature: float = 0.0,
    max_tokens: int = 512,
) -> dict:
    """Single-shot LLM inference optimised for the swarm worker pool.

    Uses litellm.Router to handle fallback and limits natively.
    """
    target_model = model or "alpha-generator-primary"
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    try:
        async with _concurrency_limit:
            response = await quant_router.acompletion(
                model=target_model,
                messages=messages,
                temperature=temperature,
                seed=4299,
                max_tokens=max_tokens,
                response_format={"type": "json_object"} if "json" in system_prompt.lower() else None,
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
