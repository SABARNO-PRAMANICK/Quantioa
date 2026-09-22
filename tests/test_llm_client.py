"""Unit tests for quantioa.llm.client — rewritten for LLM Router HTTP compatibility."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from quantioa.llm import client as llm_client


def _mock_http_response(status_code=200, json_data=None):
    """Build a mock httpx.Response."""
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


class TestRouterModeSwarmInference:
    @pytest.mark.asyncio
    async def test_swarm_via_router(self, monkeypatch):
        monkeypatch.setattr(llm_client, "_router_available", lambda: True)

        mock_client = AsyncMock()
        mock_resp = _mock_http_response(200, {
            "content": "hello world",
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            "route_id": "gemini-01",
        })
        mock_client.post = AsyncMock(return_value=mock_resp)
        monkeypatch.setattr(llm_client, "_get_http_client", lambda: mock_client)

        result = await llm_client.swarm_inference(
            system_prompt="system",
            user_prompt="user",
        )
        assert result["content"] == "hello world"
        assert result["usage"]["prompt_tokens"] == 100

    @pytest.mark.asyncio
    async def test_swarm_router_error_raises_runtime(self, monkeypatch):
        monkeypatch.setattr(llm_client, "_router_available", lambda: True)

        mock_client = AsyncMock()
        mock_resp = _mock_http_response(503, {"error": "All routes exhausted"})
        mock_client.post = AsyncMock(return_value=mock_resp)
        monkeypatch.setattr(llm_client, "_get_http_client", lambda: mock_client)

        with pytest.raises(RuntimeError, match="exhausted retries"):
            await llm_client.swarm_inference(
                system_prompt="s", user_prompt="u"
            )


class TestRouterModeChatWithReasoning:
    @pytest.mark.asyncio
    async def test_chat_via_router(self, monkeypatch):
        monkeypatch.setattr(llm_client, "_router_available", lambda: True)

        mock_client = AsyncMock()
        mock_resp = _mock_http_response(200, {
            "content": "analysis result",
            "reasoning_details": "thought process",
            "model": "gemini/test",
            "usage": {"prompt_tokens": 50, "completion_tokens": 25},
        })
        mock_client.post = AsyncMock(return_value=mock_resp)
        monkeypatch.setattr(llm_client, "_get_http_client", lambda: mock_client)

        result = await llm_client.chat_with_reasoning(
            messages=[{"role": "user", "content": "test"}],
        )
        assert result["content"] == "analysis result"
        assert result["reasoning_details"] == "thought process"


class TestFallbackMode:
    @pytest.mark.asyncio
    async def test_swarm_via_fallback(self, monkeypatch):
        monkeypatch.setattr(llm_client, "_router_available", lambda: False)

        # Mock the fallback router
        mock_router = MagicMock()
        mock_response = MagicMock()
        mock_response.choices = [MagicMock(message=MagicMock(content="fallback ok"))]
        mock_response.usage = MagicMock(prompt_tokens=10, completion_tokens=5)
        mock_router.acompletion = AsyncMock(return_value=mock_response)
        monkeypatch.setattr(llm_client, "_get_fallback_router", lambda: mock_router)

        result = await llm_client.swarm_inference(
            system_prompt="system", user_prompt="user"
        )
        assert result["content"] == "fallback ok"


class TestAliasMapping:
    def test_known_aliases(self):
        assert llm_client._resolve_alias("alpha-generator-primary") == "alpha-generator"
        assert llm_client._resolve_alias("sentiment-primary") == "sentiment"
        assert llm_client._resolve_alias(None) == "alpha-generator"

    def test_unknown_alias_passthrough(self):
        assert llm_client._resolve_alias("custom-model") == "custom-model"
