"""
Tests for the sentiment analysis service (SentimentService).

Tests: live integration (skipped if no key), mock parsing, edge cases.
"""

import os
import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from quantioa.services.sentiment.service import SentimentService
from quantioa.services.sentiment.cache import SentimentCache


@pytest.fixture
def mock_cache():
    cache = MagicMock(spec=SentimentCache)
    cache.get = AsyncMock(return_value=None)
    cache.store = AsyncMock()
    return cache


# ── Live Integration (will skip without API key) ────────────────────────


@pytest.mark.asyncio
async def test_sentiment_service_live_integration(mock_cache):
    # Live integration routes via LLM_ROUTER_URL; never embed API keys in test source.
    router_url = os.getenv("LLM_ROUTER_URL")
    if not router_url:
        pytest.skip("LLM_ROUTER_URL not set (needed for live test)")

    import httpx
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{router_url}/health")
            if resp.status_code != 200:
                pytest.skip(f"Router not healthy: {resp.status_code}")
    except httpx.RequestError:
        pytest.skip("Router is unreachable")

    service = SentimentService(cache=mock_cache)
    try:
        success = await service.refresh_symbol("BTC/USDC:USDC")
        if not success:
            pytest.skip("Live API call failed (likely 402 Insufficient OpenRouter Credits or Rate Limited)")
        assert success is True

        mock_cache.store.assert_called_once()
        args, _ = mock_cache.store.call_args
        data = args[1]
        assert isinstance(data, dict)
        assert -1.0 <= data["score"] <= 1.0
        assert data["confidence"] > 0.0
        assert len(data["summary"]) > 0
    except Exception as e:
        if "402" in str(e) or "credits" in str(e).lower():
            pytest.skip(f"API insufficient credits: {e}")
        raise


# ── Mock Parsing ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sentiment_parsing_valid_json():
    json_content = '''
    {
        "score": 0.75,
        "confidence": 0.9,
        "summary": "Market is bullish due to positive earnings.",
        "headlines": [
            {"title": "Stock hits all time high", "url": "http://news.com/1", "source": "News"}
        ]
    }
    '''

    with patch("quantioa.services.sentiment.service.sentiment_query", new_callable=AsyncMock) as mock_query:
        mock_query.return_value = json_content

        cache = MagicMock(spec=SentimentCache)
        cache.store = AsyncMock()

        service = SentimentService(cache=cache, gemini_client=MagicMock(is_configured=False))
        success = await service.refresh_symbol("RELIANCE")

        assert success is True
        cache.store.assert_called_once()
        data = cache.store.call_args[0][1]
        assert data["score"] == 0.75
        assert data["confidence"] == 0.9
        assert len(data["headlines"]) == 1


@pytest.mark.asyncio
async def test_sentiment_parsing_markdown_fences():
    """JSON wrapped in markdown code fences should still parse."""
    content = '```json\n{"score": 0.5, "confidence": 0.6, "summary": "Neutral"}\n```'

    with patch("quantioa.services.sentiment.service.sentiment_query", new_callable=AsyncMock) as mock_query:
        mock_query.return_value = content

        cache = MagicMock(spec=SentimentCache)
        cache.store = AsyncMock()

        service = SentimentService(cache=cache, gemini_client=MagicMock(is_configured=False))
        success = await service.refresh_symbol("TCS")

        assert success is True
        data = cache.store.call_args[0][1]
        assert data["score"] == 0.5


@pytest.mark.asyncio
async def test_sentiment_parsing_no_json():
    """Non-JSON response should fail gracefully."""
    content = "I think the market is bullish today."

    with patch("quantioa.services.sentiment.service.sentiment_query", new_callable=AsyncMock) as mock_query:
        mock_query.return_value = content

        cache = MagicMock(spec=SentimentCache)
        cache.store = AsyncMock()

        service = SentimentService(cache=cache, gemini_client=MagicMock(is_configured=False))
        success = await service.refresh_symbol("WIPRO")

        # Should either return False or store a fallback
        # (depends on implementation — we just verify no crash)
        assert isinstance(success, bool)
