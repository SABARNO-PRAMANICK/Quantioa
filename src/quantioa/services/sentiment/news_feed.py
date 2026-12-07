"""
Shared, free multi-source news layer with materiality gating.

Aggregates worldwide news from keyless sources (crypto RSS, Google News RSS,
GDELT 2.0 DOC API) and scores every item with a local finance lexicon.

The critical design point: **relevance/materiality gating**. The world produces
bad news constantly, but irrelevant headlines must not move a trading decision.
Only *asset/market-material* items are allowed to influence sentiment; everything
else is surfaced as context (and counted as noise) but excluded from scores.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time

import httpx

from quantioa.services.sentiment.deep_research.search_provider import (
    GOOGLE_NEWS_TOPICS,
    SearchProvider,
)
from quantioa.services.sentiment.lexicon import score_text, tone_label

logger = logging.getLogger(__name__)

# Vocabulary that makes a headline *material* to crypto/macro trading, with
# relative weights. Generic war/politics/sports without these gets ~0 relevance.
RELEVANCE_TERMS: dict[str, float] = {
    "crypto": 1.0, "bitcoin": 1.0, "btc": 1.0, "ethereum": 1.0, "ether": 1.0,
    "solana": 1.0, "altcoin": 0.9, "stablecoin": 0.9, "usdt": 0.8, "usdc": 0.8,
    "blockchain": 0.8, "defi": 0.8, "exchange": 0.7, "binance": 0.8, "coinbase": 0.8,
    "hyperliquid": 0.9, "etf": 0.8, "halving": 0.9, "mining": 0.6,
    "sec": 0.8, "cftc": 0.8, "regulation": 0.7, "regulatory": 0.7, "mica": 0.7,
    "sanctions": 0.6, "lawsuit": 0.6, "settlement": 0.5,
    "federal reserve": 0.9, "fed": 0.8, "fomc": 0.9, "inflation": 0.8, "cpi": 0.8,
    "interest rate": 0.8, "rate hike": 0.9, "rate cut": 0.9, "yields": 0.7,
    "treasury": 0.6, "dxy": 0.8, "dollar index": 0.8, "recession": 0.8,
    "liquidity": 0.7, "risk-off": 0.8, "risk-on": 0.8, "vix": 0.7, "tariff": 0.6,
    "hack": 0.9, "exploit": 0.9, "breach": 0.7, "bankruptcy": 0.9, "insolvency": 0.9,
    "liquidation": 0.8, "delisting": 0.7, "outage": 0.6, "halt": 0.6,
}

_GEOPOLITICAL_TERMS = (
    "sanction", "war", "conflict", "geopolit", "tariff", "missile",
    "strike", "invasion", "treaty", "embargo", "escalat",
)

MATERIALITY_THRESHOLD = 0.5

GEO_QUERY = "(geopolitics OR sanctions OR conflict OR tariffs)"


def is_geopolitical(text: str) -> bool:
    lowered = (text or "").lower()
    return any(term in lowered for term in _GEOPOLITICAL_TERMS)


def relevance(text: str) -> float:
    """0..1 materiality score — how much a headline can matter to crypto/macro."""
    lowered = (text or "").lower()
    if not lowered:
        return 0.0
    score = 0.0
    for term, weight in RELEVANCE_TERMS.items():
        if term in lowered:
            score += weight
    return round(min(1.0, score), 3)


def dedupe_articles(articles: list[dict]) -> list[dict]:
    """Drop near-duplicate headlines across sources (normalized-title key)."""
    seen: set[str] = set()
    out: list[dict] = []
    for a in articles:
        key = re.sub(r"[^a-z0-9]", "", (a.get("title") or "").lower())[:80]
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(a)
    return out


async def fetch_market_context() -> dict:
    """Free macro context: Crypto Fear & Greed + CoinGecko BTC dominance."""
    ctx: dict = {}
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.get("https://api.alternative.me/fng/?limit=1")
            if r.status_code == 200:
                rows = r.json().get("data", [])
                if rows:
                    ctx["fear_greed"] = int(rows[0].get("value", 50))
                    ctx["fear_greed_label"] = rows[0].get("value_classification", "Neutral")
    except Exception as e:
        logger.debug("Fear & Greed fetch failed: %s", e)
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.get("https://api.coingecko.com/api/v3/global")
            if r.status_code == 200:
                d = r.json().get("data", {})
                btc_dom = d.get("market_cap_percentage", {}).get("btc", 0.0)
                ctx["btc_dominance"] = round(float(btc_dom), 2)
                ctx["total_market_cap_usd"] = float(d.get("total_market_cap", {}).get("usd", 0.0))
    except Exception as e:
        logger.debug("CoinGecko global fetch failed: %s", e)
    return ctx


async def aggregate_news(keywords: list[str] | None = None, limit: int = 60) -> dict:
    """Fetch + score all free sources. Returns {articles, global, timestamp}."""
    provider = SearchProvider()
    tasks = [
        provider.fetch_rss_headlines(keywords),
        provider.fetch_gdelt_articles(GEO_QUERY, 25),
        *[provider.fetch_google_news(q, 10) for _, q in GOOGLE_NEWS_TOPICS],
        fetch_market_context(),
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    collected: list[dict] = []
    for batch in results[: 1 + 1 + len(GOOGLE_NEWS_TOPICS)]:
        if isinstance(batch, list):
            collected.extend(batch)
    market = results[-1] if isinstance(results[-1], dict) else {}

    for a in collected:
        text = f"{a.get('title', '')} {a.get('snippet', '')}"
        a["tone"] = score_text(text)
        a["tone_label"] = tone_label(a["tone"])
        a["relevance"] = relevance(text)
        a["material"] = a["relevance"] >= MATERIALITY_THRESHOLD
        a["geopolitical"] = is_geopolitical(text)

    articles = dedupe_articles(collected)
    articles.sort(key=lambda a: a.get("published") or "", reverse=True)

    material = [a for a in articles if a["material"]]
    tones = [a["tone"] for a in material]
    tone_avg = round(sum(tones) / len(tones), 3) if tones else 0.0
    fg = market.get("fear_greed")
    fg_norm = ((fg - 50) / 50.0) if isinstance(fg, (int, float)) else 0.0
    geo_score = round(0.7 * tone_avg + 0.3 * fg_norm, 3)

    return {
        "articles": articles,
        "global": {
            "geo_score": geo_score,
            "tone_avg": tone_avg,
            "tone_label": tone_label(tone_avg),
            "article_count": len(articles),
            "material_count": len(material),
            "noise_count": len(articles) - len(material),
            "positive": sum(1 for t in tones if t > 0.1),
            "negative": sum(1 for t in tones if t < -0.1),
            "geopolitical_count": sum(1 for a in articles if a["geopolitical"]),
            "fear_greed": fg,
            "fear_greed_label": market.get("fear_greed_label"),
            "btc_dominance": market.get("btc_dominance"),
            "total_market_cap_usd": market.get("total_market_cap_usd"),
        },
        "timestamp": time.time(),
    }


def asset_relevant_news(articles: list[dict], symbol: str, limit: int = 10) -> list[dict]:
    """Material items most likely to move THIS asset — what the LLM should read.

    Requires materiality; prioritises items mentioning the base asset, then
    macro/regulatory items, ranked by relevance × |tone|.
    """
    base = symbol.split("/")[0].upper() if symbol else ""
    alias = {"BTC": "btc", "ETH": "eth", "SOL": "sol"}.get(base, base.lower())

    def score(a: dict) -> float:
        text = f"{a.get('title', '')} {a.get('snippet', '')}".lower()
        asset_hit = 1.0 if alias and alias in text else 0.0
        macro_terms = (
            "fed", "macro", "inflation", "rate", "yield", "dxy", "etf", "regulation", "sec",
        )
        macro_hit = 1.0 if any(k in text for k in macro_terms) else 0.0
        weight = a.get("relevance", 0.0) * (0.5 + abs(a.get("tone", 0.0)))
        return (asset_hit * 2.0 + macro_hit) * weight

    ranked = sorted((a for a in articles if a.get("material")), key=score, reverse=True)
    return ranked[:limit]
