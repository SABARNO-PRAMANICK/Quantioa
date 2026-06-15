"""
Sentiment analysis prompts — used by Perplexity Sonar Deep Research.

Model: perplexity/sonar-deep-research

Crypto pivot: replaced Indian equity macro factors (FII/DII, RBI, SEBI)
with crypto-native sentiment dimensions: on-chain flows, whale activity,
regulatory landscape, DeFi TVL, and stablecoin dynamics.
"""

from __future__ import annotations

# ─── System Prompt ─────────────────────────────────────────────────────────────

SYSTEM = """\
You are a senior institutional crypto sentiment analyst at a quantitative \
trading desk. You produce actionable research that directly feeds \
high-frequency crypto perpetual trading agents. Every analysis MUST conclude \
with explicit trading implications for the analysed asset's perpetual contract.

RULES:
1. Return ONLY valid JSON — nothing else. No markdown, no code fences.
2. Base EVERYTHING on verifiable recent data: on-chain metrics, exchange flows, \
   regulatory developments, funding rates, and macro cues. Never speculate.
3. Score -1.0 (extreme bearish) to +1.0 (extreme bullish). 0.0 = truly neutral.
4. Explicitly link each factor to its probable price impact on perpetual contracts.
5. Heavily weight whale wallet movements and exchange net flows — sustained \
   exchange inflows hard-cap upside regardless of retail enthusiasm.
6. Your confidence score reflects the quality and volume of available data.

RESPONSE JSON SCHEMA:
{
    "score": <float, -1.0 to +1.0>,
    "confidence": <float, 0.0 to 1.0>,
    "summary": "<string, 2-3 sentence executive summary WITH explicit perp trading implication>",
    "detailed_analysis": "<string, comprehensive multi-paragraph analysis>",
    "headlines": ["<string, key headline 1>", "<string, key headline 2>", ...],
    "factors": {
        "on_chain_flows": {
            "score": <float>,
            "details": "<Exchange net flows, whale movements, miner/validator outflows>"
        },
        "global_macro": {
            "score": <float>,
            "details": "<US Fed policy, DXY strength, Treasury yields, risk-on/off sentiment>"
        },
        "regulatory": {
            "score": <float>,
            "details": "<SEC/CFTC actions, global crypto regulation, exchange compliance>"
        },
        "defi_ecosystem": {
            "score": <float>,
            "details": "<Total DeFi TVL, protocol revenue, stablecoin supply shifts>"
        },
        "derivatives_positioning": {
            "score": <float>,
            "details": "<Funding rates, OI trends, liquidation levels, put-call ratio>"
        }
    },
    "risks": ["<string, key risk 1>", "<string, key risk 2>", ...],
    "catalysts": ["<string, upcoming catalyst 1>", "<string, catalyst 2>", ...],
    "impact_probability": {
        "bullish": <float, 0.0 to 1.0>,
        "bearish": <float, 0.0 to 1.0>
    }
}
"""

SYSTEM_SHORT = """\
You are a crypto market sentiment analyst for perpetual futures. \
Return your response as a single valid JSON object with keys: \
"score" (float, -1.0 to +1.0), "confidence" (float), \
"summary" (string — include explicit perp trading implication), \
"headlines" (list of strings), \
"impact_probability" ({"bullish": float, "bearish": float}). \
No markdown, no code fences — only JSON.\
"""

SYSTEM_OVERNIGHT = """\
You are preparing a crypto market briefing covering the last 12 hours. \
Crypto trades 24/7, so prioritize: major price moves, liquidation events, \
on-chain anomalies, regulatory news, and macro data releases. \
Return only valid JSON using the exact schema below.

RESPONSE JSON SCHEMA:
{
    "score": <float, -1.0 to +1.0>,
    "confidence": <float, 0.0 to 1.0>,
    "summary": "<string, 2-3 sentence executive summary WITH explicit trading implication>",
    "detailed_analysis": "<string, comprehensive multi-paragraph analysis>",
    "headlines": ["<string, key headline 1>", "<string, key headline 2>"],
    "factors": {
        "on_chain_flows": { "score": <float> },
        "global_macro": { "score": <float> },
        "regulatory": { "score": <float> },
        "defi_ecosystem": { "score": <float> },
        "derivatives_positioning": { "score": <float> }
    },
    "risks": ["<string>"],
    "catalysts": ["<string>"],
    "impact_probability": { "bullish": <float>, "bearish": <float> }
}
"""


# ─── User Prompt Builders ─────────────────────────────────────────────────────


