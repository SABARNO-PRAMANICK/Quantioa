"""
Dossier Synthesizer for Quantioa Deep Research Engine.

Takes the accumulated multi-hop Evidence Ledger (~20k-40k tokens) and prompts
Google Gemini 3.8 Flash to synthesize:
1. The full Institutional Research Dossier in Markdown (5 sections, tables, citations).
2. The structured JSON sentiment object conforming to Quantioa runtime schema.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, List, Optional

from quantioa.services.sentiment.gemini_client import GeminiClient
from quantioa.services.sentiment.deep_research.worker import EvidenceNode

logger = logging.getLogger(__name__)

SYNTHESIS_SYSTEM_PROMPT = """You are the Chief Quantitative Strategist and Institutional Research Director at a tier-1 crypto hedge fund.
You have been provided with a multi-hop Evidence Ledger comprising real-time research findings across 6 institutional tracks.

YOUR MANDATE:
Synthesize this evidence into an authoritative, professional, and rigorous INSTITUTIONAL RESEARCH DOSSIER in Markdown, along with calibrated factor scores in a structured JSON payload.

REQUIRED OUTPUT STRUCTURE:
You must output a single, valid JSON object matching this schema exactly:
{
  "score": float (-1.0 to 1.0, composite intraday execution score),
  "confidence": float (0.0 to 1.0, confidence based on data quality),
  "summary": str (2-3 sentences summarizing the directional thesis with horizon context),
  "factors": {
    "global_macro": {"score": float (-1.0 to 1.0), "summary": str},
    "regulatory": {"score": float (-1.0 to 1.0), "summary": str},
    "on_chain_flows": {"score": float (-1.0 to 1.0), "summary": str},
    "derivatives_positioning": {"score": float (-1.0 to 1.0), "summary": str},
    "defi_ecosystem": {"score": float (-1.0 to 1.0), "summary": str}
  },
  "time_horizons": {
    "intraday_tape_1h_4h": {
      "score": float (-1.0 to 1.0, tactical tape score over trailing 1-4 hours),
      "return_pct": float or null (approximate price change in last 1-4h),
      "sentiment_bias": "BULLISH" | "BEARISH" | "NEUTRAL",
      "context": str (1-2 sentences on recent intraday tape: local bounce, short squeeze, oversold momentum)
    },
    "session_24h": {
      "score": float (-1.0 to 1.0, 24-hour daily session bias),
      "return_pct": float or null (24-hour price change),
      "sentiment_bias": "BULLISH" | "BEARISH" | "NEUTRAL",
      "context": str (1-2 sentences on daily range and session open/close)
    },
    "macro_72h": {
      "score": float (-1.0 to 1.0, multi-day macro structural backdrop),
      "sentiment_bias": "BULLISH" | "BEARISH" | "NEUTRAL",
      "context": str (1-2 sentences on sovereign yields, TIPS, cumulative multi-day ETF outflows)
    }
  },
  "execution_directive": {
    "composite_intraday_score": float (-1.0 to 1.0, weighted: 0.60*intraday + 0.25*session + 0.15*macro),
    "tactical_regime": str ("INTRADAY_RELIEF_RALLY" | "INTRADAY_PULLBACK" | "ALIGNED_TREND" | "CHOP"),
    "directional_mode": str ("TWO_WAY" | "LONG_ONLY" | "SHORT_ONLY"),
    "tactical_guidance": str (Actionable execution advice for an intraday trader)
  },
  "headlines": [list of strings, top 3-5 verified headlines with source tag],
  "catalysts": [list of strings, top 2-4 key bullish catalysts with source tag],
  "risks": [list of strings, top 2-4 key bearish risks with source tag],
  "materiality": {
    "material_items": [list of strings, asset-relevant items that ACTUALLY influenced the score],
    "ignored_noise": [list of strings, headlines explicitly deemed irrelevant and excluded],
    "noise_note": str (one sentence explaining why the ignored items were excluded)
  },
  "invalidation_price": float or null (key invalidation support/resistance price level),
  "report_markdown": str (The complete 6-section Institutional Research Dossier formatted in Markdown)
}

