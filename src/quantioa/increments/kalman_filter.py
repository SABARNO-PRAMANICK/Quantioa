"""
Increment 5: Kalman Filter — 1D Recursive Bayesian Signal Smoother.

Filters noisy signals (primarily OFI) using a recursive Bayesian estimation
framework. Unlike SMA or EMA which introduce lag, the Kalman filter achieves
near-zero lag by dynamically balancing trust between its internal state
prediction and each new incoming measurement.

Mathematical model:
    State equation:    x_k = x_{k-1} + w_k   (w ~ N(0, Q))
    Measurement eq:    z_k = x_k + v_k        (v ~ N(0, R))

Where:
    x_k  = true (hidden) signal state at time k
    z_k  = noisy observed measurement (raw OFI)
    Q    = process noise covariance (how fast the true signal drifts)
    R    = measurement noise covariance (how noisy the sensor is)
    P    = estimate error covariance (model's uncertainty about its state)
    K    = Kalman gain (fraction of error to correct: 0=trust model, 1=trust data)

Latency: O(1) per update — 5 floating-point operations total.
"""

from __future__ import annotations


class KalmanFilter1D:
    """Adaptive 1D Kalman filter for smoothing a single noisy time series.

    Tuning guide:
        - Low Q, high R  → Slow to adapt, very smooth output (good for stable signals)
        - High Q, low R  → Adapts quickly, noisier output (good for fast-moving signals)
        - For OFI:       Q=1e-4, R=1e-2 is a good default for intraday tick data.

    Usage::

        kf = KalmanFilter1D(process_noise=1e-4, measurement_noise=1e-2)
        for raw_ofi in ofi_stream:
            smoothed = kf.update(raw_ofi)
    """

    __slots__ = ("Q", "R", "x", "P", "_initialized")

    def __init__(
        self,
        process_noise: float = 1e-4,
        measurement_noise: float = 1e-2,
    ) -> None:
        """Initialise the filter.

        Args:
            process_noise: Q — variance of the hidden state drift per step.
                Lower values assume the true signal is slowly evolving.
            measurement_noise: R — variance of the measurement noise.
                Higher values tell the filter to trust the model more.
        """
        self.Q = process_noise
        self.R = measurement_noise
        self.x: float = 0.0   # State estimate
        self.P: float = 1.0   # Estimate error covariance (start uncertain)
        self._initialized: bool = False

    def update(self, measurement: float) -> float:
        """Ingest a raw measurement and return the smoothed state estimate.

        On the very first call the filter initialises its state to the
        measurement directly (cold-start), so there is no warm-up period.

        Args:
            measurement: Raw signal value (e.g., OFI from OrderFlowAnalyzer).

        Returns:
            Smoothed estimate of the true underlying signal.
        """
        if not self._initialized:
            self.x = measurement
            self._initialized = True
            return self.x

        # ── Predict ─────────────────────────────────────────────────────────
        # State doesn't change (random walk model), but uncertainty grows.
        P_pred = self.P + self.Q

        # ── Update ──────────────────────────────────────────────────────────
        # Kalman gain: how much to trust the new measurement vs the model.
        K = P_pred / (P_pred + self.R)

        # Correct the state estimate with the innovation (measurement - prediction).
        self.x = self.x + K * (measurement - self.x)

        # Update the estimate covariance (uncertainty shrinks after measurement).
        self.P = (1.0 - K) * P_pred

        return self.x

    def reset(self) -> None:
        """Reset the filter to its uninitialised state (e.g., at session open)."""
        self.x = 0.0
        self.P = 1.0
        self._initialized = False

    @property
    def kalman_gain(self) -> float:
        """Last computed Kalman gain (diagnostic, 0–1).

        Values near 1 mean the filter is trusting new measurements heavily.
        Values near 0 mean the filter trusts its own model estimate.
        """
        if not self._initialized:
            return 0.0
        P_pred = self.P + self.Q
        return P_pred / (P_pred + self.R)
