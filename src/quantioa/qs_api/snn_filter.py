import logging
import math
import time
from collections import deque

logger = logging.getLogger(__name__)


class AdaptiveZScoreTrigger:
    """
    Adaptive Z-Score Trigger Engine (AZTE).

    Acts as a high-frequency pre-filter. Monitors the data feed for sudden volatility anomalies.
    Instead of processing every single tick through the heavy LLM/QDT router, the AZTE
    activates the SNN only when z-score or absolute return thresholds are breached.
    """

    def __init__(
        self, window_size: int = 60, z_threshold: float = 2.0, return_threshold: float = 0.003
    ):
        self.window_size = window_size
        self.z_threshold = z_threshold
        self.return_threshold = return_threshold

        self.returns = deque(maxlen=window_size)
        self.last_price = None

    def update_and_check(self, current_price: float) -> bool:
        """
        Updates the rolling window and checks for anomalies.
        Returns True if a volatility anomaly is detected, activating the SNN.
        """
        if self.last_price is None:
            self.last_price = current_price
            return False

        r_t = (current_price - self.last_price) / self.last_price
        self.last_price = current_price

        if len(self.returns) < 5:
            self.returns.append(r_t)
            return abs(r_t) >= self.return_threshold

        mean_r = sum(self.returns) / len(self.returns)
        variance = sum((r - mean_r) ** 2 for r in self.returns) / len(self.returns)
        # Floor std_dev to 2 bps to prevent division blowouts on near-flat micro-ticks
        std_dev = max(math.sqrt(variance), 0.0002)

        z_score = abs(r_t - mean_r) / std_dev

        self.returns.append(r_t)

        # Trigger on standard deviation blowout OR absolute scam wick sizing
        if z_score >= self.z_threshold or abs(r_t) >= self.return_threshold:
            return True

        return False


class LeakyIntegrateAndFireSNN:
    """
    Simulated Leaky Integrate-and-Fire (LIF) Spiking Neural Network (SNN).

    Solves the "Scam Wick" problem. Translates raw price momentum into synaptic current.
    Because the membrane potential "leaks" over time, a massive, instant scam wick will
    fail to trigger execution if it immediately reverses. Only *sustained* structural momentum
    will overcome the leak and breach the firing threshold.
    """

    def __init__(
        self,
        membrane_time_constant: float = 3.0,  # tau_m in discrete ticks
        leak_potential: float = 0.0,           # E_L
        threshold: float = 1.0,                # V_th
        reset_potential: float = 0.0           # Post-spike reset
    ):
        self.tau_m = membrane_time_constant
        self.e_l = leak_potential
        self.v_th = threshold
        self.v_reset = reset_potential
        
        self.v_t = self.e_l

    def process_current(self, synaptic_current: float, timestamp: float = None) -> bool:
        """
        Integrates synaptic current (derived from orderbook imbalance or price velocity).
        
        Args:
            synaptic_current: The raw force of the market move at this tick.
            timestamp: (Ignored) We now use discrete normalized ticks.
            
        Returns:
            True if the neuron fires (validating the QDT execution).
            False if it absorbs the noise.
        """
        # In a backtest or discrete tick engine, using wall-clock time causes 
        # the differential equation to break (dt becomes 0.001 ms).
        # We normalize time such that 1 invocation = 1 discrete tick (dt = 1.0).
        dt = 1.0 
        
        # LIF Differential Equation: tau_m * dV/dt = -(V - E_L) + I
        # Solved via Euler approximation
        dv = (-(self.v_t - self.e_l) + synaptic_current) * (dt / self.tau_m)
        self.v_t += dv

        # Check if Membrane Potential breaches the Execution Threshold
        if self.v_t >= self.v_th:
            logger.info("SNN Fired! Sustained momentum detected. V_t reset.")
            self.v_t = self.v_reset  # Hard reset (refractory period)
            return True  # Trade validated!

        # Hard floor at leak potential (cannot go infinitely negative)
        if self.v_t < self.e_l:
            self.v_t = self.e_l

        return False
