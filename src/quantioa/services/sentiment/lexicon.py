"""
Free, deterministic headline tone scorer (Loughran-McDonald-style).

A lightweight finance/geo lexicon that scores text into [-1, +1] without any
paid API or model call, so every news source (GDELT, Google News, RSS) can be
scored consistently and cheaply on the hot path.
"""

from __future__ import annotations

import re

_POSITIVE = {
    "surge", "surges", "soar", "soars", "rally", "rallies", "gain", "gains", "jump",
    "jumps", "rise", "rises", "climb", "climbs", "boost", "boosts", "beat", "beats",
    "record", "high", "highs", "bullish", "upgrade", "upgrades", "outperform",
    "strong", "strength", "optimism", "optimistic", "recovery", "rebound", "approve",
    "approved", "approval", "adoption", "inflow", "inflows", "growth", "expand",
    "expands", "profit", "profits", "breakout", "upside", "resilient", "supportive",
    "dovish", "stimulus", "easing", "tailwind", "milestone", "breakthrough", "partnership",
    "accumulate", "accumulation", "demand", "confidence", "greenlight", "win", "wins",
}

_NEGATIVE = {
    "plunge", "plunges", "crash", "crashes", "slump", "slumps", "fall", "falls",
    "drop", "drops", "decline", "declines", "tumble", "tumbles", "sink", "sinks",
    "loss", "losses", "bearish", "downgrade", "downgrades", "underperform", "weak",
    "weakness", "fear", "panic", "sell-off", "selloff", "liquidation", "liquidations",
    "outflow", "outflows", "recession", "inflation", "hawkish", "hike", "hikes",
    "sanction", "sanctions", "ban", "bans", "crackdown", "lawsuit", "sue", "sued",
    "fraud", "hack", "hacked", "exploit", "breach", "bankruptcy", "default",
    "conflict", "war", "strike", "strikes", "attack", "attacks", "tension", "tensions",
    "escalation", "crisis", "collapse", "volatility", "risk", "risks", "warning",
    "warns", "probe", "investigation", "delay", "halts", "halt", "freeze", "cut", "cuts",
}

_WORD_RE = re.compile(r"[a-z][a-z\-']+")


def score_text(text: str) -> float:
    """Return a tone score in [-1, +1] for a headline/snippet (0.0 if neutral)."""
    if not text:
        return 0.0
    words = _WORD_RE.findall(text.lower())
    if not words:
        return 0.0
    pos = sum(1 for w in words if w in _POSITIVE)
    neg = sum(1 for w in words if w in _NEGATIVE)
    if pos == 0 and neg == 0:
        return 0.0
    raw = (pos - neg) / (pos + neg)
    # Dampen very short headlines so a single word doesn't read as extreme.
    confidence = min(1.0, (pos + neg) / 4.0)
    return round(raw * confidence, 3)


def tone_label(score: float) -> str:
    if score >= 0.35:
        return "VERY_POSITIVE"
    if score >= 0.1:
        return "POSITIVE"
    if score <= -0.35:
        return "VERY_NEGATIVE"
    if score <= -0.1:
        return "NEGATIVE"
    return "NEUTRAL"
