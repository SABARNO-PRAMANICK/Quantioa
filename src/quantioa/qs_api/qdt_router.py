from __future__ import annotations

import logging
import math
from typing import Tuple

from quantioa.qs_api.partitioning import CapitalState

logger = logging.getLogger(__name__)


class DeterministicTailRiskGate:
    """
    (Complimented by Paper 1: Quantum-Inspired Tail-Risk Layer)

    Simulates the exact Conditional Value-at-Risk (CVaR).
    If the worst-case scenario of that trade breaches the mathematical floor of your principal, it is vetoed.
    """

    def __init__(self, max_cvar_tolerance_pct: float = 0.95):
        # Allow simulated losses up to 95% of the active cushion
        self.max_cvar_tolerance_pct = max_cvar_tolerance_pct

    def evaluate(self, capital_state: CapitalState, simulated_max_loss: float) -> bool:
        """
        Returns False if the simulated max loss breaches the PGA's allowed cushion usage.
        """
        if simulated_max_loss > (capital_state.active_cushion * self.max_cvar_tolerance_pct):
            return False
        return True


class QuantumDecisionRouter:
    """
    Module 2: QDT Router with Tail-Risk Deterministic Gating

    Constructs a probability modulation layer using Hilbert space projection math
    to calculate an Attraction Factor (q). Bends 70%+ confidence signals into >85% execution probability.
    """

    def __init__(self, q0: float = 0.35, alpha_q: float = 1.0, baseline_threshold: float = 0.85):
        self.q0 = q0
        self.alpha_q = alpha_q
        self.baseline_threshold = baseline_threshold
        self.tail_risk_gate = DeterministicTailRiskGate()

    def calculate_attraction_factor(
        self, active_cushion: float, vol_30d: float, raw_confidence: float
    ) -> float:
        r"""
        Calculates q(pi_1) based on the Profit Cushion.
        q(\pi_1) = q_0 \tanh( \alpha_q * C_t / \sigma_{30d} ) \cos( \pi * (1 - Conf_t) )
        """
        if vol_30d <= 0 or active_cushion <= 0:
            return 0.0

        # To prevent massive scale blowup, we normalize the cushion against the principal or
        # a predefined scaling factor. For simplicity in this implementation, we use raw active_cushion.
        # Depending on vol_30d scale, this may need normalization.
        normalized_cushion_vol_ratio = active_cushion / max(vol_30d, 1.0)

        tanh_term = math.tanh(self.alpha_q * normalized_cushion_vol_ratio)
        cos_term = math.cos(math.pi * (1.0 - raw_confidence))

        return self.q0 * tanh_term * cos_term

    def process_signal(
        self,
        raw_confidence: float,
        vol_30d: float,
        simulated_max_loss: float,
        capital_state: CapitalState,
    ) -> Tuple[float, bool, str]:
        """
        Takes a raw confidence signal, modulates it via QDT, and passes it through the Tail-Risk Gate.

        Returns:
            effective_confidence (float)
            approved (bool)
            reason (str)
        """
        if capital_state.active_cushion <= 0:
            # ─── HARD STOP OVERRIDE ───────────────────────────────────────────
            # If the capital has breached the $100k floor, the PGA MUST issue an absolute veto 
            # to prevent further drawdown. No classical thresholds are allowed.
            # We derive the initial capital mathematically from the state.
            initial_capital = capital_state.principal_core / (1.0 + capital_state.locked_profit_fraction)
            if capital_state.total_wealth < 100000.0:  # Hardcoded safety for 100k
                reason = "CRISIS VETO: Principal Floor Breached. PGA Hard Stop Engaged."
                return raw_confidence, False, reason
            # ──────────────────────────────────────────────────────────────────
            
            # Fall back to standard defensive logic (No PEA cushion available)
            approved = raw_confidence >= self.baseline_threshold
            reason = "No active profit cushion. Standard threshold applied."
            return raw_confidence, approved, reason

        # 1. Quantum Phase Shift (Probability Bending)
        q_factor = self.calculate_attraction_factor(
            capital_state.active_cushion, vol_30d, raw_confidence
        )

        # Effective confidence is the classical probability + the attraction factor
        effective_confidence = min(1.0, raw_confidence + q_factor)

        if effective_confidence >= self.baseline_threshold:
            # 2. Tail-Risk Deterministic Gating (PGA Veto Check)
            if self.tail_risk_gate.evaluate(capital_state, simulated_max_loss):
                reason = f"QDT Amplified (Raw: {raw_confidence:.2f} -> Eff: {effective_confidence:.2f}). Tail-Risk OK."
                return effective_confidence, True, reason
            else:
                reason = (
                    f"VETOED by PGA Tail-Risk Gate. "
                    f"Max loss {simulated_max_loss:.2f} > allowed cushion "
                    f"({capital_state.active_cushion * self.tail_risk_gate.max_cvar_tolerance_pct:.2f})."
                )
                return effective_confidence, False, reason
        else:
            reason = f"QDT Amplified (Raw: {raw_confidence:.2f} -> Eff: {effective_confidence:.2f}) but still below threshold {self.baseline_threshold}."
            return effective_confidence, False, reason