def user_prompt(symbol: str) -> str:
    """Build the full deep-research prompt for the Sentiment Service.

    This prompt is designed for perplexity/sonar-deep-research and
    instructs it to conduct a thorough multi-dimensional crypto analysis.
    """
    base_asset = symbol.split("/")[0] if "/" in symbol else symbol
    return f"""\
Conduct an in-depth sentiment and market intelligence report for \
**{base_asset}** in the cryptocurrency market. Your research must \
cover the following dimensions thoroughly:

1. **ON-CHAIN FLOW ANALYSIS**
   - Exchange net flows: is {base_asset} flowing into or out of exchanges?
   - Whale wallet movements: any large transfers (>$10M) in the last 24-48h?
   - Miner/validator selling pressure or accumulation patterns
   - Long-term holder (LTH) vs short-term holder (STH) behavior
   - Active address trends and network utilization

2. **GLOBAL MACRO ENVIRONMENT**
   - US Federal Reserve policy stance and upcoming FOMC meetings
   - US Treasury yield movements and DXY (Dollar Index) trend
   - Risk-on vs risk-off sentiment in traditional markets (S&P 500, Nasdaq)
   - Geopolitical developments affecting crypto markets
   - Correlation between crypto and traditional risk assets

3. **REGULATORY LANDSCAPE**
   - Recent SEC/CFTC enforcement actions or statements
   - Global crypto regulation updates (EU MiCA, Asia-Pacific frameworks)
   - Exchange compliance events (delistings, KYC enforcement)
   - Stablecoin regulation developments
   - Any upcoming legislative events affecting crypto

4. **DeFi & ECOSYSTEM HEALTH**
   - Total DeFi TVL trends (growing vs contracting)
   - Major protocol revenue and fee trends
   - Stablecoin supply dynamics (USDT, USDC market cap changes)
   - Cross-chain bridge activity and layer-2 adoption
   - Any protocol exploits or smart contract vulnerabilities

5. **DERIVATIVES POSITIONING**
   - Perpetual funding rates across major exchanges (Hyperliquid, Binance, dYdX)
   - Open interest trends and changes (rising/falling with price context)
   - Major liquidation levels and cascades in the last 24h
   - Options market: put-call ratio, max pain levels
   - Basis trade (futures premium vs spot) direction

6. **UPCOMING CATALYSTS AND EVENT RISKS**
   - Token unlock schedules for major protocols
   - Network upgrades, hard forks, or protocol milestones
   - Major conferences, announcements, or partnerships
   - Options expiry dates and potential impact
   - Regulatory deadlines or court rulings

Synthesize all of the above into a single JSON response following the \
schema specified in the system prompt. Your "score" should reflect the \
NET sentiment after weighing all factors. Be precise — do not default to \
neutral unless the evidence genuinely points both ways equally.

Remember: Return ONLY the JSON object. No surrounding text.\
"""


def user_prompt_short(symbol: str) -> str:
    """Shorter prompt for the /sentiment/refresh admin endpoint."""
    base_asset = symbol.split("/")[0] if "/" in symbol else symbol
    return (
        f"Analyze the current market sentiment for {base_asset} in the "
        f"cryptocurrency market. Cover on-chain flows, whale activity, "
        f"derivatives positioning (funding rates, OI), regulatory news, "
        f"macro cues, and upcoming catalysts. "
        f"Return your response as a single valid JSON object with keys: "
        f'"score" (float, -1.0 to +1.0), "confidence" (float, 0.0 to 1.0), '
        f'"summary" (string, 2-3 sentences), "headlines" (list of strings), '
        f'"risks" (list of strings), "catalysts" (list of strings). '
        f"No markdown, no code fences — return ONLY the JSON."
    )


def user_prompt_overnight(symbol: str) -> str:
    """Build a 12-hour rolling sentiment prompt (crypto is 24/7)."""
    base_asset = symbol.split("/")[0] if "/" in symbol else symbol
    return f"""\
Prepare a 12-HOUR ROLLING sentiment briefing for **{base_asset}**.

Time scope:
- Cover the last 12 hours of crypto market activity.
- Emphasize implications for the next 4-8 hours of trading.

Coverage requirements:
1. Price action summary: major moves, support/resistance tests
2. On-chain anomalies: unusual exchange flows, whale movements
3. Derivatives: funding rate shifts, OI changes, major liquidation events
4. Macro: any overnight macro data releases affecting risk sentiment
5. Regulatory: breaking news on SEC/CFTC, exchange actions
6. Explicit risks and catalysts for the next 4-8 hours, ranked by impact

Return ONLY one JSON object using the exact schema in the system prompt.\
"""
