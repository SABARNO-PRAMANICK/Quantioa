#!/usr/bin/env python3
"""
Sentiment Service — standalone process that refreshes sentiment on a schedule.

Runs independently from the trading agent. Calls Perplexity Sonar Pro
via the internal LLM Router every N hours (default 6) and caches the
results in Redis.

Run:
    # As a module
    python -m quantioa.services.sentiment.service

    # With custom interval
    SENTIMENT_INTERVAL_HOURS=4 python -m quantioa.services.sentiment.service

    # One-shot refresh (no loop)
    python -m quantioa.services.sentiment.service --once
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from quantioa.config import settings
from quantioa.llm.client import sentiment_query
from quantioa.prompts import sentiment as sent_prompts
from quantioa.services.sentiment.cache import SentimentCache
from quantioa.services.sentiment.gemini_client import GeminiClient
from quantioa.services.sentiment.dossier_parser import DossierParser

logger = logging.getLogger(__name__)

# Symbols to track sentiment for (defaults to BTC only unless explicitly configured)
DEFAULT_SYMBOLS = [
    s.strip()
    for s in os.getenv("SENTIMENT_SYMBOLS", "BTC/USDC:USDC").split(",")
    if s.strip()
]


@dataclass
class CostTracker:
    """Track API usage and estimated costs."""

    calls_today: int = 0
    max_calls_per_day: int = 12      # ~$30-50/month at sonar-pro pricing
    estimated_cost_per_call: float = 0.15  # conservative estimate
    daily_budget_usd: float = 2.00
    last_reset: float = field(default_factory=time.time)

    @property
    def budget_remaining(self) -> float:
        return self.daily_budget_usd - (self.calls_today * self.estimated_cost_per_call)

    def can_call(self) -> bool:
        self._maybe_reset()
        return self.calls_today < self.max_calls_per_day

    def record_call(self) -> None:
        self._maybe_reset()
        self.calls_today += 1

    def _maybe_reset(self) -> None:
        if time.time() - self.last_reset > 86400:
            self.calls_today = 0
            self.last_reset = time.time()


class SentimentService:
    """Standalone service that periodically refreshes sentiment cache.

    Supports both live API refresh (Google Gemini 3.8 Flash / Perplexity)
    and forensic institutional research dossier ingestion.
    """

    def __init__(
        self,
        symbols: list[str] | None = None,
        interval_hours: float = 8.0,  # 8 hours = 3 times a day (00:00, 08:00, 16:00 UTC)
        mode: str = "auto",
        cache: SentimentCache | None = None,
        redis_url: str | None = None,
        gemini_client: GeminiClient | None = None,
    ) -> None:
        self.symbols = symbols or DEFAULT_SYMBOLS
        env_interval = os.getenv("SENTIMENT_INTERVAL_HOURS")
        if env_interval:
            interval_hours = float(env_interval)
        self.interval_seconds = interval_hours * 3600
        self.mode = mode.lower().strip()

        if cache is not None:
            # Use the injected cache (e.g. from AI service's shared singleton)
            self.cache = cache
            self._owns_cache = False
        else:
            # Create our own cache (standalone mode)
            self.cache = SentimentCache(
                redis_url=redis_url or os.getenv("REDIS_URL") or settings.redis_url,
            )
            self._owns_cache = True

        self.cost_tracker = CostTracker(
            max_calls_per_day=int(os.getenv("SENTIMENT_MAX_CALLS", "45")),  # 15 calls * 3 times a day = 45 calls/day
            daily_budget_usd=float(os.getenv("SENTIMENT_DAILY_BUDGET", "2.0")),
        )

        self.gemini_client = gemini_client if gemini_client is not None else GeminiClient()
        self.dossier_parser = DossierParser(client=self.gemini_client)

    def _resolve_mode(self) -> str:
        """Resolve effective mode as intraday or overnight.

        Crypto markets trade 24/7. `auto` alternates between
        intraday (normal research) and overnight (12h rolling briefing)
        based on a simple time-of-day heuristic in UTC.
        """
        if self.mode in {"intraday", "overnight"}:
            return self.mode

        # Crypto is 24/7 — use UTC hours to alternate modes
        now_utc = datetime.now(tz=ZoneInfo("UTC"))
        # Overnight briefing runs 00:00-06:00 UTC; intraday otherwise
        if 0 <= now_utc.hour < 6:
            return "overnight"
        return "intraday"

    async def start(self) -> None:
        """Connect cache and begin refresh loop."""
        if self._owns_cache:
            await self.cache.connect()
        logger.info(
            "Sentiment Service started — tracking %s, refresh every %.0fh",
            self.symbols,
            self.interval_seconds / 3600,
        )

        while True:
            await self.refresh_all()
            logger.info(
                "Next refresh in %.0f hours", self.interval_seconds / 3600
            )
            await asyncio.sleep(self.interval_seconds)

    async def refresh_all(self) -> dict[str, bool]:
        """Refresh sentiment for all tracked symbols.

        Returns dict of {symbol: success}.
        """
        results = {}
        for symbol in self.symbols:
            success = await self.refresh_symbol(symbol)
            results[symbol] = success
            # Small delay between calls to avoid rate limiting
            await asyncio.sleep(2)

        succeeded = sum(1 for v in results.values() if v)
        logger.info(
            "Sentiment refresh complete: %d/%d succeeded",
            succeeded,
            len(results),
        )

        mode = self._resolve_mode()
        if mode == "overnight":
            import os
            parts = []
            for symbol in self.symbols:
                cached = await self.cache.get(symbol)
                if cached:
                    parts.append(f"**{symbol}**: {cached.get('summary', 'N/A')}")
            briefing = "\n\n".join(parts) if parts else "_No overnight data available._"

            user_id = os.environ.get("SWARM_USER_ID", "system")
            if hasattr(self.cache, "_redis") and self.cache._redis:
                await self.cache._redis.set(
                    f"morning_briefing:{user_id}",
                    briefing,
                    ex=86400,  # 24h TTL
                )
                logger.info("Morning briefing written for user=%s (%d chars)", user_id, len(briefing))

        return results

    async def refresh_symbol(self, symbol: str) -> bool:
        """Refresh sentiment for one symbol via Gemini 3.8 Flash or Perplexity."""
        mode = self._resolve_mode()

        # 1. Try Gemini 3.8 Flash Recursive Deep Research (Budget: max 15 LLM API calls, 100% Free)
        if self.gemini_client.is_configured:
            try:
                from quantioa.services.sentiment.deep_research.orchestrator import DeepResearchOrchestrator

                logger.info(
                    "Executing 15-call recursive deep research for %s via Gemini (%s)...",
                    symbol,
                    self.gemini_client.model,
                )
                orchestrator = DeepResearchOrchestrator(
                    client=self.gemini_client,
                    cache=self.cache,
                )
                res = await orchestrator.execute_session(symbol=symbol, max_api_calls=15)
                logger.info(
                    "✓ %s recursive deep research cached to Redis (Score: %.2f, LLM calls: %s, Invalidation: %s)",
                    symbol,
                    res.get("score"),
                    res.get("_llm_api_calls", 15),
                    res.get("invalidation_price"),
                )
                return True
            except Exception as e:
                logger.warning(
                    "Gemini recursive deep research failed for %s (%s), trying single prompt fallback",
                    symbol,
                    e,
                )
                try:
                    cc_sys = sent_prompts.SYSTEM if mode == "intraday" else sent_prompts.SYSTEM_OVERNIGHT
                    cc_usr = (
                        sent_prompts.user_prompt(symbol)
                        if mode == "intraday"
                        else sent_prompts.user_prompt_overnight(symbol)
                    )
                    parsed = await self.gemini_client.generate_json([
                        {"role": "system", "content": cc_sys},
                        {"role": "user", "content": cc_usr},
                    ])
                    data = {
                        "score": float(parsed.get("score", 0.0)),
                        "summary": str(parsed.get("summary", "")),
                        "headlines": parsed.get("headlines", []),
                        "confidence": float(parsed.get("confidence", 0.85)),
                        "risks": parsed.get("risks", []),
                        "catalysts": parsed.get("catalysts", []),
                        "detailed_analysis": str(parsed.get("detailed_analysis", "")),
                        "factors": self._extract_factors(parsed),
                        "source": "gemini_3.8_flash",
                        "model": self.gemini_client.model,
                        "mode": mode,
                    }
                    await self.cache.store(symbol, data)
                    return True
                except Exception as fallback_e:
                    logger.warning("Gemini fallback also failed: %s", fallback_e)

        # 2. Perplexity fallback
        if not self.cost_tracker.can_call():
            logger.warning(
                "Skipping Perplexity call for %s: Daily budget exhausted (%d/%d calls used)",
                symbol,
                self.cost_tracker.calls_today,
                self.cost_tracker.max_calls_per_day,
            )
            return False

        logger.info(
            "Refreshing sentiment for %s via Perplexity... (Budget remaining: ~$%.2f)",
            symbol,
            self.cost_tracker.budget_remaining,
        )

        try:
            raw = await sentiment_query(
                prompt=(
                    sent_prompts.user_prompt(symbol)
                    if mode == "intraday"
                    else sent_prompts.user_prompt_overnight(symbol)
                ),
                system_prompt=(
                    sent_prompts.SYSTEM
                    if mode == "intraday"
                    else sent_prompts.SYSTEM_OVERNIGHT
                ),
            )

            self.cost_tracker.record_call()

            logger.info(
                "Perplexity raw response for %s (%d chars): %s",
                symbol,
                len(raw),
                raw[:200],
            )

            # Try to parse structured JSON response
            parsed = self._parse_response(raw)

            # Ensure required fields with defaults
            data = {
                "score": float(parsed.get("score", 0.0)),
                "summary": str(parsed.get("summary", raw[:500])),
                "headlines": parsed.get("headlines", []),
                "confidence": float(parsed.get("confidence", 0.5)),
                "risks": parsed.get("risks", []),
                "catalysts": parsed.get("catalysts", []),
                "detailed_analysis": str(parsed.get("detailed_analysis", "")),
                "factors": self._extract_factors(parsed),
                "source": "perplexity_sonar_pro",
                "model": settings.perplexity_model,
                "mode": mode,
            }

            await self.cache.store(symbol, data)
            logger.info(
                "✓ %s sentiment cached (score: %.2f, confidence: %.2f)",
                symbol,
                data["score"],
                data["confidence"],
            )
            return True

        except Exception as e:
            logger.error("✗ Failed to refresh %s: %s", symbol, e, exc_info=True)
            return False

    async def ingest_dossier(
        self,
        symbol: str,
        dossier_text: str,
        archive_path: str | None = None,
    ) -> dict[str, Any]:
        """Ingest and forensically audit an institutional research dossier.

        Extracts 5 canonical factors, invalidation price, catalysts, and risks,
        commits to Redis cache with 6h TTL, and archives the markdown file.
        """
        if self._owns_cache and not self.cache._connected:
            await self.cache.connect()

        parsed = await self.dossier_parser.parse_dossier(dossier_text, symbol=symbol)

        # Store in Redis/memory cache
        await self.cache.store(symbol, parsed)
        logger.info(
            "✓ Institutional dossier ingested for %s (Score: %.2f, Invalidation: %s)",
            symbol,
            parsed.get("score", 0.0),
            parsed.get("invalidation_price"),
        )

        # Archive dossier markdown file
        save_dir = Path("datasets/sentiment_research")
        save_dir.mkdir(parents=True, exist_ok=True)
        if archive_path:
            out_file = Path(archive_path)
        else:
            ts = int(time.time())
            sym_clean = symbol.replace("/", "_").replace(":", "_")
            out_file = save_dir / f"{sym_clean}_{ts}.md"

        try:
            out_file.write_text(dossier_text, encoding="utf-8")
            parsed["_archived_file"] = str(out_file)
            logger.info("Archived dossier to %s", out_file)
        except Exception as e:
            logger.warning("Could not archive dossier to %s: %s", out_file, e)

        return parsed

    async def ingest_dossier_file(
        self,
        file_path: str | Path,
        symbol: str | None = None,
    ) -> dict[str, Any]:
        """Ingest a dossier from an existing local file."""
        p = Path(file_path)
        if not p.exists():
            raise FileNotFoundError(f"Dossier file not found: {file_path}")

        text = p.read_text(encoding="utf-8")
        if not symbol:
            name = p.stem.upper()
            if "BTC" in name:
                symbol = "BTC/USDC:USDC"
            elif "ETH" in name:
                symbol = "ETH/USDC:USDC"
            elif "SOL" in name:
                symbol = "SOL/USDC:USDC"
            else:
                symbol = "BTC/USDC:USDC"

        return await self.ingest_dossier(symbol, text, archive_path=str(p))

    async def run_deep_research(self, symbol: str = "BTC/USDC:USDC") -> dict[str, Any]:
        """Execute autonomous recursive multi-hop deep research for a symbol."""
        from quantioa.services.sentiment.deep_research.orchestrator import DeepResearchOrchestrator

        if self._owns_cache and not self.cache._connected:
            await self.cache.connect()

        orchestrator = DeepResearchOrchestrator(
            client=self.gemini_client,
            cache=self.cache,
        )
        return await orchestrator.execute_session(symbol=symbol)

    @staticmethod
    def _parse_response(raw: str) -> dict:
        """Parse the LLM response as JSON, handling common formatting issues."""
        if not raw or not isinstance(raw, str):
            return {"score": 0.0, "summary": str(raw), "confidence": 0.3}

        text = raw.strip()

        # Strip markdown code fences if present
        if text.startswith("```"):
            # Remove opening fence (```json or ```)
            first_newline = text.index("\n") if "\n" in text else len(text)
            text = text[first_newline + 1 :]
            # Remove closing fence
            if text.rstrip().endswith("```"):
                text = text.rstrip()[:-3].rstrip()

        # Try direct JSON parse
        try:
            return json.loads(text)
        except (json.JSONDecodeError, TypeError):
            pass

        # Try to find JSON object in the text
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except (json.JSONDecodeError, TypeError):
                pass

        # Fallback: wrap raw text as summary
        logger.warning("Could not parse Perplexity response as JSON, wrapping as text")
        return {
            "score": 0.0,
            "summary": text[:500],
            "headlines": [],
            "confidence": 0.3,
        }

    @staticmethod
    def _extract_factors(parsed: dict) -> dict:
        """Extract multi-dimensional factor scores safely."""
        factors = parsed.get("factors")
        if not isinstance(factors, dict):
            return {}

        def _safe_float(v: dict | float | str | None) -> float:
            if isinstance(v, dict):
                return float(v.get("score", 0.0))
            if v is None:
                return 0.0
            try:
                return float(v)
            except (ValueError, TypeError):
                return 0.0

        return {
            "on_chain_flows": {"score": _safe_float(factors.get("on_chain_flows"))},
            "global_macro": {"score": _safe_float(factors.get("global_macro"))},
            "regulatory": {"score": _safe_float(factors.get("regulatory"))},
            "defi_ecosystem": {"score": _safe_float(factors.get("defi_ecosystem"))},
            "derivatives_positioning": {"score": _safe_float(factors.get("derivatives_positioning"))},
        }

    async def refresh_once(self) -> None:
        """One-shot refresh (no loop)."""
        if self._owns_cache:
            await self.cache.connect()
        await self.refresh_all()


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    interval = float(os.getenv("SENTIMENT_INTERVAL_HOURS", "6"))
    symbols_env = os.getenv("SENTIMENT_SYMBOLS", "")
    symbols = [s.strip() for s in symbols_env.split(",") if s.strip()] or None
    mode = os.getenv("SENTIMENT_MODE", "auto")

    service = SentimentService(
        symbols=symbols,
        interval_hours=interval,
        mode=mode,
    )

    if "--once" in sys.argv:
        print("Running one-shot sentiment refresh...")
        await service.refresh_once()
        print("Done.")
    else:
        print(f"Starting Sentiment Service (refresh every {interval}h)")
        await service.start()


if __name__ == "__main__":
    asyncio.run(main())
