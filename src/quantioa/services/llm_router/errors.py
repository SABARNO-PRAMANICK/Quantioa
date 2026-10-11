"""
Error classifier for LLM provider responses.

Classifies provider errors into actionable categories:
- 429  → rate limited, apply cooldown
- 402  → insufficient credits (OpenRouter), mark exhausted
- 401  → invalid key, mark disabled
- 5xx  → server error, short cooldown
- timeout → short cooldown
- context_window → not retryable on any route
"""

from __future__ import annotations

import re
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


class ErrorCategory(str, Enum):
    """Classification of provider error types."""

    RATE_LIMITED = "rate_limited"          # 429 — cooldown + try next route
    INSUFFICIENT_CREDITS = "insufficient_credits"  # 402 — mark exhausted
    AUTH_ERROR = "auth_error"             # 401/403 — mark disabled
    SERVER_ERROR = "server_error"         # 5xx — short cooldown + try next
    SERVICE_UNAVAILABLE = "service_unavailable"  # 503 — upstream model down, back off model without key rotation
    TIMEOUT = "timeout"                   # timeout — short cooldown + try next
    CONTEXT_WINDOW = "context_window"     # not retryable on any route
    UNKNOWN = "unknown"                   # unexpected — short cooldown + try next


@dataclass
class ClassifiedError:
    """Result of classifying an LLM provider error."""

    category: ErrorCategory
    retry_after: float | None = None      # from Retry-After header (seconds)
    message: str = ""
    status_code: int | None = None
    retryable_on_other_route: bool = True  # whether to try another route


# Default cooldowns (seconds)
DEFAULT_429_COOLDOWN = 15.0
DEFAULT_5XX_COOLDOWN = 10.0
DEFAULT_TIMEOUT_COOLDOWN = 5.0
DEFAULT_JITTER_MAX = 5.0


def classify_error(exc: Exception) -> ClassifiedError:
    """Classify an exception from a LiteLLM provider call.

    Extracts status codes and Retry-After from known exception types,
    then maps to an ErrorCategory that drives routing decisions.
    """
    exc_str = str(exc).lower()
    status_code = _extract_status_code(exc)
    retry_after = _extract_retry_after(exc)

    # ── 429 Rate Limited ──────────────────────────────────────────────────
    if status_code == 429 or ("rate" in exc_str and "limit" in exc_str):
        return ClassifiedError(
            category=ErrorCategory.RATE_LIMITED,
            retry_after=retry_after,
            message=str(exc),
            status_code=429,
            retryable_on_other_route=True,
        )

    # ── 402 Insufficient Credits (OpenRouter) ─────────────────────────────
    if status_code == 402 or ("insufficient" in exc_str and "credit" in exc_str):
        return ClassifiedError(
            category=ErrorCategory.INSUFFICIENT_CREDITS,
            message=str(exc),
            status_code=402,
            retryable_on_other_route=True,
        )

    # ── 401 / 403 Auth Errors ─────────────────────────────────────────────
    if status_code in (401, 403) or ("invalid" in exc_str and "key" in exc_str):
        return ClassifiedError(
            category=ErrorCategory.AUTH_ERROR,
            message=str(exc),
            status_code=status_code or 401,
            retryable_on_other_route=True,
        )

    # ── Context Window Exceeded ───────────────────────────────────────────
    if "context" in exc_str and ("window" in exc_str or "length" in exc_str):
        return ClassifiedError(
            category=ErrorCategory.CONTEXT_WINDOW,
            message=str(exc),
            retryable_on_other_route=False,  # same payload will fail everywhere
        )

    # ── Timeout ───────────────────────────────────────────────────────────
    if "timeout" in exc_str or "timed out" in exc_str:
        return ClassifiedError(
            category=ErrorCategory.TIMEOUT,
            message=str(exc),
            retryable_on_other_route=True,
        )

    # ── 503 Service Unavailable (Upstream Model Outage) ───────────────────
    if status_code == 503 or ("service unavailable" in exc_str):
        return ClassifiedError(
            category=ErrorCategory.SERVICE_UNAVAILABLE,
            retry_after=retry_after,
            message=str(exc),
            status_code=503,
            retryable_on_other_route=False,  # Upstream model outage: do NOT rotate keys within same model
        )

    # ── 5xx Server Errors ─────────────────────────────────────────────────
    if status_code is not None and 500 <= status_code < 600:
        return ClassifiedError(
            category=ErrorCategory.SERVER_ERROR,
            message=str(exc),
            status_code=status_code,
            retryable_on_other_route=True,
        )

    # ── Unknown ───────────────────────────────────────────────────────────
    return ClassifiedError(
        category=ErrorCategory.UNKNOWN,
        message=str(exc),
        status_code=status_code,
        retryable_on_other_route=True,
    )


def _extract_status_code(exc: Exception) -> int | None:
    """Extract HTTP status code from various exception types."""
    # LiteLLM exceptions often have .status_code
    if hasattr(exc, "status_code"):
        try:
            return int(exc.status_code)  # type: ignore[arg-type]
        except (ValueError, TypeError):
            pass

    # httpx.HTTPStatusError
    if hasattr(exc, "response") and hasattr(exc.response, "status_code"):  # type: ignore[union-attr]
        try:
            return int(exc.response.status_code)  # type: ignore[union-attr]
        except (ValueError, TypeError):
            pass

    # Try to extract from string representation
    match = re.search(r"(?:status[_\s]*code|HTTP)\s*[=:]\s*(\d{3})", str(exc))
    if match:
        return int(match.group(1))

    return None


def _extract_retry_after(exc: Exception) -> float | None:
    """Extract Retry-After value from exception or its response headers."""
    # LiteLLM may attach response headers
    if hasattr(exc, "response") and hasattr(exc.response, "headers"):  # type: ignore[union-attr]
        headers = exc.response.headers  # type: ignore[union-attr]
        retry_after_val = headers.get("retry-after") or headers.get("Retry-After")
        if retry_after_val:
            try:
                return float(retry_after_val)
            except (ValueError, TypeError):
                pass

    # Try to extract from string
    match = re.search(r"retry[_\-\s]*after[:\s]*(\d+\.?\d*)", str(exc), re.IGNORECASE)
    if match:
        try:
            return float(match.group(1))
        except (ValueError, TypeError):
            pass

    return None
