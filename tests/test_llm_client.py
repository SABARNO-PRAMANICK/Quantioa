"""Unit tests for quantioa.llm.client."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from quantioa.llm import client as llm_client


@pytest.mark.asyncio
async def test_swarm_inference_uses_openrouter_client(monkeypatch):
    class FakeCompletions:
        async def create(self, **kwargs):
            assert kwargs["model"]
            assert kwargs["messages"][0]["role"] == "system"
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
            )

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=FakeCompletions())
    )
    monkeypatch.setattr(llm_client, "get_openrouter_client", lambda: fake_client)

    result = await llm_client.swarm_inference(
        system_prompt="system",
        user_prompt="user",
    )

    assert result["content"] == "ok"
    assert result["usage"]["prompt_tokens"] == 10
    assert result["usage"]["completion_tokens"] == 5
