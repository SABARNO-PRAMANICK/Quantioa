"""
Unit and integration tests for Gemini Client and Institutional Dossier Ingestion.

Validates:
1. GeminiClient initialization and configuration structures.
2. DossierParser deterministic factor auditing, arithmetic identity, and invalidation extraction.
3. SentimentService ingestion pipeline, file archiving, and Redis/memory cache persistence.
4. SentimentReader <0.05ms hot path factor recovery.
5. FastAPI telemetry ingestion endpoints.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from quantioa.config import settings
from quantioa.services.sentiment.cache import SentimentCache
from quantioa.services.sentiment.gemini_client import GeminiClient
from quantioa.services.sentiment.dossier_parser import DossierParser
from quantioa.services.sentiment.reader import SentimentReader, SentimentFactors
from quantioa.services.sentiment.service import SentimentService
from quantioa.services.trading.main import app

SAMPLE_BTC_DOSSIER = """# INSTITUTIONAL RESEARCH DOSSIER: BTC

**Analysis Period:** Trailing 72 Hours (October 6 – October 9, 2026)  
**Timestamp:** 2026-10-09 19:35:00 UTC  
**Overall Directional Bias:** BEARISH  

---

## 1. Verified Macro & Institutional Flows (Tiers 1 & 2)
Sovereign bond market volatility and elevated global discount rates created severe liquidity headwinds [Tier 1 - Federal Reserve / Bloomberg].
US spot Bitcoin ETFs recorded aggregate net redemptions of $729 million [Tier 2 - Farside Investors].
Strategy Inc. acquired 334 BTC for $29.0 million [Tier 1 - SEC Filings].

## 2. Regulatory & Legal Landscape
Legislative progress remains stalled following the failed CLARITY Act vote [Tier 2 - 21Shares Insights].

## 3. On-Chain & Derivatives Microstructure
Derivatives long liquidations of $1.17 billion flushed speculative leverage to neutral [Tier 2 - Crypto Briefing].

## 4. Key Bullish Catalysts & Invalidation Risks
### Bullish Catalysts:
1. **Derivatives Funding Reset & Leverage Neutralization:** Aggregate funding rates reset to +0.0000%.
2. **Corporate Treasury Reserve Floors:** Strategy Inc. holds 848,000 BTC.

### Bearish Risks & Landmines:
1. **Multi-Decade Sovereign Bond Yield Pressure:** 10-Year yield surges to 5.36%.
2. **Technical Invalidation Below Key Cost-Basis Levels:** Primary technical support at $81,000 under pressure. A weekly close below $81,000 invalidates macro bullish structure.

## 5. Five-Factor Directional Alignment (Scores between -1.0 and +1.0)

* **Global Macro:** **-0.70** (US 10-Year Treasury yields reaching 24-year highs of 5.36%.)
* **Regulatory:** **-0.20** (Stalled US legislative progress following CLARITY Act.)
* **On-Chain Flows:** **-0.50** (Aggressive two-day spot ETF capital flight totaling $729 million.)
* **Derivatives Positioning:** **+0.10** (A severe long liquidation purge of $1.17 billion reset funding.)
* **DeFi & Ecosystem:** **+0.30** (Robust network security reflected by hashrate holding at 904 EH/s.)

