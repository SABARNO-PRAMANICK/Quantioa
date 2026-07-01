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
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from quantioa.config import settings
from quantioa.llm.client import sentiment_query
from quantioa.prompts import sentiment as sent_prompts
from quantioa.services.sentiment.cache import SentimentCache

logger = logging.getLogger(__name__)

# Symbols to track sentiment for
DEFAULT_SYMBOLS = ["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC"]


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

    This is the ONLY component that calls Perplexity Sonar Pro.
    """

    def __init__(
        self,
        symbols: list[str] | None = None,
        interval_hours: float = 6.0,
        mode: str = "auto",
        cache: SentimentCache | None = None,
        redis_url: str | None = None,
    ) -> None:
        self.symbols = symbols or DEFAULT_SYMBOLS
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
            max_calls_per_day=int(os.getenv("SENTIMENT_MAX_CALLS", "12")),
            daily_budget_usd=float(os.getenv("SENTIMENT_DAILY_BUDGET", "2.0")),
        )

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
        """Call Perplexity and cache the result for one symbol."""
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

        mode = self._resolve_mode()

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
