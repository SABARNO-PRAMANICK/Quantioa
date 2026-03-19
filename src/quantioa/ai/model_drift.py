import numpy as np
import scipy.stats as stats
import logging
from typing import List, Tuple

logger = logging.getLogger(__name__)


class AIDriftDetector:
    """
    Detects if the underlying distributions of AI-generated signals or 
    market data have shifted significantly from the training/in-sample data.
    """
    
    def __init__(self, psi_threshold: float = 0.2, ks_pval_threshold: float = 0.05):
        self.psi_threshold = psi_threshold
        self.ks_pval_threshold = ks_pval_threshold

    def calculate_psi(self, expected: np.ndarray, actual: np.ndarray, buckets: int = 10) -> float:
        """
        Calculate Population Stability Index (PSI).
        PSI < 0.1: No significant shift
        0.1 <= PSI < 0.2: Moderate shift (monitor)
        PSI >= 0.2: Significant shift (retrain model)
        """
        if len(expected) == 0 or len(actual) == 0:
            return 0.0
            
        # Define decile thresholds based on the expected (training) distribution
        breakpoints = np.percentile(expected, np.linspace(0, 100, buckets + 1))
        # Ensure breakpoints are strictly increasing to avoid ValueError in digitize
        breakpoints = np.unique(breakpoints)
        if len(breakpoints) < 2:
            return 0.0 # Not enough variance
            
        breakpoints[0] = -np.inf
        breakpoints[-1] = np.inf

        # Count frequencies in each bucket
        expected_counts, _ = np.histogram(expected, bins=breakpoints)
        actual_counts, _ = np.histogram(actual, bins=breakpoints)

        # Convert to percentages
        expected_pct = expected_counts / len(expected)
        actual_pct = actual_counts / len(actual)

        # Handle zero division (Laplace smoothing)
        expected_pct = np.where(expected_pct == 0, 0.0001, expected_pct)
        actual_pct = np.where(actual_pct == 0, 0.0001, actual_pct)

        # PSI formula
        psi_values = (actual_pct - expected_pct) * np.log(actual_pct / expected_pct)
        return float(np.sum(psi_values))

    def ks_test(self, expected: np.ndarray, actual: np.ndarray) -> Tuple[float, float]:
        """
        Two-sample Kolmogorov-Smirnov Test.
        Tests if the two samples are drawn from the same continuous distribution.
        Returns: (ks_statistic, p_value)
        If p_value < threshold (e.g., 0.05), reject the null hypothesis -> distributions differ.
        """
        if len(expected) == 0 or len(actual) == 0:
            return 0.0, 1.0
            
        ks_stat, p_value = stats.ks_2samp(expected, actual)
        return float(ks_stat), float(p_value)

    def evaluate_model_health(self, training_signals: List[float], recent_signals: List[float]) -> dict:
        """
        Comprehensive drift evaluation. Features could be signal strengths, 
        confidences, or feature vectors.
        """
        expected = np.array(training_signals)
        actual = np.array(recent_signals)
        
        psi_score = self.calculate_psi(expected, actual)
        ks_stat, p_value = self.ks_test(expected, actual)
        
        needs_retraining = False
        status_msg = "HEALTHY"
        
        if psi_score >= self.psi_threshold or p_value < self.ks_pval_threshold:
            needs_retraining = True
            status_msg = "SIGNIFICANT_DRIFT_DETECTED"
        elif psi_score >= 0.1:
            status_msg = "MODERATE_DRIFT_WARNING"
            
        result = {
            "status": status_msg,
            "needs_retraining": needs_retraining,
            "metrics": {
                "psi_score": round(psi_score, 4),
                "ks_statistic": round(ks_stat, 4),
                "ks_p_value": round(p_value, 4)
            }
        }
        
        if needs_retraining:
            logger.warning(f"AI Model Drift: {status_msg}. PSI: {psi_score:.2f}, KS P-Value: {p_value:.4f}")
            
        return result