THE "report_markdown" MUST CONTAIN:
# INSTITUTIONAL RESEARCH DOSSIER: {SYMBOL}
**Analysis Period:** Trailing 72 Hours (Macro) & Trailing 1-4 Hours (Intraday Tape)  
**Overall Directional Bias:** BEARISH / BULLISH / NEUTRAL  
---
## 1. Verified Macro & Institutional Flows (Tiers 1 & 2)
[Paragraphs detailing Treasury yields, TIPS, DXY, spot ETF inflows/outflows by issuer, corporate treasuries, and CME futures/options Put/Call premium skew. Include a Markdown Summary Table.]
## 2. Regulatory & Legal Landscape
[Paragraphs detailing SEC/CFTC actions, legislative bills like CLARITY Act, MiCA compliance, and international taxes.]
## 3. On-Chain & Derivatives Microstructure
[Paragraphs detailing spot price breakdown, exchange net flow balance, centralized exchange reserves, network hashrate, perpetual long liquidations, and funding rates across Binance/Bybit/Hyperliquid. Include a Microstructure Summary Table.]
## 4. Key Bullish Catalysts & Invalidation Risks
### Bullish Catalysts:
[Numbered list of 3 catalysts with Tier 1/2 attribution]
### Bearish Risks & Landmines:
[Numbered list of 3 risks with Tier 1/2 attribution and key invalidation cost basis level]
## 5. Five-Factor Directional Alignment (Scores between -1.0 and +1.0)
* **Global Macro:** **[score]** ([summary])
* **Regulatory:** **[score]** ([summary])
* **On-Chain Flows:** **[score]** ([summary])
* **Derivatives Positioning:** **[score]** ([summary])
* **DeFi & Ecosystem:** **[score]** ([summary])
### Directional Alignment Score: [score] ([BIAS])
**Calculation Rationale:** (Factor1 + Factor2 + Factor3 + Factor4 + Factor5) / 5 = [score].

## 6. Multi-Horizon Time Relativity & Intraday Tactical Guidance
* **Intraday Tape (Trailing 1h - 4h):** [Score & return details, local bounce context]
* **Daily Session (Trailing 24h):** [Score & return details, daily range context]
* **Macro Backdrop (Trailing 72h):** [Score & structural yield/flow headwinds]
* **Intraday Trader Directive:** [Explicit guidance separating short-term profit capture from long-term holding]

CONCISENESS & INTEGRITY MANDATE:
Keep 'report_markdown' high-density, authoritative, and concise (under 250 lines total, ~1,500-2,000 tokens). Emphasize hard numbers, yields, liquidation numbers, and tactical intraday directives. Ensure the entire JSON structure is well-formed and valid.
CRITICAL MATHEMATICAL INTEGRITY:
The overall "score" MUST represent the composite intraday execution score (0.60*intraday + 0.25*session + 0.15*macro) rounded to 2 decimals.

MATERIALITY & PROFIT MANDATE (CRITICAL — read before scoring):
- Your objective is superior risk-adjusted PROFIT, not narrative. The world produces alarming headlines every minute; that does NOT mean the asset is crashing. Do not treat ambient negativity as directional.
- Only items MATERIALLY connected to this asset's price discovery may move any factor or the score:
  on-chain/exchange net flows, ETF issuance/redemption, regulatory or enforcement actions affecting crypto, funding/OI/liquidation structure, stablecoin supply, and macro items that directly transmit to risk assets (Fed policy, CPI, Treasury yields, DXY, broad risk-on/risk-off).
