"""
Tests for Phase 8: swarm_inference() — rewritten for LLM Router compatibility.

Tests both router HTTP mode and fallback direct LiteLLM mode.
All API calls are mocked — no real network requests.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from quantioa.llm.client import swarm_inference, _router_available
from quantioa.llm import client as llm_client


def _mock_http_response(status_code=200, json_data=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data or {}
    resp.text = "{}"
    resp.raise_for_status = MagicMock()
    if status_code >= 400:
        import httpx
        resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            "error", request=MagicMock(), response=resp
        )
    return resp


class TestSwarmInferenceRouterMode:
    @pytest.mark.asyncio
    async def test_successful_call_returns_content_and_usage(self, monkeypatch):
        monkeypatch.setattr(llm_client, "_router_available", lambda: True)
        mock_client = AsyncMock()
        mock_resp = _mock_http_response(200, {
            "content": "hello world",
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            "route_id": "gemini-01",
        })
        mock_client.post = AsyncMock(return_value=mock_resp)
        monkeypatch.setattr(llm_client, "_get_http_client", lambda: mock_client)

        result = await swarm_inference(system_prompt="sys", user_prompt="user")
        assert result["content"] == "hello world"
        assert result["usage"]["prompt_tokens"] == 100
        assert result["usage"]["completion_tokens"] == 50

    @pytest.mark.asyncio
    async def test_empty_content_returns_empty_string(self, monkeypatch):
        monkeypatch.setattr(llm_client, "_router_available", lambda: True)
        mock_client = AsyncMock()
        mock_resp = _mock_http_response(200, {
            "content": "",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        })
        mock_client.post = AsyncMock(return_value=mock_resp)
        monkeypatch.setattr(llm_client, "_get_http_client", lambda: mock_client)

        result = await swarm_inference(system_prompt="s", user_prompt="u")
        assert result["content"] == ""


class TestSwarmInferenceFallbackMode:
    @pytest.mark.asyncio
    async def test_successful_fallback_call(self, monkeypatch):
        monkeypatch.setattr(llm_client, "_router_available", lambda: False)
        mock_router = MagicMock()
        message = MagicMock()
        message.content = "fallback ok"
        usage = MagicMock()
        usage.prompt_tokens = 100
        usage.completion_tokens = 50
        response = MagicMock()
        response.choices = [MagicMock(message=message)]
        response.usage = usage
        mock_router.acompletion = AsyncMock(return_value=response)
        monkeypatch.setattr(llm_client, "_get_fallback_router", lambda: mock_router)

        result = await swarm_inference(system_prompt="sys", user_prompt="user")
        assert result["content"] == "fallback ok"
        assert result["usage"]["prompt_tokens"] == 100

    @pytest.mark.asyncio
    async def test_fallback_error_raises_runtime_error(self, monkeypatch):
        monkeypatch.setattr(llm_client, "_router_available", lambda: False)
        mock_router = MagicMock()
        mock_router.acompletion = AsyncMock(side_effect=Exception("rate limit exceeded"))
        monkeypatch.setattr(llm_client, "_get_fallback_router", lambda: mock_router)

        with pytest.raises(RuntimeError, match="exhausted retries"):
            await swarm_inference(system_prompt="s", user_prompt="u", max_retries=3)


class TestSwarmInferenceRouterError:
    @pytest.mark.asyncio
    async def test_503_all_routes_exhausted(self, monkeypatch):
        monkeypatch.setattr(llm_client, "_router_available", lambda: True)
        mock_client = AsyncMock()
        mock_resp = _mock_http_response(503, {"error": "All routes exhausted"})
        mock_client.post = AsyncMock(return_value=mock_resp)
        monkeypatch.setattr(llm_client, "_get_http_client", lambda: mock_client)

        with pytest.raises(RuntimeError, match="exhausted retries"):
            await swarm_inference(system_prompt="s", user_prompt="u")

    @pytest.mark.asyncio
    async def test_custom_model_passed_to_router(self, monkeypatch):
        monkeypatch.setattr(llm_client, "_router_available", lambda: True)
        mock_client = AsyncMock()
        mock_resp = _mock_http_response(200, {"content": "ok", "usage": {}})
        mock_client.post = AsyncMock(return_value=mock_resp)
        monkeypatch.setattr(llm_client, "_get_http_client", lambda: mock_client)

        await swarm_inference(
            system_prompt="s", user_prompt="u", model="custom/test-model"
        )
        call_args = mock_client.post.call_args
        payload = call_args[1]["json"] if "json" in call_args[1] else call_args[0][1]
        assert payload["model"] == "custom/test-model"
