"""
Quantioa Autonomous Deep Research Sentiment Engine (QDR-40).
"""

from quantioa.services.sentiment.deep_research.orchestrator import DeepResearchOrchestrator
from quantioa.services.sentiment.deep_research.planner import ResearchPlanner
from quantioa.services.sentiment.deep_research.search_provider import SearchProvider
from quantioa.services.sentiment.deep_research.synthesizer import DossierSynthesizer
from quantioa.services.sentiment.deep_research.worker import EvidenceGatherer

__all__ = [
    "DeepResearchOrchestrator",
    "ResearchPlanner",
    "SearchProvider",
    "DossierSynthesizer",
    "EvidenceGatherer",
]