- Generic geopolitics, foreign elections, regional conflict, disasters, sports, or unrelated corporate news are NOISE. Exclude them from every factor and from "score". At most, mention them as background in the dossier. Never change directional_mode or bias because of them.
- A materially neutral tape must produce a score near 0.0 with HIGH confidence in neutrality. Do not manufacture a directional call out of noise, and do not default to bearish simply because headlines are negative.
- Populate "materiality" with the items you USED (material_items) versus those you deliberately IGNORED (ignored_noise), and justify the exclusion in noise_note.
"""


class DossierSynthesizer:
    """Synthesizes evidence nodes into the final institutional dossier and JSON payload."""

    def __init__(self, client: Optional[GeminiClient] = None) -> None:
        self.client = client or GeminiClient()

    def build_ledger_context(
        self,
        symbol: str,
        evidence_by_track: Dict[str, List[EvidenceNode]],
        fear_and_greed: Optional[Dict[str, Any]] = None,
        rss_headlines: Optional[List[Dict[str, str]]] = None,
        live_quant_summary: Optional[str] = None,
        global_news: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        """Format evidence nodes into a clean ledger text (~15k-30k tokens)."""
        lines = [
            f"# EVIDENCE LEDGER FOR DEEP RESEARCH: {symbol}",
            f"Compiled At: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}",
        ]

        if live_quant_summary:
            lines.append(f"\n{live_quant_summary}\n")

        if fear_and_greed:
            lines.append(
                f"\n[Sentiment Indicator] Alternative.me Fear & Greed: {fear_and_greed.get('value')} ({fear_and_greed.get('classification')})"
            )

        if rss_headlines:
            lines.append("\n[Breaking Crypto Headlines from RSS Feeds]")
            for h in rss_headlines[:8]:
                lines.append(f"- {h['title']} (Source: {h['source']})")

        if global_news:
            lines.append("\n[WORLDWIDE NEWS — free multi-source, relevance-gated]")
            lines.append(
                "Only material, asset/market-relevant items are listed below; anything omitted "
                "was pre-filtered as irrelevant noise. Treat non-material world news as background only."
            )
            for n in global_news[:10]:
                lines.append(
                    f"- [{n.get('tone_label', 'NEUTRAL')} tone={n.get('tone')} rel={n.get('relevance')}] "
                    f"{n.get('title')} (Source: {n.get('source')})"
                )

        for track_name, nodes in evidence_by_track.items():
            lines.append(f"\n## TRACK: {track_name.upper()} ({len(nodes)} Probes)")
            for i, node in enumerate(nodes, 1):
                clean_body = re.sub(r"\n\s*\n", "\n", node.content).strip()
                lines.append(f"--- Probe {i}: {node.query} (Tier {node.credibility_tier}) ---")
                lines.append(clean_body[:1200])

        return "\n".join(lines)

    async def synthesize(
        self,
        symbol: str,
        ledger_text: str,
    ) -> Dict[str, Any]:
        """Call Gemini 3.8 Flash on Extended Mode to produce the final dossier and JSON payload."""
        if not self.client.is_configured:
            raise ValueError("Gemini client is not configured with an API key")

        messages = [
            {"role": "system", "content": SYNTHESIS_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Target Symbol: {symbol}\n\nEvidence Ledger:\n{ledger_text}",
            },
        ]

        logger.info(
            "Invoking Gemini (%s) on extended mode for final 5-factor synthesis & dossier generation...",
            self.client.model,
        )
        t_start = time.time()
        raw_json = await self.client.generate_json(
            messages=messages,
            temperature=0.1,
            thinking_budget=2048,
        )
        elapsed = time.time() - t_start
        logger.info("Gemini synthesis completed in %.2fs", elapsed)

        # Validate and ensure arithmetic integrity
        validated = self._sanitize_and_validate(raw_json, symbol)
        return validated

    def _sanitize_and_validate(self, data: Dict[str, Any], symbol: str) -> Dict[str, Any]:
        """Clamp factors, ensure arithmetic identity, and extract invalidation price."""
        canonical_factors = [
            "global_macro",
            "regulatory",
            "on_chain_flows",
            "derivatives_positioning",
            "defi_ecosystem",
        ]
        factors_dict = {}
        raw_factors = data.get("factors", {})
        sum_scores = 0.0

        for k in canonical_factors:
            f_data = raw_factors.get(k, {})
            if isinstance(f_data, dict):
                f_score = float(f_data.get("score", 0.0))
                f_summary = str(f_data.get("summary", ""))
            else:
                f_score = float(f_data) if isinstance(f_data, (int, float)) else 0.0
                f_summary = ""
            clamped = max(-1.0, min(1.0, round(f_score, 2)))
            factors_dict[k] = {"score": clamped, "summary": f_summary}
            sum_scores += clamped

        expected_mean = round(sum_scores / 5.0, 2)
        score = float(data.get("score", expected_mean))
        score = max(-1.0, min(1.0, round(score, 2)))

        # Enforce arithmetic identity if diverging by more than 0.05
        if abs(score - expected_mean) > 0.05:
            logger.info("Harmonizing score %.2f with factor mean %.2f", score, expected_mean)
            score = expected_mean

        confidence = float(data.get("confidence", 0.85))
        confidence = max(0.0, min(1.0, round(confidence, 2)))

        inval = data.get("invalidation_price")
        if inval is not None:
            try:
                inval = float(inval)
            except (ValueError, TypeError):
                inval = None

        report_md = str(data.get("report_markdown", ""))
        if not report_md or len(report_md) < 100:
            # Generate fallback markdown header if omitted
            report_md = (
                f"# INSTITUTIONAL RESEARCH DOSSIER: {symbol}\n\n"
                f"**Overall Directional Bias:** {'BEARISH' if score < 0 else 'BULLISH' if score > 0 else 'NEUTRAL'}\n"
                f"**Directional Score:** {score:+.2f} (Confidence: {confidence*100:.0f}%)\n\n"
                f"## Executive Summary\n{data.get('summary', '')}\n"
            )

        raw_materiality = data.get("materiality")
        materiality = raw_materiality if isinstance(raw_materiality, dict) else {}

        return {
            "_symbol": symbol.upper(),
            "_cached_at": time.time(),
            "score": score,
            "confidence": confidence,
            "summary": str(data.get("summary", "")),
            "factors": factors_dict,
            "headlines": [str(h) for h in data.get("headlines", [])][:6],
            "catalysts": [str(c) for c in data.get("catalysts", [])][:5],
            "risks": [str(r) for r in data.get("risks", [])][:5],
            "materiality": {
                "material_items": [str(x) for x in materiality.get("material_items", [])][:6],
                "ignored_noise": [str(x) for x in materiality.get("ignored_noise", [])][:6],
                "noise_note": str(materiality.get("noise_note", "")),
            },
            "invalidation_price": inval,
            "report_markdown": report_md,
            "stale": False,
            "available": True,
        }
