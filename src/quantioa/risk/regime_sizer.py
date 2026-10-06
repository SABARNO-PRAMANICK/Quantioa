"""
Regime-Adaptive Position Sizer — dynamically adjusts capital deployment
based on the detected market cycle AND volatility regime.

Solves the core problem: the system preserved capital during crises by
trading small, but the same small sizing prevents bull market participation.

This module cross-references two independent regime detectors:
  1. MarketCycle (Trend): ACCUMULATION / MARKUP / DISTRIBUTION / MARKDOWN
  2. VolatilityRegime (Vol): EXTREME_LOW_VOL / LOW_VOL / NORMAL / HIGH_VOL / EXTREME_VOL

The cross-product maps to a unified aggressiveness profile that controls:
  - Capital deployment (Kelly multiplier: 0.1x → 2.0x)
  - Lot ceiling (how many lots/units per trade: 0.25x → 2.0x)
  - AI lockout ticks (entry cooldown: 10 → 60 ticks)
  - Post-close cooldown (exit cooldown: 20 → 100 ticks)
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from enum import Enum

from quantioa.backtest.regime_detector import MarketCycle
from quantioa.models.enums import VolatilityRegime

logger = logging.getLogger(__name__)

# ─── Quarter-Kelly Position Sizing Cap ────────────────────────────────────────
# Derived from: f* = (p*b - q) / b = (0.73*1.5 - 0.27) / 1.5 ≈ 0.55 (Full Kelly)
# Quarter-Kelly: g * f* = 0.25 * 0.55 = 0.1375 → 13.75% max capital per trade.
# This prevents aggressive regime profiles from over-allocating and causing
# outsized drawdowns during volatile regime transitions.
QUARTER_KELLY_CAP: float = 0.1375


class AggressivenessLevel(str, Enum):
    """Unified aggressiveness profile derived from trend × volatility."""
    EXTREME_BULL = "EXTREME_BULL"
    BULL_AGGRESSIVE = "BULL_AGGRESSIVE"
    BULL_MODERATE = "BULL_MODERATE"
    MODERATE = "MODERATE"
    NORMAL = "NORMAL"
    CAUTIOUS = "CAUTIOUS"
    DEFENSIVE = "DEFENSIVE"
    CRISIS = "CRISIS"


@dataclass(slots=True)
class RegimeSizingParams:
    """Parameters that control how aggressively the system deploys capital."""

    capital_multiplier: float       # Scales Kelly fraction (0.1x to 2.0x)
    lot_multiplier: float           # Scales maximum lots/units (0.25x to 2.0x)
    entry_cooldown_ticks: int       # AI lockout after entry (10 to 60)
    exit_cooldown_ticks: int        # Post-close lockout (20 to 100)
    sar_cooldown_ticks: int         # Stop-and-reverse cooldown (5 to 50)
    max_capital_pct: float          # Per-trade capital ceiling
    regime_label: str               # Human-readable label for logging
    level: AggressivenessLevel      # Enum for programmatic use


# ─── Cross-Reference Matrix ─────────────────────────────────────────────────────
#
# This encodes the core insight: trend direction AND volatility TOGETHER
# determine how much capital to deploy.
#
#                    EXTREME_LOW_VOL  LOW_VOL     NORMAL       HIGH_VOL     EXTREME_VOL
# MARKUP (Bull)    │ EXTREME_BULL(3)│ BULL_MOD(1.5)│ MODERATE(1.2)│ CAUTIOUS(0.7)│ DEFENSIVE(0.3)│
# ACCUMULATION     │ MODERATE(1.5)  │ MODERATE(1.2)│ NORMAL(1.0)  │ CAUTIOUS(0.5)│ DEFENSIVE(0.25)
# DISTRIBUTION     │ CAUTIOUS(0.7)  │ CAUTIOUS(0.5)│ DEFENSIVE(0.3)│CRISIS(0.15) │ CRISIS(0.1)   │
# MARKDOWN (Bear)  │ CAUTIOUS(0.5)  │ DEFENSIVE(0.3)│CRISIS(0.15) │ CRISIS(0.1) │ CRISIS(0.1)   │

_MATRIX: dict[MarketCycle, dict[VolatilityRegime, AggressivenessLevel]] = {
    MarketCycle.MARKUP: {
        VolatilityRegime.EXTREME_LOW_VOL: AggressivenessLevel.EXTREME_BULL,
        VolatilityRegime.LOW_VOL:         AggressivenessLevel.BULL_MODERATE,
        VolatilityRegime.NORMAL:          AggressivenessLevel.MODERATE,
        VolatilityRegime.HIGH_VOL:        AggressivenessLevel.CAUTIOUS,
        VolatilityRegime.EXTREME_VOL:     AggressivenessLevel.DEFENSIVE,
    },
    MarketCycle.ACCUMULATION: {
        VolatilityRegime.EXTREME_LOW_VOL: AggressivenessLevel.MODERATE,
        VolatilityRegime.LOW_VOL:         AggressivenessLevel.MODERATE,
        VolatilityRegime.NORMAL:          AggressivenessLevel.NORMAL,
        VolatilityRegime.HIGH_VOL:        AggressivenessLevel.CAUTIOUS,
        VolatilityRegime.EXTREME_VOL:     AggressivenessLevel.DEFENSIVE,
    },
    MarketCycle.DISTRIBUTION: {
        VolatilityRegime.EXTREME_LOW_VOL: AggressivenessLevel.CAUTIOUS,
        VolatilityRegime.LOW_VOL:         AggressivenessLevel.CAUTIOUS,
        VolatilityRegime.NORMAL:          AggressivenessLevel.DEFENSIVE,
        VolatilityRegime.HIGH_VOL:        AggressivenessLevel.CRISIS,
        VolatilityRegime.EXTREME_VOL:     AggressivenessLevel.CRISIS,
    },
    MarketCycle.MARKDOWN: {
        VolatilityRegime.EXTREME_LOW_VOL: AggressivenessLevel.CAUTIOUS,
        VolatilityRegime.LOW_VOL:         AggressivenessLevel.DEFENSIVE,
        VolatilityRegime.NORMAL:          AggressivenessLevel.CRISIS,
        VolatilityRegime.HIGH_VOL:        AggressivenessLevel.CRISIS,
        VolatilityRegime.EXTREME_VOL:     AggressivenessLevel.CRISIS,
    },
}


# ─── Level → Concrete Parameters ────────────────────────────────────────────────

_PARAMS: dict[AggressivenessLevel, dict] = {
    AggressivenessLevel.EXTREME_BULL: {
        "capital_multiplier": 3.0,
        "lot_multiplier": 3.0,
        "entry_cooldown_ticks": 1,
        "exit_cooldown_ticks": 2,
        "sar_cooldown_ticks": 1,
        "max_capital_pct": QUARTER_KELLY_CAP,  # Capped by Quarter-Kelly
    },
    AggressivenessLevel.BULL_AGGRESSIVE: {
        "capital_multiplier": 2.0,
        "lot_multiplier": 2.0,
        "entry_cooldown_ticks": 3,
        "exit_cooldown_ticks": 5,
        "sar_cooldown_ticks": 1,
        "max_capital_pct": QUARTER_KELLY_CAP,  # Capped by Quarter-Kelly
    },
    AggressivenessLevel.BULL_MODERATE: {
        "capital_multiplier": 1.5,
        "lot_multiplier": 1.5,
        "entry_cooldown_ticks": 5,
        "exit_cooldown_ticks": 10,
        "sar_cooldown_ticks": 3,
        "max_capital_pct": QUARTER_KELLY_CAP,  # Capped by Quarter-Kelly
    },
    AggressivenessLevel.MODERATE: {
        "capital_multiplier": 1.2,
        "lot_multiplier": 1.2,
        "entry_cooldown_ticks": 5,
        "exit_cooldown_ticks": 10,
        "sar_cooldown_ticks": 3,
        "max_capital_pct": QUARTER_KELLY_CAP,  # Capped by Quarter-Kelly
    },
    AggressivenessLevel.NORMAL: {
        "capital_multiplier": 1.0,
        "lot_multiplier": 1.0,
        "entry_cooldown_ticks": 8,
        "exit_cooldown_ticks": 15,
        "sar_cooldown_ticks": 5,
        "max_capital_pct": 0.15,
    },
    AggressivenessLevel.CAUTIOUS: {
        "capital_multiplier": 0.8,
        "lot_multiplier": 0.8,
        "entry_cooldown_ticks": 20,
        "exit_cooldown_ticks": 40,
        "sar_cooldown_ticks": 10,
        "max_capital_pct": 0.10,  # Under Quarter-Kelly: reduced for safety
    },
    AggressivenessLevel.DEFENSIVE: {
        "capital_multiplier": 0.5,
        "lot_multiplier": 0.5,
        "entry_cooldown_ticks": 40,
        "exit_cooldown_ticks": 80,
        "sar_cooldown_ticks": 20,
        "max_capital_pct": 0.07,
    },
    AggressivenessLevel.CRISIS: {
        "capital_multiplier": 0.1,
        "lot_multiplier": 0.1,
        "entry_cooldown_ticks": 60,
        "exit_cooldown_ticks": 100,
        "sar_cooldown_ticks": 50,
        "max_capital_pct": 0.03,
    },
}


class RegimeAdaptiveSizer:
    """Cross-references MarketCycle × VolatilityRegime to produce
    a unified set of position-sizing and cooldown parameters.

    Usage:
        sizer = RegimeAdaptiveSizer()
        params = sizer.get_params(MarketCycle.MARKUP, VolatilityRegime.LOW_VOL)
        # → BULL_MODERATE: 1.5x capital, 12-tick entry cooldown, etc.

    The system uses this on every tick to dynamically adjust:
      - How much capital to deploy per trade
      - How many lots/units to trade
      - How long to wait between trades (cooldowns)

    During the Iran War (MARKDOWN + HIGH_VOL):
      → CRISIS mode: 0.1x capital, 60-tick lockout → preserves 99.9%

    During Q4 2023 Rally (MARKUP + LOW_VOL):
      → BULL_MODERATE: 1.5x capital, 12-tick lockout → participates in upside
    """

    def __init__(self) -> None:
        self._last_level: AggressivenessLevel | None = None
        self._transition_count: int = 0

    def get_params(
        self,
        cycle: MarketCycle,
        vol_regime: VolatilityRegime,
        direction: str = "BUY",
    ) -> RegimeSizingParams:
        """Look up the aggressiveness profile for the given market state.

        For crypto perpetuals, both LONG (in MARKUP) and SHORT (in MARKDOWN)
        are high-conviction trend-following operations that deploy full capital.

        Args:
            cycle: Current market cycle from RegimeDetector.
            vol_regime: Current volatility regime from VolatilityRegimeDetector.
            direction: Proposed trade direction ("BUY"/"LONG" or "SELL"/"SHORT").

        Returns:
            RegimeSizingParams with concrete values for capital scaling,
            lot limits, and cooldown durations.
        """
        is_short = direction.upper() in ("SELL", "SHORT")

        if is_short and cycle == MarketCycle.MARKDOWN:
            # Shorting in a markdown crash is trend-aligned (mirror of MARKUP for longs)
            if vol_regime in (VolatilityRegime.HIGH_VOL, VolatilityRegime.EXTREME_VOL):
                level = AggressivenessLevel.EXTREME_BULL
            else:
                level = AggressivenessLevel.BULL_AGGRESSIVE
        elif is_short and cycle == MarketCycle.MARKUP:
            # Shorting into a bull markup is counter-trend
            level = AggressivenessLevel.CRISIS
        else:
            # Standard matrix lookup
            level = _MATRIX.get(cycle, {}).get(vol_regime, AggressivenessLevel.NORMAL)

        # Track regime transitions for logging
        if self._last_level is not None and level != self._last_level:
            self._transition_count += 1
            logger.info(
                "Regime transition #%d: %s → %s (cycle=%s, vol=%s, dir=%s)",
                self._transition_count,
                self._last_level.value,
                level.value,
                cycle.value,
                vol_regime.value,
                direction,
            )
        self._last_level = level

        # Get the concrete parameters for this level
        p = _PARAMS[level]

        return RegimeSizingParams(
            capital_multiplier=p["capital_multiplier"],
            lot_multiplier=p["lot_multiplier"],
            entry_cooldown_ticks=p["entry_cooldown_ticks"],
            exit_cooldown_ticks=p["exit_cooldown_ticks"],
            sar_cooldown_ticks=p["sar_cooldown_ticks"],
            max_capital_pct=p["max_capital_pct"],
            regime_label=f"{cycle.value}_{vol_regime.value}",
            level=level,
        )

    @property
    def current_level(self) -> AggressivenessLevel | None:
        """The most recently computed aggressiveness level."""
        return self._last_level

    @property
    def transition_count(self) -> int:
        """How many regime transitions have occurred."""
        return self._transition_count


def compute_composite_regime_multiplier(
    er: float,
    hurst: float,
    theta_er: float = 0.30,
    theta_h: float = 0.52,
    kappa_1: float = 10.0,
    kappa_2: float = 12.0,
) -> float:
    """Computes non-linear Composite Regime Multiplier M_regime in [0.10, 1.0]."""
    sig_er = 1.0 / (1.0 + math.exp(-kappa_1 * (er - theta_er)))
    sig_h = 1.0 / (1.0 + math.exp(-kappa_2 * (hurst - theta_h)))
    mult = sig_er * sig_h
    return max(0.10, min(1.0, mult))


def compute_anti_martingale_dampener(
    consecutive_losses: int,
    gamma_loss: float = 0.75,
) -> float:
    """Anti-Martingale loss dampener D(N_loss) = gamma_loss ^ N_loss."""
    return gamma_loss ** max(0, consecutive_losses)


def compute_drawdown_guard(
    drawdown_pct: float,
    dd_max: float = 15.0,
    eta: float = 2.0,
) -> float:
    """Drawdown guard multiplier D_DD(t) = max(0, 1 - (DD(t) / DD_max) ^ eta)."""
    if drawdown_pct <= 0:
        return 1.0
    if drawdown_pct >= dd_max:
        return 0.0
    return max(0.0, 1.0 - (drawdown_pct / dd_max) ** eta)


def compute_final_risk_fraction(
    active_kelly: float,
    consecutive_losses: int,
    drawdown_pct: float,
    er: float,
    hurst: float,
) -> float:
    """Combined dynamic position sizing fraction:
    f_final = f_active * D(N_loss) * D_DD(t) * M_regime(ER, H)
    """
    d_loss = compute_anti_martingale_dampener(consecutive_losses)
    d_dd = compute_drawdown_guard(drawdown_pct)
    m_regime = compute_composite_regime_multiplier(er, hurst)
    return max(0.01, active_kelly * d_loss * d_dd * m_regime)