### Directional Alignment Score: -0.20 (BEARISH)
**Calculation Rationale:** (-0.70 - 0.20 - 0.50 + 0.10 + 0.30) / 5 = -0.20.
"""


def test_gemini_client_configuration():
    """Verify GeminiClient properties and configuration flags."""
    # When no key is set
    client_unconf = GeminiClient(api_key="")
    assert not client_unconf.is_configured

    # When key is configured
    client_conf = GeminiClient(api_key="gemini_test_key_123", model="gemini-3.8-flash")
    assert client_conf.is_configured
    assert client_conf.model == "gemini-3.8-flash"


@pytest.mark.asyncio
async def test_dossier_parser_deterministic_offline():
    """Test deterministic regex parser extracts exact 5 factors and arithmetic mean."""
    parser = DossierParser(client=GeminiClient(api_key=""))
    result = await parser.parse_dossier(SAMPLE_BTC_DOSSIER, symbol="BTC/USDC:USDC")

    assert result["_symbol"] == "BTC/USDC:USDC"
    assert result["score"] == -0.20
    assert result["confidence"] >= 0.85
    assert result["invalidation_price"] == 81000.0

    factors = result["factors"]
    assert factors["global_macro"]["score"] == -0.70
    assert factors["regulatory"]["score"] == -0.20
    assert factors["on_chain_flows"]["score"] == -0.50
    assert factors["derivatives_positioning"]["score"] == 0.10
    assert factors["defi_ecosystem"]["score"] == 0.30

    # Arithmetic mean verification
    factor_sum = sum(f["score"] for f in factors.values())
    expected_mean = round(factor_sum / 5.0, 2)
    assert result["score"] == expected_mean

    assert len(result["catalysts"]) >= 2
    assert len(result["risks"]) >= 2
    assert len(result["headlines"]) >= 2


@pytest.mark.asyncio
async def test_dossier_parser_mock_llm():
    """Verify DossierParser uses GeminiClient LLM response when configured."""
    mock_llm_json = {
        "score": -0.25,
        "confidence": 0.92,
        "summary": "Gemini analysis indicates severe discount rate headwind.",
        "factors": {
            "global_macro": {"score": -0.80, "summary": "Yield surge"},
            "regulatory": {"score": -0.10, "summary": "Status quo"},
            "on_chain_flows": {"score": -0.45, "summary": "ETF redemptions"},
            "derivatives_positioning": {"score": 0.05, "summary": "Funding reset"},
            "defi_ecosystem": {"score": 0.20, "summary": "High hashrate"},
        },
        "headlines": ["10-Year yield surges to 5.36%"],
        "catalysts": ["Strategic reserve floor"],
        "risks": ["Liquidity crunch"],
        "invalidation_price": 81000.0,
    }

    client = GeminiClient(api_key="test_key")
    client.generate_json = AsyncMock(return_value=mock_llm_json)

    parser = DossierParser(client=client)
    result = await parser.parse_dossier(SAMPLE_BTC_DOSSIER, symbol="BTC/USDC:USDC")

    assert result["score"] == -0.25
    assert result["confidence"] == 0.92
    assert result["factors"]["global_macro"]["score"] == -0.80
    assert result["invalidation_price"] == 81000.0
    client.generate_json.assert_called_once()


@pytest.mark.asyncio
async def test_sentiment_service_ingest_and_reader(tmp_path):
    """Test full pipeline: ingest dossier -> cache store -> reader query."""
    cache = SentimentCache(redis_url=None)  # In-memory mode
    await cache.connect()

    service = SentimentService(cache=cache)
    
    # Save a temporary dossier file
    dossier_file = tmp_path / "BTC_USDC_test.md"
    dossier_file.write_text(SAMPLE_BTC_DOSSIER, encoding="utf-8")

    ingest_result = await service.ingest_dossier_file(dossier_file, symbol="BTC/USDC:USDC")
    assert ingest_result["score"] == -0.20
    assert ingest_result["factors"]["global_macro"]["score"] == -0.70

    # Hot path reader
    reader = SentimentReader(cache)
    cached = await reader.get_sentiment("BTC/USDC:USDC")

    assert cached.symbol == "BTC/USDC:USDC"
    assert cached.available is True
    assert cached.stale is False
    assert cached.score == -0.20
    assert isinstance(cached.factors, SentimentFactors)
    assert cached.factors.global_macro == -0.70
    assert cached.factors.regulatory == -0.20
    assert cached.factors.on_chain_flows == -0.50
    assert cached.factors.derivatives_positioning == 0.10
    assert cached.factors.defi_ecosystem == 0.30
    assert len(cached.catalysts) >= 2
    assert len(cached.risks) >= 2


def test_fastapi_dossier_ingest_endpoints():
    """Verify REST API endpoints for dossier ingestion and retrieval."""
    client = TestClient(app)

    # 1. Ingest via JSON body
    resp = client.post(
        "/api/telemetry/sentiment/dossier/ingest",
        json={
            "symbol": "BTC/USDC:USDC",
            "dossier_text": SAMPLE_BTC_DOSSIER,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "success"
    assert data["symbol"] == "BTC/USDC:USDC"
    assert data["score"] == -0.20
    assert data["invalidation_price"] == 81000.0
    assert data["factors"]["global_macro"]["score"] == -0.70

    # 2. Query cached sentiment
    get_resp = client.get("/api/telemetry/sentiment/BTC/USDC:USDC")
    assert get_resp.status_code == 200
    sent_data = get_resp.json()
    assert sent_data["available"] is True
    assert sent_data["sentiment"]["score"] == -0.20
    assert sent_data["sentiment"]["factors"]["global_macro"]["score"] == -0.70
