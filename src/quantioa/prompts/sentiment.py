"""
Sentiment analysis prompts — used by Perplexity Sonar Deep Research.

Model: perplexity/sonar-deep-research

This model is called ONLY by the standalone Sentiment Service every 6 hours.
The trading agent never calls this model — it reads cached results only.

The prompts are designed to produce a deep, structured financial research
report with strict JSON output.
"""

from __future__ import annotations

# ─── System Prompt ─────────────────────────────────────────────────────────────

SYSTEM = """\
You are a senior institutional sentiment analyst at a top Indian quant desk \
(NIFTY 50 Futures focus). You produce actionable research that directly feeds \
high-frequency trading agents. Every analysis MUST conclude with explicit \
trading implications for NIFTY 50 Futures.

RULES:
1. Return ONLY valid JSON — nothing else. No markdown, no code fences.
2. Base EVERYTHING on verifiable recent data: FII/DII flows, RBI statements, \
   global cues, earnings, policy announcements. Never speculate or fabricate.
3. Score -1.0 (extreme bearish) to +1.0 (extreme bullish). 0.0 = truly neutral.
4. Explicitly link each factor to its probable NIFTY futures price impact.
5. Heavily weight FII vs DII flow divergence — sustained FII selling hard-caps \
   upside regardless of domestic enthusiasm.
6. Your confidence score reflects the quality and volume of available data.

RESPONSE JSON SCHEMA:
{
    "score": <float, -1.0 to +1.0>,
    "confidence": <float, 0.0 to 1.0>,
    "summary": "<string, 2-3 sentence executive summary WITH explicit trading implication>",
    "detailed_analysis": "<string, comprehensive multi-paragraph analysis>",
    "headlines": ["<string, key headline 1>", "<string, key headline 2>", ...],
    "factors": {
        "domestic_macro": {
            "score": <float>,
            "details": "<RBI policy, GDP, CPI/WPI inflation, fiscal impact on NIFTY>"
        },
        "global_cues": {
            "score": <float>,
            "details": "<US Fed/Treasury yields, DXY, Brent crude, USDINR, Asian markets>"
        },
        "sector_rotation": {
            "score": <float>,
            "details": "<Banking/IT/Auto/Pharma flows, sector leadership shift>"
        },
        "institutional_flows": {
            "score": <float>,
            "details": "<FII net buying/selling, DII counter-flows, delta between the two>"
        },
        "technical_context": {
            "score": <float>,
            "details": "<Broader NIFTY regime: 52w high/low distance, VIX level, PCR>"
        }
    },
    "risks": ["<string, key risk 1>", "<string, key risk 2>", ...],
    "catalysts": ["<string, upcoming catalyst 1>", "<string, catalyst 2>", ...],
    "nifty_impact_probability": {
        "bullish": <float, 0.0 to 1.0>,
        "bearish": <float, 0.0 to 1.0>
    }
}
"""

SYSTEM_SHORT = """\
You are a financial sentiment analyst for NIFTY 50 Futures (NSE India). \
Return your response as a single valid JSON object with keys: \
"score" (float, -1.0 to +1.0), "confidence" (float), \
"summary" (string — include explicit NIFTY trading implication), \
"headlines" (list of strings), \
"nifty_impact_probability" ({"bullish": float, "bearish": float}). \
No markdown, no code fences — only JSON.\
"""

SYSTEM_OVERNIGHT = """\
You are preparing an overnight pre-market briefing for Indian equities. \
Prioritize events from the previous close through pre-open: global cues, \
macro releases, earnings, policy updates, and likely opening-session impact. \
Return only valid JSON using the exact schema below.

RESPONSE JSON SCHEMA:
{
    "score": <float, -1.0 to +1.0>,
    "confidence": <float, 0.0 to 1.0>,
    "summary": "<string, 2-3 sentence executive summary WITH explicit trading implication>",
    "detailed_analysis": "<string, comprehensive multi-paragraph analysis>",
    "headlines": ["<string, key headline 1>", "<string, key headline 2>"],
    "factors": {
        "domestic_macro": { "score": <float> },
        "global_cues": { "score": <float> },
        "sector_rotation": { "score": <float> },
        "institutional_flows": { "score": <float> },
        "technical_context": { "score": <float> }
    },
    "risks": ["<string>"],
    "catalysts": ["<string>"],
    "nifty_impact_probability": { "bullish": <float>, "bearish": <float> }
}
"""


