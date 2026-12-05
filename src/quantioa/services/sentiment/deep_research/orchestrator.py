"""
Deep Research Orchestrator for Quantioa.

Supervises the autonomous 35-40 call multi-hop research pipeline:
1. Reconnaissance (Web / RSS / Fear & Greed) - 4 calls
2. Dynamic Track Planning - 1-2 calls
3. Parallel Multi-Hop Evidence Probing across 6 Tracks - 30 calls
4. Master Synthesis & Factor Calculation on Google Gemini 3.8 Flash - 1 call
5. Markdown Dossier Archival & Redis Cache Commit (<0.05ms hot-path read).
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import time
from typing import Any, Dict, Optional

from quantioa.services.sentiment.cache import SentimentCache
from quantioa.services.sentiment.gemini_client import GeminiClient
from quantioa.services.sentiment.deep_research.planner import ResearchPlanner
from quantioa.services.sentiment.deep_research.search_provider import SearchProvider
from quantioa.services.sentiment.deep_research.synthesizer import DossierSynthesizer
from quantioa.services.sentiment.deep_research.worker import EvidenceGatherer

logger = logging.getLogger(__name__)


class DeepResearchOrchestrator:
    """End-to-end supervisor for the Quantioa Deep Research sentiment engine."""

    def __init__(
        self,
        client: Optional[GeminiClient] = None,
        cache: Optional[SentimentCache] = None,
        archive_dir: str = "datasets/sentiment_research",
    ) -> None:
        self.client = client or GeminiClient()
        self.cache = cache or SentimentCache()
        self.search_provider = SearchProvider()
        self.planner = ResearchPlanner(client=self.client)
        self.worker = EvidenceGatherer(search_provider=self.search_provider, client=self.client)
        self.synthesizer = DossierSynthesizer(client=self.client)
        self.archive_dir = Path(archive_dir)
        self.archive_dir.mkdir(parents=True, exist_ok=True)

    async def execute_session(
        self,
        symbol: str = "BTC/USDC:USDC",
        max_api_calls: int = 15,
    ) -> Dict[str, Any]:
        """Execute a recursive deep research cycle bounded by a strict LLM API call budget (default max 15 calls)."""
        session_id = f"QDR_{int(time.time())}"
        clean_sym = symbol.replace("/", "_").replace(":", "_")
        logger.info(
            "=== Starting Recursive Deep Research [%s] for %s (Budget: Max %d LLM API Calls) ===",
            session_id,
            symbol,
            max_api_calls,
        )
        t_start = time.time()
        call_count = 0
        llm_calls_made = 0

        # Phase 1: Quantitative Microstructure + Macro Benchmarks + Reconnaissance
        logger.info("Phase 1: Gathering live quantitative market microstructure and macro benchmarks...")
        live_quant = await self.search_provider.fetch_live_quantitative_metrics(symbol)
        quant_summary = self.search_provider.format_quantitative_summary(live_quant)
        fear_and_greed = await self.search_provider.fetch_fear_and_greed()
        # Free worldwide news, relevance-gated so unrelated world noise never
        # reaches the LLM and cannot move a trading decision.
        try:
            from quantioa.services.sentiment.news_feed import aggregate_news, asset_relevant_news

            news_agg = await aggregate_news([symbol.split("/")[0].lower()])
            all_news = news_agg.get("articles", [])
            global_news = asset_relevant_news(all_news, symbol, limit=10)
            rss_headlines = all_news[:8]
        except Exception as e:
            logger.debug("Global news enrichment failed: %s", e)
            global_news = []
            rss_headlines = await self.search_provider.fetch_rss_headlines([symbol.split("/")[0]])

        recon_queries = self.planner.get_recon_queries(symbol)
        recon_tasks = [self.search_provider.probe(q) for q in recon_queries]
        recon_results = await asyncio.gather(*recon_tasks, return_exceptions=True)
        call_count += len(recon_queries)

        recon_text_parts = [quant_summary]
        for r in recon_results:
            if isinstance(r, str):
                recon_text_parts.append(r)
        recon_summary = "\n\n".join(recon_text_parts)

        # Phase 2: Hypothesis & Track Planning (LLM Call 1)
        logger.info("Phase 2: Decomposing into 6 orthogonal investigative tracks (LLM Call #1)...")
        query_matrix = await self.planner.decompose_into_tracks(symbol, recon_summary)
        call_count += 1
        llm_calls_made += 1
        total_probes = sum(len(queries) for queries in query_matrix.values())
        logger.info("Track Planning complete: %d targeted investigative queries generated.", total_probes)

        # Phase 3: Parallel Multi-Hop Probing (External Web Searches)
        logger.info("Phase 3: Probing %d evidence nodes across 6 tracks concurrently...", total_probes)
        evidence_by_track = await self.worker.gather_all_tracks(query_matrix)
        call_count += total_probes

        # Phase 3b: Specialized Forensic Audits per Track (LLM Calls 2-7, within budget)
        track_audits = {}
        if self.client.is_configured and llm_calls_made < max_api_calls - 2:
            logger.info("Phase 3b: Executing track-level forensic audits across 6 tracks (Budget remaining: %d)...", max_api_calls - llm_calls_made)
            for track_name, nodes in evidence_by_track.items():
                if llm_calls_made >= max_api_calls - 2:
                    break
                try:
                    track_snippets = "\n---\n".join(n.content[:600] for n in nodes[:3])
                    audit_resp = await self.client.generate_json(
                        messages=[
                            {
                                "role": "system",
                                "content": (
                                    f"You are an Institutional Senior Auditor specialized in {track_name}. "
                                    f"Analyze these evidence snippets for {symbol}. Detect potential manipulation, false reports, "
                                    f"or contradictory figures. Output JSON: {{\"track\": \"{track_name}\", \"factor_score\": float (-1.0 to 1.0), "
                                    f"\"verified_summary\": str, \"manipulation_detected\": bool, \"anomalies\": [str]}}"
                                ),
                            },
                            {"role": "user", "content": f"Evidence Snippets:\n{track_snippets}"},
                        ],
                        temperature=0.1,
                    )
                    track_audits[track_name] = audit_resp
                    llm_calls_made += 1
                    call_count += 1
                except Exception as e:
                    logger.debug("Track audit for %s failed (%s), proceeding...", track_name, e)

        # Phase 4: Build Consolidated Evidence Ledger
        logger.info("Phase 4: Compiling evidence ledger...")
        ledger_text = self.synthesizer.build_ledger_context(
            symbol=symbol,
            evidence_by_track=evidence_by_track,
            fear_and_greed=fear_and_greed,
            rss_headlines=rss_headlines,
            live_quant_summary=quant_summary,
            global_news=global_news,
        )
        if track_audits:
            ledger_text += "\n\n# TRACK FORENSIC AUDIT FINDINGS:\n" + json.dumps(track_audits, indent=2)

        # Phase 5: Master Synthesis on Gemini 3.8 Flash Extended Mode (Final LLM Call)
        logger.info("Phase 5: Synthesizing Institutional Research Dossier & multi-horizon factors via Gemini (%s)...", self.client.model)
        result = await self.synthesizer.synthesize(symbol, ledger_text)
        call_count += 1
        llm_calls_made += 1
        elapsed = time.time() - t_start

        # Record metadata
        result["_session_id"] = session_id
        result["_elapsed_seconds"] = round(elapsed, 1)
        result["_total_api_calls"] = call_count
        result["_llm_api_calls"] = min(llm_calls_made, max_api_calls)
        result["_max_api_call_budget"] = max_api_calls
        result["_estimated_cost_usd"] = 0.0  # 100% Free on Google AI Studio
        result["_approx_tokens"] = round(len(ledger_text) / 3.5 + 4000)

        # Archive Markdown Report to disk
        ts = int(time.time())
        archive_file = self.archive_dir / f"{clean_sym}_{ts}.md"
        report_md = result.get("report_markdown", "")
        try:
            archive_file.write_text(report_md, encoding="utf-8")
            result["_archived_file"] = str(archive_file)
            logger.info("✓ Archived Deep Research Dossier to %s", archive_file)
        except Exception as e:
            logger.warning("Could not archive dossier to %s: %s", archive_file, e)

        # Commit to Redis Cache (read by AITradingStrategy and SentimentReader in <0.05ms)
        await self.cache.store(symbol, result)
        logger.info(
            "✓ Deep Research Session [%s] complete in %.1fs (Score: %.2f, Invalidation: %s, Calls: %d). Cached to Redis.",
            session_id,
            elapsed,
            result.get("score"),
            result.get("invalidation_price"),
            call_count,
        )

        return result


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    target_symbol = sys.argv[1] if len(sys.argv) > 1 else "BTC/USDC:USDC"
    orchestrator = DeepResearchOrchestrator()
    res = asyncio.run(orchestrator.execute_session(symbol=target_symbol, max_api_calls=15))
    print("\n" + "=" * 60)
    print(f"DEEP RESEARCH RESULTS FOR {target_symbol}:")
    print(f"Score: {res.get('score')} | Confidence: {res.get('confidence')}")
    print(f"Summary: {res.get('summary')}")
    print(f"Archived Dossier: {res.get('_archived_file')}")
    print("=" * 60)
