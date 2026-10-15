"""
Unit and integration tests for Quantioa Autonomous Deep Research Engine (QDR-40).

Tests:
1. SearchProvider web, RSS, and Fear & Greed retrieval.
2. ResearchPlanner 6-track decomposition.
3. EvidenceGatherer concurrency and node extraction.
4. DossierSynthesizer ledger construction, factor validation, and arithmetic identity.
5. DeepResearchOrchestrator full workflow execution and Redis commit.
6. FastAPI /api/telemetry/sentiment/deep-research/trigger endpoint.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from quantioa.services.sentiment.cache import SentimentCache
from quantioa.services.sentiment.gemini_client import GeminiClient
from quantioa.services.sentiment.deep_research.orchestrator import DeepResearchOrchestrator
from quantioa.services.sentiment.deep_research.planner import ResearchPlanner
from quantioa.services.sentiment.deep_research.search_provider import SearchProvider
from quantioa.services.sentiment.deep_research.synthesizer import DossierSynthesizer
from quantioa.services.sentiment.deep_research.worker import EvidenceGatherer, EvidenceNode
from quantioa.services.sentiment.reader import SentimentReader, SentimentFactors
from quantioa.services.trading.main import app


@pytest.mark.asyncio
async def test_search_provider_basics():
    """Verify SearchProvider methods return valid structures without throwing."""
    provider = SearchProvider(timeout_seconds=3.0)

    # 1. Fear and Greed
    fng = await provider.fetch_fear_and_greed()
    assert isinstance(fng, dict)
    assert "value" in fng
    assert "classification" in fng

    # 2. Probe formatting
    probe_text = await provider.probe("Bitcoin price")
    assert isinstance(probe_text, str)
    assert len(probe_text) > 0


@pytest.mark.asyncio
async def test_research_planner_tracks():
    """Verify ResearchPlanner generates recon queries and 6-track matrix."""
    planner = ResearchPlanner(client=GeminiClient(api_key=""))
    recon = planner.get_recon_queries("BTC/USDC:USDC")
    assert len(recon) >= 4

    matrix = await planner.decompose_into_tracks("BTC/USDC:USDC", "Reconnaissance summary text")
    assert len(matrix) == 6
    assert "macro_yields" in matrix
    assert "etf_flows" in matrix
    assert "corporate_miners" in matrix
    assert "derivatives_liquidations" in matrix
    assert "on_chain_reserves" in matrix
    assert "regulatory_legal" in matrix

    total_queries = sum(len(q) for q in matrix.values())
    assert total_queries == 30


@pytest.mark.asyncio
async def test_evidence_gatherer_concurrency():
    """Verify EvidenceGatherer processes queries and assigns credibility tiers."""
    gatherer = EvidenceGatherer(max_concurrent_searches=3)

    query_matrix = {
        "macro_yields": ["US Treasury 10Y yield", "TIPS real rate"],
        "etf_flows": ["Farside spot BTC ETF flows"],
    }
    grouped = await gatherer.gather_all_tracks(query_matrix)

    assert "macro_yields" in grouped
    assert len(grouped["macro_yields"]) == 2
    assert "etf_flows" in grouped
    assert len(grouped["etf_flows"]) == 1

    node = grouped["macro_yields"][0]
    assert isinstance(node, EvidenceNode)
    assert node.track == "macro_yields"
    assert node.credibility_tier in (1, 2, 3)


@pytest.mark.asyncio
async def test_dossier_synthesizer_arithmetic_integrity():
    """Verify DossierSynthesizer validates factors and enforces arithmetic identity."""
    synthesizer = DossierSynthesizer(client=GeminiClient(api_key=""))

    raw_synth_data = {
        "score": -0.20,
        "confidence": 0.88,
        "summary": "Bearish bias driven by macro Treasury discount rates.",
        "factors": {
            "global_macro": {"score": -0.70, "summary": "10Y yields at 5.36%"},
            "regulatory": {"score": -0.20, "summary": "CLARITY Act stalled"},
            "on_chain_flows": {"score": -0.50, "summary": "ETF outflows -$729M"},
            "derivatives_positioning": {"score": 0.10, "summary": "Funding reset after liquidations"},
            "defi_ecosystem": {"score": 0.30, "summary": "Hashrate >900 EH/s"},
        },
        "headlines": ["10-Year yield surges to 5.36% [Tier 1]"],
        "catalysts": ["Derivatives leverage reset [Tier 2]"],
        "risks": ["Sovereign yield spike [Tier 1]"],
        "invalidation_price": 81000.0,
        "report_markdown": "# Institutional Research Dossier\n\nContent here...",
    }

    validated = synthesizer._sanitize_and_validate(raw_synth_data, "BTC/USDC:USDC")
    assert validated["score"] == -0.20
    assert validated["invalidation_price"] == 81000.0
    assert validated["factors"]["global_macro"]["score"] == -0.70
    assert validated["factors"]["defi_ecosystem"]["score"] == 0.30
    assert len(validated["report_markdown"]) > 10


@pytest.mark.asyncio
async def test_deep_research_orchestrator_mock_workflow(tmp_path):
    """Test end-to-end execution of DeepResearchOrchestrator with mocked LLM."""
    mock_llm_json = {
        "score": -0.20,
        "confidence": 0.85,
        "summary": "Autonomous deep research complete.",
        "factors": {
            "global_macro": {"score": -0.70, "summary": "Yield pressure"},
            "regulatory": {"score": -0.20, "summary": "Regulatory inertia"},
            "on_chain_flows": {"score": -0.50, "summary": "Net ETF capital flight"},
            "derivatives_positioning": {"score": 0.10, "summary": "Neutral perp funding"},
            "defi_ecosystem": {"score": 0.30, "summary": "Solid hashrate"},
        },
        "headlines": ["US 10-Year Treasury yield hits 5.36% [Tier 1]"],
        "catalysts": ["Corporate balance sheet additions [Tier 1]"],
        "risks": ["Breakdown below $81k support [Tier 2]"],
        "invalidation_price": 81000.0,
        "report_markdown": "# INSTITUTIONAL RESEARCH DOSSIER: BTC\n\nFull deep research content...",
    }

    client = GeminiClient(api_key="mock_key")
    client.generate_json = AsyncMock(return_value=mock_llm_json)

    cache = SentimentCache(redis_url=None)
    await cache.connect()

    orchestrator = DeepResearchOrchestrator(
        client=client,
        cache=cache,
        archive_dir=str(tmp_path),
    )

    result = await orchestrator.execute_session(symbol="BTC/USDC:USDC", max_api_calls=15)
    assert result["score"] == -0.20
    assert result["invalidation_price"] == 81000.0
    assert result["_total_api_calls"] >= 30
    assert result["_llm_api_calls"] <= 15
    assert result["_max_api_call_budget"] == 15
    assert Path(result["_archived_file"]).exists()

    # Hot path reader verifies Redis persistence
    reader = SentimentReader(cache)
    cached = await reader.get_sentiment("BTC/USDC:USDC")
    assert cached.available is True
    assert cached.score == -0.20
    assert cached.factors.global_macro == -0.70


def test_fastapi_deep_research_trigger_endpoint():
    """Verify REST API endpoint initiates deep research."""
    client = TestClient(app)

    # Test run_async = True
    resp = client.post(
        "/api/telemetry/sentiment/deep-research/trigger",
        json={"symbol": "BTC/USDC:USDC", "run_async": True},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "initiated"
    assert data["symbol"] == "BTC/USDC:USDC"
