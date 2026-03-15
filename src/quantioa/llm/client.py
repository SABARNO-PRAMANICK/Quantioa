"""
LLM client — OpenAI SDK wrapper for OpenRouter.

Uses the openai SDK with base_url pointed at OpenRouter.
Supports reasoning mode with chain-of-thought continuation for compatible models.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from openai import AsyncOpenAI

from quantioa.config import settings

logger = logging.getLogger(__name__)


def get_openrouter_client() -> AsyncOpenAI:
    """Create an async OpenAI client pointed at OpenRouter."""
    return AsyncOpenAI(
        base_url=settings.openrouter_base_url,
        api_key=settings.openrouter_api_key,
    )


async def chat_with_reasoning(
    messages: list[dict[str, Any]],
    model: str | None = None,
    temperature: float = 0.7,
    max_tokens: int = 4096,
    enable_reasoning: bool = True,
) -> dict[str, Any]:
    """Call the configured AI model with reasoning enabled.

    Supports multi-turn reasoning continuation by preserving
    `reasoning_details` in the assistant message.

    Args:
        messages: Chat messages (user/assistant/system).
        model: Override default model.
        temperature: Sampling temperature.
        max_tokens: Max output tokens.
        enable_reasoning: Whether to enable chain-of-thought reasoning.

    Returns:
        Dict with 'content', 'reasoning_details', and full 'message'.
    """
    client = get_openrouter_client()
    model = model or settings.ai_model

    extra_body = {}
    if enable_reasoning:
        extra_body["reasoning"] = {"enabled": True}

    try:
        response = await client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            extra_body=extra_body if extra_body else None,
        )

        msg = response.choices[0].message

        return {
            "content": msg.content or "",
            "reasoning_details": getattr(msg, "reasoning_details", None),
            "message": msg,
            "model": model,
            "usage": {
                "prompt_tokens": response.usage.prompt_tokens if response.usage else 0,
                "completion_tokens": response.usage.completion_tokens if response.usage else 0,
            },
        }
    except Exception as e:
        logger.error("LLM call failed (model=%s): %s", model, e)
        raise


async def chat_simple(
    prompt: str,
    system_prompt: str = "",
    model: str | None = None,
    temperature: float = 0.7,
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
    """Continue a reasoning chain by preserving reasoning_details.

    This is a reasoning-mode feature where the model can
    continue reasoning from where it left off.

    Args:
        initial_messages: Original conversation messages.
        followup: New user message to continue with.
        previous_response: The dict returned from a prior chat_with_reasoning call.
        model: Override model.

    Returns:
        New response dict with continued reasoning.
    """
    messages = list(initial_messages)

    # Preserve the assistant message with reasoning_details
    messages.append({
        "role": "assistant",
        "content": previous_response["content"],
        "reasoning_details": previous_response.get("reasoning_details"),
    })

    # Add the followup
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
        model=settings.perplexity_model,
        enable_reasoning=False,
        temperature=0.3,
    )
    return result["content"]


async def swarm_inference(
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    max_retries: int = 3,
    temperature: float = 0.3,
    max_tokens: int = 512,
) -> dict:
    """Single-shot LLM inference optimised for the swarm worker pool.

    Unlike ``chat_with_reasoning``, this function:
    - Sends exactly one request (no continuation or reasoning steps)
    - Uses a fixed temperature=0.3 for deterministic, consistent outputs
    - Implements exponential backoff for rate-limit (HTTP 429) errors
    - Returns JSON-parseable content dicts for direct proposal parsing

    Used by both swarm workers (execute_deep_dive) and the PM evaluator
    (PortfolioManager.evaluate_proposal).

    Args:
        system_prompt: System prompt defining the agent's persona/constraints.
        user_prompt: User prompt containing market context and task.
        model: Override model string. Defaults to ``settings.worker_model``.
        max_retries: Number of retry attempts on rate-limit errors.
        temperature: Sampling temperature (0.3 = focused, near-deterministic).
        max_tokens: Maximum output tokens (512 is sufficient for JSON proposals).

    Returns:
        Dict with keys:
            content (str): The raw model response text.
            usage (dict): Token usage — prompt_tokens, completion_tokens.

    Raises:
        RuntimeError: If all retries are exhausted.
    """
    client = get_openrouter_client()
    _model = model or settings.worker_model
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    last_exc: Exception | None = None
    for attempt in range(max_retries):
        try:
            response = await client.chat.completions.create(
                model=_model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            content = response.choices[0].message.content or ""
            usage = {}
            if response.usage:
                usage = {
                    "prompt_tokens": response.usage.prompt_tokens,
                    "completion_tokens": response.usage.completion_tokens,
                }
            return {"content": content, "usage": usage}

        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            error_str = str(exc)
            if "429" in error_str or "rate limit" in error_str.lower():
                wait = 2 ** (attempt + 1)  # 2s, 4s, 8s
                logger.warning(
                    "swarm_inference: rate limited (attempt %d/%d), retrying in %ds",
                    attempt + 1, max_retries, wait,
                )
                await asyncio.sleep(wait)
            else:
                # Non-rate-limit error — raise immediately
                raise

    raise RuntimeError(
        f"swarm_inference: exhausted {max_retries} retries. Last error: {last_exc}"
    )
