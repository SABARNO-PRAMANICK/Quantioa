"""
Evidence Gatherer & Worker Pool for Quantioa Deep Research Engine.

Executes 30+ multi-hop investigative queries in parallel, collects snippets,
and structures evidence nodes into an aggregated Evidence Ledger.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
import re
import time
from typing import Any, Dict, List, Optional

from quantioa.services.sentiment.gemini_client import GeminiClient
from quantioa.services.sentiment.deep_research.search_provider import SearchProvider

logger = logging.getLogger(__name__)


@dataclass
class EvidenceNode:
    """A verified factual finding extracted from search probing."""
    track: str
    query: str
    content: str
    sources: List[str] = field(default_factory=list)
    credibility_tier: int = 2  # 1: official/gov, 2: reputable media, 3: social/unverified
    metrics: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)


class EvidenceGatherer:
    """Orchestrates parallel search probing and evidence consolidation."""

    def __init__(
        self,
        search_provider: Optional[SearchProvider] = None,
        client: Optional[GeminiClient] = None,
        max_concurrent_searches: int = 5,
    ) -> None:
        self.search_provider = search_provider or SearchProvider()
        self.client = client or GeminiClient()
        self.semaphore = asyncio.Semaphore(max_concurrent_searches)

    async def probe_query(self, track: str, query: str) -> EvidenceNode:
        """Execute a single search probe with concurrency rate limiting."""
        async with self.semaphore:
            logger.debug("[%s] Probing query: %s", track, query)
            raw_text = await self.search_provider.probe(query)

            # Assign credibility tier
            tier = 2
            if any(k in raw_text.lower() for k in ["sec filing", "federal reserve", "cme group", "form 8-k", "treasury"]):
                tier = 1
            elif any(k in raw_text.lower() for k in ["twitter", "x.com", "reddit", "telegram"]):
                tier = 3

            # Extract URLs / sources
            sources = re.findall(r"URL:\s*(https?://[^\s]+)", raw_text)
            if not sources:
                sources = re.findall(r"Source:\s*([^\n|]+)", raw_text)

            # Extract metrics like percentages and dollar figures
            metrics: Dict[str, Any] = {}
            yield_match = re.findall(r"(\d+\.\d+%)", raw_text)
            if yield_match:
                metrics["percentages"] = yield_match[:3]
            dollar_match = re.findall(r"(\$\d+(?:\.\d+)?\s*(?:M|B|billion|million)?)", raw_text)
            if dollar_match:
                metrics["dollar_amounts"] = dollar_match[:3]

            return EvidenceNode(
                track=track,
                query=query,
                content=raw_text[:2000],  # cap per snippet to avoid memory blowup
                sources=sources[:3],
                credibility_tier=tier,
                metrics=metrics,
            )

    async def gather_all_tracks(
        self,
        query_matrix: Dict[str, List[str]],
    ) -> Dict[str, List[EvidenceNode]]:
        """Run all queries across all 6 tracks concurrently."""
        tasks = []
        for track_name, queries in query_matrix.items():
            for q in queries:
                tasks.append(self.probe_query(track_name, q))

        logger.info("Executing %d parallel deep research probes across 6 tracks...", len(tasks))
        results: List[EvidenceNode] = await asyncio.gather(*tasks, return_exceptions=False)

        grouped: Dict[str, List[EvidenceNode]] = {}
        for node in results:
            grouped.setdefault(node.track, []).append(node)

        logger.info("Deep research evidence gathering complete. Collected %d evidence nodes.", len(results))
        return grouped
