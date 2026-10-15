"""
Research Planner for Quantioa Deep Research Engine.

Decomposes the target symbol and trailing market reconnaissance into
6 specialized investigative tracks, generating ~30 targeted orthogonal queries.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from quantioa.services.sentiment.gemini_client import GeminiClient

logger = logging.getLogger(__name__)

DECOMPOSITION_PROMPT = """You are the Lead Quantitative Research Strategist at an institutional digital assets fund.
Given the target crypto symbol and initial reconnaissance findings, decompose the research mandate into 6 orthogonal investigative tracks.

For each track, generate exactly 5 specific, search-optimized query strings designed to unearth verified facts, quantitative tables, SEC filings, yield numbers, flow figures, or liquidation data.

Target Tracks:
1. "macro_yields": US 10-Year Treasury yield, 10Y TIPS real yields, DXY, Fed discount rate trajectory.
2. "etf_flows": US spot Bitcoin/crypto ETF net inflows/outflows, BlackRock IBIT, Fidelity FBTC, Farside Investors, SoSoValue.
3. "corporate_miners": Corporate treasury disclosures (e.g. Strategy Inc / MSTR SEC Form 8-K), Bitcoin mining hashrate, miner reserves.
4. "derivatives_liquidations": Perpetual swap funding rates (Binance, Bybit, Hyperliquid), liquidation volumes ($M), CME futures & options skew.
5. "on_chain_reserves": Centralized exchange reserve balances (BTC on CEXs), exchange net flows, whale cohort balances.
6. "regulatory_legal": US Congressional bills (CLARITY Act, FIT21), SEC/CFTC actions, European Union MiCA updates, global crypto tax policy.

Output a valid JSON object matching this schema:
{
  "macro_yields": ["query 1", "query 2", "query 3", "query 4", "query 5"],
  "etf_flows": ["query 1", "query 2", "query 3", "query 4", "query 5"],
  "corporate_miners": ["query 1", "query 2", "query 3", "query 4", "query 5"],
  "derivatives_liquidations": ["query 1", "query 2", "query 3", "query 4", "query 5"],
  "on_chain_reserves": ["query 1", "query 2", "query 3", "query 4", "query 5"],
  "regulatory_legal": ["query 1", "query 2", "query 3", "query 4", "query 5"]
}
"""


class ResearchPlanner:
    """Plans multi-hop query decomposition across 6 institutional tracks."""

    def __init__(self, client: Optional[GeminiClient] = None) -> None:
        self.client = client or GeminiClient()

    def get_recon_queries(self, symbol: str) -> List[str]:
        """Generate initial reconnaissance queries to discover broad market conditions."""
        clean_sym = symbol.split("/")[0].upper()
        return [
            f"{clean_sym} macro Treasury yield DXY Federal Reserve",
            f"JPMorgan Standard Chartered Bernstein {clean_sym} report",
            f"{clean_sym} ETF net flow Farside",
            f"{clean_sym} crypto regulatory SEC enforcement",
        ]

    async def decompose_into_tracks(
        self,
        symbol: str,
        recon_context: str,
    ) -> Dict[str, List[str]]:
        """Decompose initial findings into 30 specific queries across 6 tracks."""
        clean_sym = symbol.split("/")[0].upper()

        if self.client.is_configured:
            try:
                messages = [
                    {"role": "system", "content": DECOMPOSITION_PROMPT},
                    {
                        "role": "user",
                        "content": f"Symbol: {symbol}\nReconnaissance Context:\n{recon_context[:4000]}",
                    },
                ]
                data = await self.client.generate_json(messages=messages, temperature=0.2)
                if isinstance(data, dict) and all(k in data for k in ["macro_yields", "etf_flows"]):
                    logger.info("Successfully generated dynamic query matrix via Gemini Flash")
                    return data
            except Exception as e:
                logger.warning("Dynamic query decomposition via LLM failed (%s), using deterministic matrix", e)

        # Deterministic institutional query matrix fallback
        logger.info("Using institutional deterministic query matrix for %s", clean_sym)
        return {
            "macro_yields": [
                f"US 10-Year Treasury yield Federal Reserve discount rate {clean_sym}",
                f"US Dollar Index DXY interest rate trajectory crypto",
                f"JPMorgan Goldman Sachs digital assets macro outlook {clean_sym}",
                f"Standard Chartered Geoff Kendrick {clean_sym} price forecast",
                f"FOMC meeting Fed rate cut expectations crypto markets",
            ],
            "etf_flows": [
                f"{clean_sym} ETF daily net inflow outflow Farside Investors",
                f"BlackRock IBIT Fidelity FBTC daily flow SoSoValue",
                f"spot {clean_sym} ETF institutional asset flows weekly total",
                f"Standard Chartered spot {clean_sym} ETF flow projection",
                f"ETF market maker redemptions liquidity digital assets",
            ],
            "corporate_miners": [
                f"MicroStrategy Strategy Inc SEC Form 8-K {clean_sym} purchase",
                f"{clean_sym} mining hashrate miner revenue capitulation",
                f"Bernstein digital assets miner report {clean_sym}",
                f"corporate treasury balance sheet {clean_sym} holdings",
                f"public crypto mining companies margin profitability",
            ],
            "derivatives_liquidations": [
                f"K33 Research Ahead of the Curve crypto derivatives {clean_sym}",
                f"{clean_sym} perpetual funding rate liquidation volume CoinGlass",
                f"CME {clean_sym} futures open interest institutional basis",
                f"{clean_sym} options put call ratio volatility skew",
                f"crypto liquidation heatmap long short squeeze",
            ],
            "on_chain_reserves": [
                f"CryptoQuant {clean_sym} exchange reserve netflow balance",
                f"Glassnode {clean_sym} whale cohort accumulation distribution",
                f"Coinbase Institutional research market commentary {clean_sym}",
                f"Bitfinex Alpha macro on-chain {clean_sym} report",
                f"{clean_sym} centralized exchange deposits withdrawals trends",
            ],
            "regulatory_legal": [
                f"SEC crypto enforcement digital assets lawsuit ruling",
                f"CFTC crypto commodities regulatory guidance",
                f"European Union MiCA regulation crypto asset compliance CASP",
                f"FIT21 crypto market structure bill US Congress",
                f"global crypto tax OECD CARF IRS reporting requirements",
            ],
        }
