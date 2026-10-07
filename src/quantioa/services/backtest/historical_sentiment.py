"""
Historical Sentiment Timelines for Backtesting Scenarios.

Provides milestone-based dynamic sentiment timelines for historical scenarios,
accurately reflecting real-world news catalysts, bank runs, regulatory events,
and macro market shifts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(slots=True)
class SentimentMilestone:
    """A historical narrative milestone."""

    iso_date: str          # e.g. "2022-11-06T12:00:00Z"
    score: float           # -1.0 to +1.0
    confidence: float      # 0.0 to 1.0
    summary: str           # Headline description
    timestamp: float = 0.0 # Unix timestamp in seconds (auto-computed)

    def __post_init__(self) -> None:
        if self.timestamp == 0.0:
            iso = self.iso_date.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            object.__setattr__(self, "timestamp", dt.timestamp())


class HistoricalSentimentTimeline:
    """Evaluates the dynamic sentiment for a historical scenario across time."""

    def __init__(self, scenario_name: str, milestones: list[SentimentMilestone]) -> None:
        self.scenario_name = scenario_name
        self.milestones = sorted(milestones, key=lambda m: m.timestamp)

    def get_sentiment_at(self, timestamp: float) -> dict[str, Any]:
        """Return the active sentiment milestone dictionary for the given timestamp."""
        if not self.milestones:
            return {
                "score": 0.0,
                "confidence": 0.5,
                "summary": "Neutral Market Conditions",
                "iso_date": "",
                "timestamp": timestamp,
                "source": "historical_timeline",
                "scenario": self.scenario_name,
            }

        active = self.milestones[0]
        for m in self.milestones:
            if timestamp >= m.timestamp:
                active = m
            else:
                break

        return {
            "score": active.score,
            "confidence": active.confidence,
            "summary": active.summary,
            "iso_date": active.iso_date,
            "timestamp": active.timestamp,
            "source": "historical_timeline",
            "scenario": self.scenario_name,
        }


# ── Canonical Scenarios Timeline Registry ──────────────────────────────────────

SCENARIO_SENTIMENT_TIMELINES: dict[str, HistoricalSentimentTimeline] = {
    # ── 1. FTX Collapse & Contagion Cascade (Nov 1 – Nov 12, 2022) ─────────────
    "ftx_collapse": HistoricalSentimentTimeline(
        scenario_name="ftx_collapse",
        milestones=[
            SentimentMilestone(
                iso_date="2022-11-01T00:00:00Z",
                score=-0.15,
                confidence=0.70,
                summary="CoinDesk leaks Alameda balance sheet; market watchful but orderly",
            ),
            SentimentMilestone(
                iso_date="2022-11-06T12:00:00Z",
                score=-0.65,
                confidence=0.90,
                summary="CZ confirms Binance liquidating $580M FTT; bank run on FTX begins",
            ),
            SentimentMilestone(
                iso_date="2022-11-08T16:00:00Z",
                score=-0.95,
                confidence=0.98,
                summary="FTX halts withdrawals; Binance LOI aborted; systemic contagion cascade",
            ),
            SentimentMilestone(
                iso_date="2022-11-10T14:00:00Z",
                score=-0.40,
                confidence=0.85,
                summary="FTX files Chapter 11 bankruptcy; extreme capitulation wick; oversold bounce",
            ),
        ],
    ),

    # ── 2. Spot BTC ETF Approval Bull Rally (Oct 1, 2023 – Jan 15, 2024) ────────
    "etf_approval": HistoricalSentimentTimeline(
        scenario_name="etf_approval",
        milestones=[
            SentimentMilestone(
                iso_date="2023-10-01T00:00:00Z",
                score=+0.45,
                confidence=0.75,
                summary="Uptober institutional accumulation; anticipation of Q4 spot ETF review deadlines",
            ),
            SentimentMilestone(
                iso_date="2023-10-16T13:30:00Z",
                score=+0.78,
                confidence=0.88,
                summary="DC Circuit mandate forces SEC review; spot ETF momentum explodes to $30k",
            ),
            SentimentMilestone(
                iso_date="2023-10-23T21:00:00Z",
                score=+0.88,
                confidence=0.92,
                summary="DTCC lists BlackRock $IBIT ticker; massive short squeeze surges BTC above $34k",
            ),
            SentimentMilestone(
                iso_date="2023-11-09T14:00:00Z",
                score=+0.75,
                confidence=0.85,
                summary="BlackRock registers iShares Ethereum Trust; institutional crypto commitment solidifies at $37k",
            ),
            SentimentMilestone(
                iso_date="2023-11-21T20:00:00Z",
                score=+0.65,
                confidence=0.82,
                summary="Binance DOJ settlement removes systemic overhang; regulatory path cleared for spot ETF",
            ),
            SentimentMilestone(
                iso_date="2023-12-04T00:00:00Z",
                score=+0.88,
                confidence=0.92,
                summary="Historic institutional breakout above $40k; aggressive spot buying and FOMO to $44k",
            ),
            SentimentMilestone(
                iso_date="2023-12-11T02:00:00Z",
                score=+0.45,
                confidence=0.78,
                summary="Leverage flush resets overbought funding rates; resilient institutional dip-buying at $41k",
            ),
            SentimentMilestone(
                iso_date="2023-12-21T16:00:00Z",
                score=+0.80,
                confidence=0.90,
                summary="SEC meets with BlackRock & Nasdaq to finalize cash create model; approval consensus exceeds 90%",
            ),
            SentimentMilestone(
                iso_date="2024-01-01T00:00:00Z",
                score=+0.85,
                confidence=0.90,
                summary="New Year institutional allocation bid propels BTC past $44k into final deadline countdown",
            ),
            SentimentMilestone(
                iso_date="2024-01-03T10:00:00Z",
                score=+0.30,
                confidence=0.75,
                summary="Matrixport rejection report triggers leverage flush; swift institutional dip absorption at $41k",
            ),
            SentimentMilestone(
                iso_date="2024-01-08T12:00:00Z",
                score=+0.92,
                confidence=0.95,
                summary="Issuers launch S-1 fee war (BlackRock 0.20%); aggressive pre-approval front-running to $47k",
            ),
            SentimentMilestone(
                iso_date="2024-01-09T21:15:00Z",
                score=+0.50,
                confidence=0.70,
                summary="Compromised SEC X account tweets premature approval; high volatility whipsaw before retraction",
            ),
            SentimentMilestone(
                iso_date="2024-01-10T20:45:00Z",
                score=+0.98,
                confidence=0.99,
                summary="SEC officially approves all 11 Spot Bitcoin ETFs; historic institutional crypto milestone",
            ),
            SentimentMilestone(
                iso_date="2024-01-11T14:30:00Z",
                score=-0.30,
                confidence=0.85,
                summary="Day 1 ETF trading goes live ($4.6B volume); heavy GBTC redemptions trigger sell-the-news flush from $49k",
            ),
            SentimentMilestone(
                iso_date="2024-01-12T00:00:00Z",
                score=+0.25,
                confidence=0.75,
                summary="Orderly ETF absorption; market consolidates around $46k post-launch volatility",
            ),
        ],
    ),

    # ── 3. Yen Carry Unwind Flash Crash (Jul 24 – Aug 10, 2024) ────────────────
    "yen_flash_crash": HistoricalSentimentTimeline(
        scenario_name="yen_flash_crash",
        milestones=[
            SentimentMilestone(
                iso_date="2024-07-24T00:00:00Z",
                score=-0.10,
                confidence=0.60,
                summary="Rangebound consolidation ahead of central bank rate decisions",
            ),
            SentimentMilestone(
                iso_date="2024-07-31T03:30:00Z",
                score=-0.55,
                confidence=0.85,
                summary="Bank of Japan unexpected rate hike strengthens Yen; carry trades unwind",
            ),
            SentimentMilestone(
                iso_date="2024-08-04T22:00:00Z",
                score=-0.92,
                confidence=0.98,
                summary="Black Monday global margin liquidation; Nikkei crashes -12%; crypto dumps",
            ),
            SentimentMilestone(
                iso_date="2024-08-06T01:30:00Z",
                score=+0.45,
                confidence=0.85,
                summary="BOJ Deputy Governor Uchida pledges no hikes in turmoil; aggressive V-reversal",
            ),
        ],
    ),

    # ── 4. Summer Chop Liquidity Desert (Jun 13 – Aug 15, 2023) ────────────────
    "volatility_desert": HistoricalSentimentTimeline(
        scenario_name="volatility_desert",
        milestones=[
            SentimentMilestone(
                iso_date="2023-06-13T00:00:00Z",
                score=-0.35,
                confidence=0.75,
                summary="SEC files lawsuits against Binance and Coinbase; regulatory uncertainty",
            ),
            SentimentMilestone(
                iso_date="2023-06-15T20:00:00Z",
                score=+0.55,
                confidence=0.80,
                summary="Surprise BlackRock spot Bitcoin ETF filing ignites institutional excitement",
            ),
            SentimentMilestone(
                iso_date="2023-07-14T00:00:00Z",
                score=0.05,
                confidence=0.50,
                summary="Summer liquidity desert; record low volatility chop; rangebound exhaustion",
            ),
        ],
    ),

    # ── 5. Alt-Season Meme Mania (Mar 1 – Mar 31, 2024) ────────────────────────
    "meme_mania": HistoricalSentimentTimeline(
        scenario_name="meme_mania",
        milestones=[
            SentimentMilestone(
                iso_date="2024-03-01T00:00:00Z",
                score=+0.85,
                confidence=0.90,
                summary="Bitcoin breaks all-time highs; massive retail liquidity rotation into memes",
            ),
            SentimentMilestone(
                iso_date="2024-03-14T10:00:00Z",
                score=-0.25,
                confidence=0.75,
                summary="Flash pullback from $73.7k ATH; leverage flush and high funding drag",
            ),
            SentimentMilestone(
                iso_date="2024-03-20T18:00:00Z",
                score=+0.50,
                confidence=0.80,
                summary="Dovish FOMC meeting sparks second wave consolidation rally",
            ),
        ],
    ),

    # ── 6. 2022 Rate Hike Bear (Jun 1 – Jun 30, 2022) ──────────────────────────
    "bear_2022": HistoricalSentimentTimeline(
        scenario_name="bear_2022",
        milestones=[
            SentimentMilestone(
                iso_date="2022-06-01T00:00:00Z",
                score=-0.35,
                confidence=0.75,
                summary="Inflation fears persist ahead of FOMC meeting",
            ),
            SentimentMilestone(
                iso_date="2022-06-12T00:00:00Z",
                score=-0.85,
                confidence=0.95,
                summary="Celsius halts withdrawals; 3AC insolvency contagion accelerates",
            ),
            SentimentMilestone(
                iso_date="2022-06-18T00:00:00Z",
                score=-0.40,
                confidence=0.80,
                summary="Bitcoin dips below $20k; extreme fear saturation; consolidation",
            ),
        ],
    ),
}

# Alias aliases / common filename abbreviations
SCENARIO_SENTIMENT_TIMELINES["etf_rally"] = SCENARIO_SENTIMENT_TIMELINES["etf_approval"]
SCENARIO_SENTIMENT_TIMELINES["summer_chop"] = SCENARIO_SENTIMENT_TIMELINES["volatility_desert"]
SCENARIO_SENTIMENT_TIMELINES["yen_crash"] = SCENARIO_SENTIMENT_TIMELINES["yen_flash_crash"]


def get_sentiment_timeline_for_scenario(
    scenario_id: str | None = None,
    start_date: str | None = None,
) -> HistoricalSentimentTimeline | None:
    """Resolve a scenario identifier or start_date to a historical timeline."""
    if scenario_id:
        key = scenario_id.lower().strip()
        if key in SCENARIO_SENTIMENT_TIMELINES:
            return SCENARIO_SENTIMENT_TIMELINES[key]

    if start_date:
        sd = str(start_date).strip()
        if sd.startswith("2022-11"):
            return SCENARIO_SENTIMENT_TIMELINES.get("ftx_collapse")
        elif any(sd.startswith(p) for p in ("2023-10", "2023-11", "2023-12", "2024-01")):
            return SCENARIO_SENTIMENT_TIMELINES.get("etf_approval")
        elif sd.startswith("2023-06") or sd.startswith("2023-07") or sd.startswith("2023-08"):
            return SCENARIO_SENTIMENT_TIMELINES.get("volatility_desert")
        elif sd.startswith("2024-07") or sd.startswith("2024-08"):
            return SCENARIO_SENTIMENT_TIMELINES.get("yen_flash_crash")
        elif sd.startswith("2024-03"):
            return SCENARIO_SENTIMENT_TIMELINES.get("meme_mania")
        elif sd.startswith("2022-06"):
            return SCENARIO_SENTIMENT_TIMELINES.get("bear_2022")

    return None

