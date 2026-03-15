"""
Tests for Phase 8: swarm_inference() retry logic and error handling.
All OpenRouter API calls are mocked — no real network requests.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from quantioa.llm.client import swarm_inference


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


def _mock_client(side_effect=None, return_value=None):
    """Return a mock OpenAI client with an AsyncMock create method."""
    client = MagicMock()
    create = AsyncMock(side_effect=side_effect, return_value=return_value)
    client.chat.completions.create = create
    return client


class TestSwarmInferenceHappyPath:
    @pytest.mark.asyncio
    async def test_successful_call_returns_content_and_usage(self):
        mock = _mock_client(return_value=_mock_response("hello world"))

        with patch("quantioa.llm.client.get_openrouter_client", return_value=mock):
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
        mock = _mock_client(return_value=resp)

        with patch("quantioa.llm.client.get_openrouter_client", return_value=mock):
            result = await swarm_inference(system_prompt="s", user_prompt="u")

        assert result["usage"] == {}

    @pytest.mark.asyncio
    async def test_empty_content_returns_empty_string(self):
        resp = _mock_response("ok")
        resp.choices[0].message.content = None
        mock = _mock_client(return_value=resp)

        with patch("quantioa.llm.client.get_openrouter_client", return_value=mock):
            result = await swarm_inference(system_prompt="s", user_prompt="u")

        assert result["content"] == ""

    @pytest.mark.asyncio
    async def test_custom_model_passed_to_create(self):
        mock = _mock_client(return_value=_mock_response())

        with patch("quantioa.llm.client.get_openrouter_client", return_value=mock):
            await swarm_inference(
                system_prompt="s", user_prompt="u", model="custom/test-model"
            )

        call_kwargs = mock.chat.completions.create.call_args
        assert call_kwargs.kwargs["model"] == "custom/test-model"


class TestSwarmInferenceRetry:
    @pytest.mark.asyncio
    async def test_retry_on_429(self):
        """First 2 calls return 429, third succeeds."""
        rate_limit_error = Exception("HTTP 429 Too Many Requests")
        mock = _mock_client(
            side_effect=[rate_limit_error, rate_limit_error, _mock_response("recovered")]
        )

        with patch("quantioa.llm.client.get_openrouter_client", return_value=mock):
            # Patch asyncio.sleep globally — the inline `import asyncio as _asyncio`
            # in swarm_inference resolves to the real asyncio module, so we patch
            # the sleep function on the module itself.
            with patch("asyncio.sleep", new_callable=AsyncMock):
                result = await swarm_inference(
                    system_prompt="s", user_prompt="u", max_retries=3
                )

        assert result["content"] == "recovered"
        assert mock.chat.completions.create.call_count == 3

    @pytest.mark.asyncio
    async def test_exhausted_retries_raises_runtime_error(self):
        rate_limit_error = Exception("rate limit exceeded")
        mock = _mock_client(
            side_effect=[rate_limit_error, rate_limit_error, rate_limit_error]
        )

        with patch("quantioa.llm.client.get_openrouter_client", return_value=mock):
            with patch("asyncio.sleep", new_callable=AsyncMock):
                with pytest.raises(RuntimeError, match="exhausted 3 retries"):
                    await swarm_inference(
                        system_prompt="s", user_prompt="u", max_retries=3
                    )

    @pytest.mark.asyncio
    async def test_non_rate_limit_error_raises_immediately(self):
        """Non-429 errors should NOT be retried — raise immediately."""
        mock = _mock_client(side_effect=ValueError("bad input"))

        with patch("quantioa.llm.client.get_openrouter_client", return_value=mock):
            with pytest.raises(ValueError, match="bad input"):
                await swarm_inference(system_prompt="s", user_prompt="u")

        # Should have only tried once
        assert mock.chat.completions.create.call_count == 1
