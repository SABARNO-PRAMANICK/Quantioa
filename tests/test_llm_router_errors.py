"""
Tests for LLM Router error classification.

Tests: 429, 402, 401, timeout, 5xx, context window, unknown errors.
"""

from __future__ import annotations

import pytest

from quantioa.services.llm_router.errors import (
    ErrorCategory,
    classify_error,
    _extract_status_code,
    _extract_retry_after,
)


# ─── 429 Rate Limit ───────────────────────────────────────────────────────────


class TestRateLimitClassification:
    def test_429_status_code(self):
        exc = type("Err", (Exception,), {"status_code": 429})("rate limited")
        result = classify_error(exc)
        assert result.category == ErrorCategory.RATE_LIMITED
        assert result.retryable_on_other_route is True

    def test_rate_limit_in_message(self):
        exc = Exception("Rate Limit exceeded for this model")
        result = classify_error(exc)
        assert result.category == ErrorCategory.RATE_LIMITED

    def test_retry_after_extracted(self):
        exc = type("Err", (Exception,), {"status_code": 429})("retry-after: 30")
        result = classify_error(exc)
        assert result.retry_after == 30.0


# ─── 402 Insufficient Credits ─────────────────────────────────────────────────


class TestInsufficientCredits:
    def test_402_status_code(self):
        exc = type("Err", (Exception,), {"status_code": 402})("Insufficient credits")
        result = classify_error(exc)
        assert result.category == ErrorCategory.INSUFFICIENT_CREDITS
        assert result.retryable_on_other_route is True

    def test_credits_in_message(self):
        exc = Exception("You have insufficient credit balance")
        result = classify_error(exc)
        assert result.category == ErrorCategory.INSUFFICIENT_CREDITS


# ─── 401 Auth Error ───────────────────────────────────────────────────────────


class TestAuthError:
    def test_401_status_code(self):
        exc = type("Err", (Exception,), {"status_code": 401})("Unauthorized")
        result = classify_error(exc)
        assert result.category == ErrorCategory.AUTH_ERROR
        assert result.retryable_on_other_route is True

    def test_invalid_key_message(self):
        exc = Exception("Invalid key provided")
        result = classify_error(exc)
        assert result.category == ErrorCategory.AUTH_ERROR


# ─── Context Window ───────────────────────────────────────────────────────────


class TestContextWindow:
    def test_context_window_exceeded(self):
        exc = Exception("This model's maximum context window is 128000 tokens")
        result = classify_error(exc)
        assert result.category == ErrorCategory.CONTEXT_WINDOW
        assert result.retryable_on_other_route is False

    def test_context_length_exceeded(self):
        exc = Exception("Context length exceeded")
        result = classify_error(exc)
        assert result.category == ErrorCategory.CONTEXT_WINDOW


# ─── Timeout ──────────────────────────────────────────────────────────────────


class TestTimeout:
    def test_timeout_message(self):
        exc = Exception("Request timed out after 12.0s")
        result = classify_error(exc)
        assert result.category == ErrorCategory.TIMEOUT
        assert result.retryable_on_other_route is True

    def test_timed_out_message(self):
        exc = Exception("Connection timed out")
        result = classify_error(exc)
        assert result.category == ErrorCategory.TIMEOUT


# ─── 5xx Server Error ─────────────────────────────────────────────────────────


class TestServerError:
    def test_500_status_code(self):
        exc = type("Err", (Exception,), {"status_code": 500})("Internal Server Error")
        result = classify_error(exc)
        assert result.category == ErrorCategory.SERVER_ERROR
        assert result.retryable_on_other_route is True

    def test_502_status_code(self):
        exc = type("Err", (Exception,), {"status_code": 502})("Bad Gateway")
        result = classify_error(exc)
        assert result.category == ErrorCategory.SERVER_ERROR


# ─── Unknown ──────────────────────────────────────────────────────────────────


class TestUnknown:
    def test_unknown_error(self):
        exc = Exception("Something completely unexpected")
        result = classify_error(exc)
        assert result.category == ErrorCategory.UNKNOWN
        assert result.retryable_on_other_route is True


# ─── Status Code Extraction ──────────────────────────────────────────────────


class TestStatusCodeExtraction:
    def test_from_attribute(self):
        exc = type("Err", (Exception,), {"status_code": 429})("err")
        assert _extract_status_code(exc) == 429

    def test_from_string(self):
        exc = Exception("status_code=503")
        assert _extract_status_code(exc) == 503

    def test_none_when_missing(self):
        exc = Exception("no status code here")
        assert _extract_status_code(exc) is None


# ─── Retry-After Extraction ──────────────────────────────────────────────────


class TestRetryAfterExtraction:
    def test_from_string(self):
        exc = Exception("retry-after: 60")
        assert _extract_retry_after(exc) == 60.0

    def test_none_when_missing(self):
        exc = Exception("no retry info")
        assert _extract_retry_after(exc) is None
