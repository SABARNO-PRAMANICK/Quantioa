"""
Thin LiteLLM adapter for the LLM Router.

Wraps litellm.acompletion with same-route retries disabled.
Handles provider-specific param filtering (e.g. stripping extra_body for Gemini).
"""

from __future__ import annotations

import logging
from typing import Any

import litellm

from quantioa.services.llm_router.manifest import Deployment

logger = logging.getLogger(__name__)

# Globally enforce dropping unsupported params
litellm.drop_params = True


async def call_provider(
    deployment: Deployment,
    messages: list[dict[str, Any]],
    temperature: float = 0.0,
    max_tokens: int = 4096,
    seed: int | None = 4299,
    extra_body: dict[str, Any] | None = None,
    response_format: dict[str, str] | None = None,
    timeout: float = 12.0,
) -> Any:
    """Call a provider through LiteLLM with no same-route retry.

    The router owns retry/fallback decisions. This function makes exactly
    one attempt and raises on failure.
    """
    # Resolve API key from env
    api_key = deployment.api_key
    if not api_key:
        raise ValueError(f"No API key for deployment {deployment.route_id} (env: {deployment.api_key_env})")

    # Provider-specific param filtering
    effective_extra_body = extra_body
    if deployment.provider == "gemini" or deployment.model.startswith("gemini/"):
        # Native Gemini API does not support OpenRouter-specific extra_body
        effective_extra_body = None

    if effective_extra_body and not deployment.capabilities.supports_extra_body:
        effective_extra_body = None

    # Build kwargs
    kwargs: dict[str, Any] = {
        "model": deployment.model,
        "messages": messages,
        "api_key": api_key,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "timeout": timeout,
        "num_retries": 0,  # No same-route retry — router handles fallback
    }

    if seed is not None:
        kwargs["seed"] = seed

    if effective_extra_body:
        kwargs["extra_body"] = effective_extra_body

    if response_format and deployment.capabilities.supports_json_mode:
        kwargs["response_format"] = response_format

    if deployment.capabilities.thinking_budget and deployment.capabilities.thinking_budget > 0:
        kwargs["thinking"] = {"type": "enabled", "budget_tokens": deployment.capabilities.thinking_budget}

    logger.debug(
        "Calling %s via %s (model=%s)",
        deployment.route_id,
        deployment.provider,
        deployment.model,
    )

    # Single attempt — no retry
    response = await litellm.acompletion(**kwargs)
    return response
