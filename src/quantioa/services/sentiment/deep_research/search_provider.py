"""
Search Provider for Quantioa Deep Research Engine.

Aggregates:
1. DuckDuckGo text/news search for real-time web retrieval.
2. Curated crypto RSS feeds (CoinDesk, Cointelegraph, Decrypt, Bitcoin Magazine).
3. Public macroeconomic and sentiment endpoints (Alternative.me Fear & Greed).
4. CoinGecko public market metrics.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Dict, List, Optional
import httpx

try:
    from duckduckgo_search import DDGS
    _DDGS_AVAILABLE = True
except ImportError:
    _DDGS_AVAILABLE = False

try:
    import feedparser
    _FEEDPARSER_AVAILABLE = True
except ImportError:
    _FEEDPARSER_AVAILABLE = False

logger = logging.getLogger(__name__)

RSS_FEEDS = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("TheBlock", "https://www.theblock.co/rss.xml"),
    ("Blockworks", "https://blockworks.co/feed"),
    ("Decrypt", "https://decrypt.co/feed"),
    ("BitcoinMagazine", "https://bitcoinmagazine.com/feed"),
]

# Free worldwide/geopolitical + macro queries pulled through Google News RSS.
GOOGLE_NEWS_TOPICS = [
    ("World", "geopolitics OR sanctions OR conflict OR war"),
    ("Macro", "federal reserve OR inflation OR interest rates"),
    ("Crypto", "bitcoin OR ethereum OR solana OR crypto regulation"),
]


class SearchProvider:
    """Multi-source async retrieval provider for deep research probing."""

    def __init__(self, timeout_seconds: float = 8.0) -> None:
        self.timeout = timeout_seconds

    async def search_web(self, query: str, max_results: int = 5) -> List[Dict[str, str]]:
        """Search the live web using DuckDuckGo."""
        results: List[Dict[str, str]] = []
        if not _DDGS_AVAILABLE:
            logger.warning("duckduckgo_search not installed; returning empty web search")
            return results

        def _do_search():
            try:
                with DDGS() as ddgs:
                    raw = list(ddgs.text(query, max_results=max_results))
                    return raw
            except Exception as e:
                logger.warning("DuckDuckGo search error for '%s': %s", query, e)
                return []

        try:
            raw_results = await asyncio.to_thread(_do_search)
            for r in raw_results:
                title = r.get("title", "")
                snippet = r.get("body", "")
                href = r.get("href", "")
                if title or snippet:
                    results.append({
                        "title": str(title),
                        "snippet": str(snippet),
                        "url": str(href),
                        "source": "Web / DDG",
                    })
        except Exception as e:
            logger.warning("Error running web search for '%s': %s", query, e)

        return results

    async def fetch_rss_headlines(self, symbol_keywords: Optional[List[str]] = None) -> List[Dict[str, str]]:
        """Fetch and filter latest headlines from top crypto news RSS feeds."""
        items: List[Dict[str, str]] = []
        if not _FEEDPARSER_AVAILABLE:
            return items

        keywords = [k.lower() for k in (symbol_keywords or ["btc", "bitcoin", "crypto", "etf", "fed", "sec"])]

        def _fetch_all_feeds():
            found = []
            for name, url in RSS_FEEDS:
                try:
                    feed = feedparser.parse(url)
                    for entry in feed.entries[:8]:
                        title = getattr(entry, "title", "")
                        summary = getattr(entry, "summary", "")
                        link = getattr(entry, "link", "")
                        text_to_check = f"{title} {summary}".lower()
                        if any(k in text_to_check for k in keywords):
                            published = str(getattr(entry, "published", "") or "")
                            clean_summary = re.sub(r"<[^>]+>", "", summary).strip()
                            found.append({
                                "title": title,
                                "snippet": clean_summary[:300],
                                "url": link,
                                "source": name,
                                "published": published,
                            })
                except Exception as ex:
                    logger.debug("Failed parsing RSS feed %s: %s", name, ex)
            return found

        try:
            items = await asyncio.to_thread(_fetch_all_feeds)
        except Exception as e:
            logger.warning("Error fetching RSS feeds: %s", e)

        return items[:15]

    async def fetch_google_news(self, query: str, max_items: int = 12) -> List[Dict[str, str]]:
        """Free worldwide news via Google News RSS (no API key)."""
        if not _FEEDPARSER_AVAILABLE:
            return []
        url = "https://news.google.com/rss/search"
        params = {"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                text = resp.text
        except Exception as e:
            logger.debug("Google News fetch failed for '%s': %s", query, e)
            return []

        import feedparser

        feed = feedparser.parse(text)
        items: List[Dict[str, str]] = []
        for entry in feed.entries[:max_items]:
            summary = getattr(entry, "summary", "")
            items.append({
                "title": str(getattr(entry, "title", "")),
                "snippet": re.sub(r"<[^>]+>", "", summary).strip()[:300],
                "url": str(getattr(entry, "link", "")),
                "source": "Google News",
                "published": str(getattr(entry, "published", "") or ""),
            })
        return items

    async def fetch_gdelt_articles(self, query: str, max_records: int = 25) -> List[Dict[str, Any]]:
        """Free global news via the GDELT 2.0 DOC API (no API key).

        GDELT is occasionally flaky (empty 200s), so we retry once and degrade to
        an empty list rather than failing the caller.
        """
        url = "https://api.gdeltproject.org/api/v2/doc/doc"
        params = {
            "query": query,
            "mode": "artlist",
            "maxrecords": max_records,
            "format": "json",
            "sort": "datedesc",
        }
        data = None
        for _ in range(2):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.get(url, params=params)
                    if resp.status_code != 200 or not resp.text.strip():
                        continue
                    data = resp.json()
                break
            except Exception as e:
                logger.debug("GDELT fetch failed for '%s': %s", query, e)

        if not isinstance(data, dict):
            return []

        out: List[Dict[str, Any]] = []
        for a in data.get("articles", []):
            out.append({
                "title": str(a.get("title", "")),
                "snippet": "",
                "url": str(a.get("url", "")),
                "source": str(a.get("domain", "GDELT")),
                "published": str(a.get("seendate", "") or ""),
                "country": str(a.get("sourcecountry", "") or ""),
                "language": str(a.get("language", "") or ""),
            })
        return out

    async def fetch_fear_and_greed(self) -> Dict[str, Any]:
        """Fetch Alternative.me Fear and Greed index."""
        url = "https://api.alternative.me/fng/?limit=3"
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    entries = data.get("data", [])
                    if entries:
                        current = entries[0]
                        return {
                            "value": int(current.get("value", 50)),
                            "classification": str(current.get("value_classification", "Neutral")),
                            "timestamp": current.get("timestamp"),
                            "source": "Alternative.me",
                        }
        except Exception as e:
            logger.debug("Could not fetch Fear & Greed index: %s", e)

        return {"value": 50, "classification": "Neutral", "source": "Fallback"}

    async def fetch_live_quantitative_metrics(self, symbol: str) -> Dict[str, Any]:
        """Query direct public financial endpoints for ground-truth quantitative data.
        
        Zero search queries; sub-second live REST endpoints:
        - Binance Futures: funding rate (8h), 24h ticker, open interest, 1h/4h returns
        - Hyperliquid: 1h funding rate, mark price, open interest
        - Yahoo Finance: US 10Y Treasury Yield (^TNX), US Dollar Index (DX-Y.NYB), BlackRock IBIT
        - Alternative.me: Fear & Greed index
        - Mempool.space: Bitcoin network fee pressure (sat/vB)
        """
        clean_base = symbol.split("/")[0].upper()
        binance_sym = f"{clean_base}USDT"
        metrics: Dict[str, Any] = {
            "symbol": symbol,
            "base_asset": clean_base,
            "timestamp": time.time(),
        }

        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "application/json"}

        async with httpx.AsyncClient(headers=headers, timeout=self.timeout) as client:
            # 1. Binance Futures Ticker, Funding, OI, Klines
            try:
                t_resp, f_resp, oi_resp, k_resp = await asyncio.gather(
                    client.get(f"https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={binance_sym}"),
                    client.get(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={binance_sym}&limit=1"),
                    client.get(f"https://fapi.binance.com/fapi/v1/openInterest?symbol={binance_sym}"),
                    client.get(f"https://fapi.binance.com/fapi/v1/klines?symbol={binance_sym}&interval=1h&limit=5"),
                    return_exceptions=True,
                )
                if not isinstance(t_resp, Exception) and t_resp.status_code == 200:
                    t_data = t_resp.json()
                    last_price = float(t_data.get("lastPrice", 0.0))
                    ret_24h = float(t_data.get("priceChangePercent", 0.0))
                    vol_24h = float(t_data.get("quoteVolume", 0.0))
                    high_24h = float(t_data.get("highPrice", 0.0))
                    low_24h = float(t_data.get("lowPrice", 0.0))

                    rate_8h = 0.0
                    if not isinstance(f_resp, Exception) and f_resp.status_code == 200:
                        f_list = f_resp.json()
                        if f_list:
                            rate_8h = float(f_list[0].get("fundingRate", 0.0))

                    oi_usd = 0.0
                    oi_coins = 0.0
                    if not isinstance(oi_resp, Exception) and oi_resp.status_code == 200:
                        oi_data = oi_resp.json()
                        oi_coins = float(oi_data.get("openInterest", 0.0))
                        oi_usd = round(oi_coins * last_price, 0)

                    ret_1h = 0.0
                    ret_4h = 0.0
                    if not isinstance(k_resp, Exception) and k_resp.status_code == 200:
                        k_list = k_resp.json()
                        if len(k_list) >= 2:
                            p_1h = float(k_list[-2][4])
                            if p_1h > 0:
                                ret_1h = round(((last_price - p_1h) / p_1h) * 100, 2)
                        if len(k_list) >= 5:
                            p_4h = float(k_list[0][4])
                            if p_4h > 0:
                                ret_4h = round(((last_price - p_4h) / p_4h) * 100, 2)

                    metrics["binance_derivatives"] = {
                        "last_price": last_price,
                        "ret_1h_pct": ret_1h,
                        "ret_4h_pct": ret_4h,
                        "ret_24h_pct": ret_24h,
                        "high_24h": high_24h,
                        "low_24h": low_24h,
                        "volume_24h_usd": vol_24h,
                        "funding_rate_8h": rate_8h,
                        "funding_rate_annualized_pct": round(rate_8h * 3 * 365 * 100, 2),
                        "open_interest_coins": oi_coins,
                        "open_interest_usd": oi_usd,
                    }
            except Exception as e:
                logger.debug("Binance quantitative fetch error: %s", e)

            # 2. Hyperliquid Futures Context
            try:
                hl_resp = await client.post(
                    "https://api.hyperliquid.xyz/info",
                    json={"type": "metaAndAssetCtxs"},
                )
                if hl_resp.status_code == 200:
                    hl_data = hl_resp.json()
                    universe = hl_data[0].get("universe", [])
                    contexts = hl_data[1]
                    matching_idx = [i for i, a in enumerate(universe) if a.get("name") == clean_base]
                    if matching_idx:
                        ctx = contexts[matching_idx[0]]
                        hl_1h_rate = float(ctx.get("funding", 0.0))
                        metrics["hyperliquid_derivatives"] = {
                            "mark_price": float(ctx.get("markPx", 0.0)),
                            "funding_rate_1h": hl_1h_rate,
                            "funding_rate_annualized_pct": round(hl_1h_rate * 24 * 365 * 100, 2),
                            "open_interest": float(ctx.get("openInterest", 0.0)),
                        }
            except Exception as e:
                logger.debug("Hyperliquid quantitative fetch error: %s", e)

            # 3. Yahoo Finance Macro Yields & DXY
            try:
                tnx_resp, dxy_resp, ibit_resp = await asyncio.gather(
                    client.get("https://query1.finance.yahoo.com/v8/finance/chart/%5ETNX?interval=1d&range=5d"),
                    client.get("https://query1.finance.yahoo.com/v8/finance/chart/DX-Y.NYB?interval=1d&range=5d"),
                    client.get("https://query1.finance.yahoo.com/v8/finance/chart/IBIT?interval=1d&range=5d"),
                    return_exceptions=True,
                )
                macro_dict: Dict[str, Any] = {}
                if not isinstance(tnx_resp, Exception) and tnx_resp.status_code == 200:
                    tnx_meta = tnx_resp.json()["chart"]["result"][0]["meta"]
                    macro_dict["us_10y_yield_pct"] = tnx_meta.get("regularMarketPrice")

                if not isinstance(dxy_resp, Exception) and dxy_resp.status_code == 200:
                    dxy_meta = dxy_resp.json()["chart"]["result"][0]["meta"]
                    macro_dict["us_dollar_index_dxy"] = dxy_meta.get("regularMarketPrice")

                if not isinstance(ibit_resp, Exception) and ibit_resp.status_code == 200:
                    ibit_meta = ibit_resp.json()["chart"]["result"][0]["meta"]
                    ibit_curr = ibit_meta.get("regularMarketPrice")
                    ibit_prev = ibit_meta.get("chartPreviousClose")
                    if ibit_curr and ibit_prev:
                        macro_dict["blackrock_ibit_usd"] = ibit_curr
                        macro_dict["blackrock_ibit_1d_return_pct"] = round(((ibit_curr - ibit_prev) / ibit_prev) * 100, 2)

                if macro_dict:
                    metrics["macro_sovereign"] = macro_dict
            except Exception as e:
                logger.debug("Yahoo Finance macro fetch error: %s", e)

            # 4. Sentiment & On-Chain Fee Pressure
            try:
                fng_resp, fee_resp = await asyncio.gather(
                    client.get("https://api.alternative.me/fng/?limit=1"),
                    client.get("https://mempool.space/api/v1/fees/recommended"),
                    return_exceptions=True,
                )
                if not isinstance(fng_resp, Exception) and fng_resp.status_code == 200:
                    fng_item = fng_resp.json().get("data", [{}])[0]
                    metrics["sentiment"] = {
                        "fear_and_greed_score": int(fng_item.get("value", 50)),
                        "classification": fng_item.get("value_classification", "Neutral"),
                    }
                if not isinstance(fee_resp, Exception) and fee_resp.status_code == 200:
                    fees = fee_resp.json()
                    metrics["on_chain_congestion"] = {
                        "mempool_fast_fee_sat_vb": fees.get("fastestFee"),
                        "mempool_half_hour_fee_sat_vb": fees.get("halfHourFee"),
                    }
            except Exception as e:
                logger.debug("Sentiment/On-Chain fetch error: %s", e)

        return metrics

    def format_quantitative_summary(self, metrics: Dict[str, Any]) -> str:
        """Format live quantitative metrics into a high-density Markdown Ground Truth table."""
        lines = ["# VERIFIED REAL-TIME MARKET MICROSTRUCTURE (ZERO-DRIFT GROUND TRUTH)"]
        
        # 1. Price & Tape
        b_deriv = metrics.get("binance_derivatives", {})
        if b_deriv:
            lines.append("## INTRADAY TAPE & PERPETUAL DERIVATIVES")
            lines.append(f"- **Current Spot/Mark Price:** ${b_deriv.get('last_price', 0):,.2f}")
            lines.append(
                f"- **Returns:** 1h: {b_deriv.get('ret_1h_pct', 0.0):+0.2f}% | "
                f"4h: {b_deriv.get('ret_4h_pct', 0.0):+0.2f}% | "
                f"24h: {b_deriv.get('ret_24h_pct', 0.0):+0.2f}%"
            )
            lines.append(f"- **24h Range:** ${b_deriv.get('low_24h', 0):,.2f} – ${b_deriv.get('high_24h', 0):,.2f}")
            lines.append(f"- **24h Volume (Binance):** ${b_deriv.get('volume_24h_usd', 0):,.0f}")
            lines.append(
                f"- **Binance 8h Funding Rate:** {b_deriv.get('funding_rate_8h', 0):.6f} "
                f"({b_deriv.get('funding_rate_annualized_pct', 0):+0.2f}% annualized)"
            )
            lines.append(
                f"- **Binance Open Interest:** {b_deriv.get('open_interest_coins', 0):,.1f} {metrics.get('base_asset')} "
                f"(${b_deriv.get('open_interest_usd', 0):,.0f} USD)"
            )

        hl_deriv = metrics.get("hyperliquid_derivatives", {})
        if hl_deriv:
            lines.append(
                f"- **Hyperliquid 1h Funding Rate:** {hl_deriv.get('funding_rate_1h', 0):.8f} "
                f"({hl_deriv.get('funding_rate_annualized_pct', 0):+0.2f}% annualized) | "
                f"OI: {hl_deriv.get('open_interest', 0):,.1f} contracts"
            )

        # 2. Macro Sovereign
        macro = metrics.get("macro_sovereign", {})
        if macro:
            lines.append("\n## MACROECONOMIC BENCHMARKS & SOVEREIGN DISCOUNT RATES")
            lines.append(f"- **US 10-Year Treasury Yield (^TNX):** {macro.get('us_10y_yield_pct', 'N/A')}%")
            lines.append(f"- **US Dollar Index (DXY):** {macro.get('us_dollar_index_dxy', 'N/A')}")
            if "blackrock_ibit_usd" in macro:
                lines.append(
                    f"- **BlackRock Spot Bitcoin ETF (IBIT):** ${macro.get('blackrock_ibit_usd')} "
                    f"({macro.get('blackrock_ibit_1d_return_pct', 0.0):+0.2f}% 1D)"
                )

        # 3. Sentiment & Network Congestion
        sent = metrics.get("sentiment", {})
        if sent:
            lines.append(f"\n## SENTIMENT & MEMPOOL")
            lines.append(f"- **Fear & Greed Index:** {sent.get('fear_and_greed_score')} ({sent.get('classification')})")
        fees = metrics.get("on_chain_congestion", {})
        if fees:
            lines.append(f"- **Mempool Fee Pressure:** Fastest {fees.get('mempool_fast_fee_sat_vb')} sat/vB | Half-hour {fees.get('mempool_half_hour_fee_sat_vb')} sat/vB")

        return "\n".join(lines)

    async def probe(self, query: str) -> str:
        """Execute web search and return synthesized string of snippets."""
        web_items = await self.search_web(query, max_results=4)
        if not web_items:
            return f"No live search results found for query: {query}"

        lines = [f"=== Search Results for: {query} ==="]
        for idx, item in enumerate(web_items, 1):
            lines.append(
                f"[{idx}] {item['title']}\n"
                f"Source: {item['source']} | URL: {item['url']}\n"
                f"Snippet: {item['snippet']}\n"
            )
        return "\n".join(lines)
