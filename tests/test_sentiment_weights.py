"""
Tests for Regime-Aware Sentiment Weighting Engine.
"""

from quantioa.models.enums import VolatilityRegime
from quantioa.services.sentiment.reader import SentimentFactors
from quantioa.services.sentiment.sentiment_weights import (
    _REGIME_WEIGHTS,
    SentimentWeighter,
)


def test_weights_sum_to_one():
    """Verify all regime weight matrices sum to 1.0 (or very close)."""
    for regime, weights in _REGIME_WEIGHTS.items():
        total = sum(weights.values())
        assert abs(total - 1.0) < 1e-6, f"Regime {regime} weights sum to {total} != 1.0"


def test_weighter_computes_correct_score():
    """Verify that specific factors are weighted correctly."""
    # Let's use NORMAL baseline. All weights are 0.20
    # factors: flows=1.0, macro=0.5, regulatory=-0.5, defi=0, derivatives=1.0
    factors = SentimentFactors(
        on_chain_flows=1.0,
        global_macro=0.5,
        regulatory=-0.5,
        defi_ecosystem=0.0,
        derivatives_positioning=1.0,
    )

    # Expected: (1.0*0.2) + (0.5*0.2) + (-0.5*0.2) + (0*0.2) + (1.0*0.2)
    # = 0.2 + 0.1 - 0.1 + 0 + 0.2 = 0.4
    score = SentimentWeighter.compute_weighted_score(factors, VolatilityRegime.NORMAL)
    assert abs(score - 0.4) < 1e-6


def test_extreme_regime_amplifies_global_macro():
    """Verify that EXTREME_VOL puts high weight on macro/global cues."""
    factors = SentimentFactors(
        on_chain_flows=-1.0,
        global_macro=1.0,
        regulatory=1.0,
        defi_ecosystem=-1.0,
        derivatives_positioning=-1.0,
    )

    # In EXTREME_VOL: flows(0.15)*(-1) + macro(0.35)*1 + regulatory(0.30)*1 + defi(0.05)*(-1) + derivatives(0.15)*(-1)
    # = -0.15 + 0.35 + 0.30 - 0.05 - 0.15 = 0.30
    score = SentimentWeighter.compute_weighted_score(factors, VolatilityRegime.EXTREME_VOL)
    assert abs(score - 0.30) < 1e-6

    # In EXTREME_LOW_VOL (Calm): flows(0.30)*(-1) + macro(0.10)*1 + regulatory(0.10)*1 + defi(0.30)*(-1) + derivatives(0.20)*(-1)
    # = -0.30 + 0.10 + 0.10 - 0.30 - 0.20 = -0.60
    score2 = SentimentWeighter.compute_weighted_score(factors, VolatilityRegime.EXTREME_LOW_VOL)
    assert abs(score2 - (-0.60)) < 1e-6


def test_influence_multiplier():
    assert SentimentWeighter.get_influence_multiplier(VolatilityRegime.NORMAL) == 1.0
    assert SentimentWeighter.get_influence_multiplier(VolatilityRegime.EXTREME_VOL) == 1.20
    assert SentimentWeighter.get_influence_multiplier(VolatilityRegime.EXTREME_LOW_VOL) == 0.80

    # Test the convenience method
    factors = SentimentFactors.neutral()
    score, mult = SentimentWeighter.compute_signal_contribution(factors, VolatilityRegime.HIGH_VOL)
    assert score == 0.0
    assert mult == 1.10
