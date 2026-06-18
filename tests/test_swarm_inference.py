"""
Tests for Phase 8: swarm_inference() retry logic and error handling.
All OpenRouter API calls are mocked — no real network requests.
"""
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from quantioa.llm.client import swarm_inference, quant_router


def _mock_response(content: str = "ok", prompt_tokens: int = 100, completion_tokens: int = 50):
    """Build a mock chat completion response."""
    message = MagicMock()
    message.content = content

    usage = MagicMock()
    usage.prompt_tokens = prompt_tokens
    usage.completion_tokens = completion_tokens

    choice = MagicMock()
    choice.message = message

    response = MagicMock()
    response.choices = [choice]
    response.usage = usage
    return response


class TestSwarmInferenceHappyPath:
    @pytest.mark.asyncio
    async def test_successful_call_returns_content_and_usage(self):
        resp = _mock_response("hello world")
        with patch.object(quant_router, "acompletion", new_callable=AsyncMock, return_value=resp) as mock_acompletion:
            result = await swarm_inference(
                system_prompt="sys", user_prompt="user"
            )

        assert result["content"] == "hello world"
        assert result["usage"]["prompt_tokens"] == 100
        assert result["usage"]["completion_tokens"] == 50

    @pytest.mark.asyncio
    async def test_usage_empty_when_none(self):
        resp = _mock_response("ok")
        resp.usage = None
        with patch.object(quant_router, "acompletion", new_callable=AsyncMock, return_value=resp) as mock_acompletion:
            result = await swarm_inference(system_prompt="s", user_prompt="u")

        assert result["usage"] == {}

    @pytest.mark.asyncio
    async def test_empty_content_returns_empty_string(self):
        resp = _mock_response("ok")
        resp.choices[0].message.content = None
        with patch.object(quant_router, "acompletion", new_callable=AsyncMock, return_value=resp) as mock_acompletion:
            result = await swarm_inference(system_prompt="s", user_prompt="u")

        assert result["content"] == ""

    @pytest.mark.asyncio
    async def test_custom_model_passed_to_create(self):
        resp = _mock_response()
        with patch.object(quant_router, "acompletion", new_callable=AsyncMock, return_value=resp) as mock_acompletion:
            await swarm_inference(
                system_prompt="s", user_prompt="u", model="custom/test-model"
            )

        mock_acompletion.assert_called_once()
        assert mock_acompletion.call_args[1]["model"] == "custom/test-model"


class TestSwarmInferenceRetry:
    @pytest.mark.asyncio
    async def test_exhausted_retries_raises_runtime_error(self):
        rate_limit_error = Exception("rate limit exceeded")
        with patch.object(quant_router, "acompletion", new_callable=AsyncMock, side_effect=rate_limit_error) as mock_acompletion:
            with pytest.raises(RuntimeError, match="exhausted retries"):
                await swarm_inference(
                    system_prompt="s", user_prompt="u", max_retries=3
                )

    @pytest.mark.asyncio
    async def test_non_rate_limit_error_raises_immediately(self):
        """Non-429 errors should also raise RuntimeError wrapping the exception."""
        error = ValueError("bad input")
        with patch.object(quant_router, "acompletion", new_callable=AsyncMock, side_effect=error) as mock_acompletion:
            with pytest.raises(RuntimeError, match="bad input"):
                await swarm_inference(system_prompt="s", user_prompt="u")

        mock_acompletion.assert_called_once()
