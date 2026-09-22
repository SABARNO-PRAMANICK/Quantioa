import logging
import math
from typing import Tuple

logger = logging.getLogger(__name__)


def normal_cdf(x: float) -> float:
    """Standard Normal Cumulative Distribution Function."""
    return (1.0 + math.erf(x / math.sqrt(2.0))) / 2.0


def normal_pdf(x: float) -> float:
    """Standard Normal Probability Density Function."""
    return math.exp(-0.5 * x**2) / math.sqrt(2.0 * math.pi)


class VolatilityTargetedOBPI:
    """
    Module 4: Volatility-Targeted Synthetic Greeks (VT-OBPI)

    Implements a dynamic portfolio insurance script that calculates
    a synthetic protective put option delta. To prevent transaction
    fee drain (friction), this rebalancing logic is wrapped in
    Hodges-Neuberger transaction bands.
    """

    def __init__(
        self,
        risk_free_rate: float = 0.05,
        target_volatility: float = 0.50,  # e.g., 50% annualized volatility target
        transaction_cost: float = 0.0005,  # Proportional transaction cost (e.g., 5 bps)
        risk_aversion: float = 2.0,  # Absolute risk aversion parameter (gamma_a)
        time_to_maturity: float = 1.0,  # Horizon T in years
    ):
        self.r = risk_free_rate
        self.sigma_target = target_volatility
        self.c_tx = transaction_cost
        self.gamma_a = risk_aversion
        self.T = time_to_maturity

    def calculate_bands(
        self, spot_price: float, floor_value: float, time_elapsed: float
    ) -> Tuple[float, float, float]:
        """
        Calculates the Hodges-Neuberger optimal transaction bands.

        Args:
            spot_price: Current price of the asset.
            floor_value: The guaranteed capital floor (Principal Core)
                         expressed in asset terms or relative value.
            time_elapsed: Time passed since start (in years).

        Returns:
            ideal_weight (float): W_s(t) = N(d1), the ideal spot allocation.
            lower_band (float): Delta_t^-
            upper_band (float): Delta_t^+
        """
        tau = max(0.0001, self.T - time_elapsed)  # Time to maturity (\tau)

        if floor_value <= 0 or spot_price <= 0:
            return 1.0, 1.0, 1.0

        # d1 = [ln(S_t/F_T) + (r + sigma_target^2 / 2) * tau] / [sigma_target * sqrt(tau)]
        d1 = (math.log(spot_price / floor_value) + (self.r + 0.5 * self.sigma_target**2) * tau) / (
            self.sigma_target * math.sqrt(tau)
        )

        ideal_weight = normal_cdf(d1)

        # Gamma_t = N'(d1) / (S_t * sigma_target * sqrt(tau))
        gamma_t = normal_pdf(d1) / (spot_price * self.sigma_target * math.sqrt(tau))

        # Band width formula: [ 3 * e^{-r * tau} * Gamma_t^2 * C_tx / (2 * gamma_a) ]^(1/3)
        band_factor = (3.0 * math.exp(-self.r * tau) * (gamma_t**2) * self.c_tx) / (
            2.0 * self.gamma_a
        )

        # Safe cube root for float
        band_width = math.copysign(math.pow(abs(band_factor), 1.0 / 3.0), band_factor)

        lower_band = ideal_weight - band_width
        upper_band = ideal_weight + band_width

        return ideal_weight, lower_band, upper_band

    def get_rebalance_action(
        self, actual_weight: float, spot_price: float, floor_value: float, time_elapsed: float
    ) -> Tuple[bool, float, str]:
        """
        Evaluates whether the portfolio must be rebalanced to maintain the VT-OBPI floor.

        Returns:
            should_rebalance (bool)
            target_weight (float)
            reason (str)
        """
        ideal_weight, lower_band, upper_band = self.calculate_bands(
            spot_price, floor_value, time_elapsed
        )

        if actual_weight < lower_band:
            reason = (
                f"Actual weight ({actual_weight:.3f}) < Lower Band "
                f"({lower_band:.3f}). Rebalancing to {ideal_weight:.3f}."
            )
            return True, ideal_weight, reason
        elif actual_weight > upper_band:
            reason = (
                f"Actual weight ({actual_weight:.3f}) > Upper Band "
                f"({upper_band:.3f}). Rebalancing to {ideal_weight:.3f}."
            )
            return True, ideal_weight, reason

        reason = (
            f"Weight ({actual_weight:.3f}) within HN bands "
            f"[{lower_band:.3f}, {upper_band:.3f}]. No action."
        )
        return False, actual_weight, reason