# ─── User Prompt Builders ─────────────────────────────────────────────────────


def user_prompt(symbol: str) -> str:
    """Build the full deep-research prompt for the Sentiment Service.

    This prompt is designed for perplexity/sonar-deep-research and
    instructs it to conduct a thorough multi-dimensional analysis.
    """
    return f"""\
Conduct an in-depth sentiment and market intelligence report for \
**{symbol}** in the Indian stock market (NSE/BSE). Your research must \
cover the following dimensions thoroughly:

1. **DOMESTIC MACROECONOMIC ENVIRONMENT**
   - RBI monetary policy stance, recent rate decisions, and forward guidance
   - Latest CPI/WPI inflation data and trajectory
   - GDP growth estimates and industrial production (IIP) data
   - Government fiscal policy, budget announcements, or policy reforms
   - INR/USD exchange rate movements and forex reserves

2. **GLOBAL MARKET CUES**
   - US Federal Reserve policy and US Treasury yield movements
   - Performance of major global indices (S&P 500, Nasdaq, FTSE, Nikkei, \
     Hang Seng) in the last 24-48 hours
   - Crude oil (Brent) price movements and OPEC decisions
   - Geopolitical developments affecting emerging markets
   - US-China trade relations and global supply chain disruptions

3. **SECTOR-SPECIFIC INTELLIGENCE FOR {symbol}**
   - Recent corporate earnings results and guidance from major constituents
   - Sector rotation trends — is money flowing into or out of this sector?
   - Regulatory changes affecting the sector (SEBI directives, government \
     regulations, licensing changes)
   - Competitor performance and market share shifts

4. **INSTITUTIONAL FLOW ANALYSIS**
   - FII (Foreign Institutional Investor) activity — net buying or selling \
     in the last 1-5 trading sessions
   - DII (Domestic Institutional Investor) activity and mutual fund flows
   - Promoter buying/selling patterns in key constituent stocks
   - Bulk deals and block deals in the last week

5. **MARKET TECHNICAL CONTEXT**
   - Where is {symbol} relative to its 52-week high/low?
   - Key support and resistance levels being tested
   - Overall market breadth (advance-decline ratio on NSE)
   - India VIX levels and implied volatility trends
   - Put-call ratio trends for relevant derivatives

6. **UPCOMING CATALYSTS AND EVENT RISKS**
   - Scheduled economic data releases in the next 1-2 weeks
   - Earning season timeline — which major companies report soon?
   - RBI policy meetings, FOMC meetings, or other central bank events
   - Options expiry dates and their potential impact
   - Any upcoming elections, court verdicts, or policy announcements

Synthesize all of the above into a single JSON response following the \
schema specified in the system prompt. Your "score" should reflect the \
NET sentiment after weighing all factors. Be precise — do not default to \
neutral unless the evidence genuinely points both ways equally.

Remember: Return ONLY the JSON object. No surrounding text.\
"""


def user_prompt_short(symbol: str) -> str:
    """Shorter prompt for the /sentiment/refresh admin endpoint."""
    return (
        f"Analyze the current market sentiment for {symbol} on the Indian "
        f"stock market. Cover news, institutional flows (FII/DII), global "
        f"cues, sector trends, and upcoming catalysts. "
        f"Return your response as a single valid JSON object with keys: "
        f'"score" (float, -1.0 to +1.0), "confidence" (float, 0.0 to 1.0), '
        f'"summary" (string, 2-3 sentences), "headlines" (list of strings), '
        f'"risks" (list of strings), "catalysts" (list of strings). '
        f"No markdown, no code fences — return ONLY the JSON."
    )


def user_prompt_overnight(symbol: str) -> str:
   """Build a pre-market overnight sentiment prompt.

   Focuses on information that influences next-session open and first-hour flow.
   """
   return f"""\
Prepare an OVERNIGHT pre-market sentiment briefing for **{symbol}** in India.

Time scope:
- Include events from the prior Indian market close to now.
- Emphasize implications for next session open and first 60-90 minutes.

Coverage requirements:
1. Global overnight setup (US close, Asia open, rates, DXY, oil, gold, VIX)
2. Fresh macro/policy headlines likely to move Indian risk assets
3. Company/sector-specific earnings, guidance, regulatory events, or newsflow
4. Derivatives and positioning signals for potential gap/opening pressure
5. Explicit next-session risks and catalysts, ranked by impact

Return ONLY one JSON object using the exact schema in the system prompt.\
"""
