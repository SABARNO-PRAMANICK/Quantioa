"""
Pydantic request/response models for the LLM Router service.

Defines contracts for:
- Internal LLM endpoints (chat, swarm, sentiment)
- Admin endpoints (route status, health)
- Error responses with retry-after semantics
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# ─── Enums ─────────────────────────────────────────────────────────────────────


class RouteState(str, Enum):
    """Operational state of a deployment route."""

    READY = "ready"
    COOLING_DOWN = "cooling_down"
    EXHAUSTED = "exhausted"          # 402 insufficient credits
    DISABLED = "disabled"            # 401 / invalid key / admin-disabled


# ─── Request Models ────────────────────────────────────────────────────────────


class ChatRequest(BaseModel):
    """Request body for /internal/llm/chat-with-reasoning."""

    messages: list[dict[str, Any]]
    model: str | None = Field(None, description="Alias like 'alpha-generator' or 'worker'")
    temperature: float = 0.0
    max_tokens: int = 4096
    enable_reasoning: bool = True
    seed: int | None = 4299
    extra_body: dict[str, Any] | None = None
    timeout: float = 12.0


class SwarmInferenceRequest(BaseModel):
    """Request body for /internal/llm/swarm-inference."""

    system_prompt: str
    user_prompt: str
    model: str | None = None
    temperature: float = 0.0
    max_tokens: int = 512
    response_format: dict[str, str] | None = None
    seed: int | None = 4299
    timeout: float = 12.0


class SentimentQueryRequest(BaseModel):
    """Request body for /internal/llm/sentiment-query."""

    prompt: str
    system_prompt: str = ""
    timeout: float = 12.0


class OpenAIChatRequest(BaseModel):
    """OpenAI-compatible /v1/chat/completions request (subset)."""

    model: str
    messages: list[dict[str, Any]]
    temperature: float | None = 0.0
    max_tokens: int | None = 4096
    seed: int | None = None
    extra_body: dict[str, Any] | None = None
    response_format: dict[str, str] | None = None


# ─── Response Models ───────────────────────────────────────────────────────────


class UsageInfo(BaseModel):
    """Token usage from an LLM response."""

    prompt_tokens: int = 0
    completion_tokens: int = 0


class ChatResponse(BaseModel):
    """Response body from chat endpoints."""

    content: str = ""
    reasoning_details: Any | None = None
    model: str = ""
    usage: UsageInfo = Field(default_factory=UsageInfo)
    route_id: str = ""


class SwarmInferenceResponse(BaseModel):
    """Response body from swarm-inference endpoint."""

    content: str = ""
    usage: UsageInfo = Field(default_factory=UsageInfo)
    route_id: str = ""


class SentimentQueryResponse(BaseModel):
    """Response body from sentiment-query endpoint."""

    content: str = ""
    route_id: str = ""


class OpenAIChatResponse(BaseModel):
    """Simplified OpenAI-compatible response."""

    id: str = ""
    object: str = "chat.completion"
    model: str = ""
    choices: list[dict[str, Any]] = []
    usage: UsageInfo = Field(default_factory=UsageInfo)


# ─── Error Response ────────────────────────────────────────────────────────────


class RouterErrorResponse(BaseModel):
    """Error response with retry-after semantics for 503."""

    error: str
    retry_after_seconds: float | None = None
    attempted_routes: list[str] = []
    detail: str = ""


# ─── Admin Models ──────────────────────────────────────────────────────────────


class RouteStatus(BaseModel):
    """Status of a single deployment route."""

    route_id: str
    provider: str
    model: str
    alias_group: str
    state: RouteState
    priority: int
    max_concurrency: int
    in_flight: int = 0
    cooldown_until: float | None = None
    quota_scope: str = ""
    last_error: str | None = None
    enabled: bool = True


class HealthResponse(BaseModel):
    """Health check response."""

    status: str = "healthy"
    service: str = "llm-router"
    redis_connected: bool = False
    total_routes: int = 0
    ready_routes: int = 0
    cooling_routes: int = 0
    exhausted_routes: int = 0
    disabled_routes: int = 0
