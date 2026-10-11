"""
Gemini API Rate Governor — Institutional API budget and cooldown controller.

Enforces strict quota controls on sub-ms market dataflows and discrete bar triggers:
1. Scheduled 1-minute candle calls: Exactly 1 Gemini API call every 60s per symbol.
2. Sub-ms anomaly-driven calls: Max 2 calls per 60s window per symbol, with a minimum 25s cooldown gap.
3. Clash arbitration: If an anomaly triggers within the clash threshold (5s before the 1m candle close),
   the 1m candle call takes precedence ("gets the valid flag"), avoiding redundant duplicate invocations.
4. Validity flag:
   - Early anomaly calls satisfying rate limits receive valid_flag = True and execute immediately.
   - 1m candle calls receive valid_flag = True and reset the anomaly budget for the next bar.
   - Any rate-limited or clashing duplicate attempts receive valid_flag = False (or are promoted to the 1m bar).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class RateGovernorDecision:
    should_execute: bool
    trigger_source: str
    valid_flag: bool
    is_clash_promoted: bool = False
    cooldown_remaining: float = 0.0
    calls_in_window: int = 0
    reason: str = ""


class GeminiRateGovernor:
    """Manages Gemini API key quota protection for sub-ms tick flows."""

    def __init__(
        self,
        candle_interval_sec: float = 60.0,
        max_anomaly_per_min: int = 2,
        anomaly_cooldown_sec: float = 25.0,
        clash_threshold_sec: float = 5.0,
    ) -> None:
        self.candle_interval = candle_interval_sec
        self.max_anomaly_per_min = max_anomaly_per_min
        self.anomaly_cooldown = anomaly_cooldown_sec
        self.clash_threshold = clash_threshold_sec

        self.last_1m_ts: Dict[str, float] = {}
        self.last_anomaly_ts: Dict[str, float] = {}
        self.anomaly_call_history: Dict[str, List[float]] = {}

    def reset(self, symbol: Optional[str] = None) -> None:
        """Reset governor state for a specific symbol or all symbols."""
        if symbol:
            self.last_1m_ts.pop(symbol, None)
            self.last_anomaly_ts.pop(symbol, None)
            self.anomaly_call_history.pop(symbol, None)
        else:
            self.last_1m_ts.clear()
            self.last_anomaly_ts.clear()
            self.anomaly_call_history.clear()

    def evaluate(
        self,
        symbol: str,
        now_ts: Optional[float] = None,
        anomaly_detected: bool = False,
        anomaly_detail: str = "",
    ) -> RateGovernorDecision:
        """Evaluate incoming tick against the institutional Gemini API rate rules.

        Returns RateGovernorDecision with execution decision, trigger source, and valid_flag.
        """
        now = now_ts if now_ts is not None else time.time()
        last_1m = self.last_1m_ts.get(symbol)
        time_since_1m = (now - last_1m) if last_1m is not None else float("inf")

        # 1. Check for 1m Candle Hit or Clash Resolution
        is_1m_due = (last_1m is None) or (time_since_1m >= self.candle_interval)
        is_clash = (
            anomaly_detected
            and (last_1m is not None)
            and (time_since_1m >= (self.candle_interval - self.clash_threshold))
        )

        if is_1m_due or is_clash:
            # The 1m call takes precedence and gets the valid flag
            self.last_1m_ts[symbol] = now
            # Reset anomaly calls for the new 1m candle window
            self.anomaly_call_history[symbol] = []

            if is_clash and not is_1m_due:
                detail = f": {anomaly_detail}" if anomaly_detail else ""
                source = f"1M_CANDLE_CLOSE (CLASH_PROMOTED{detail})"
                reason = "Anomaly clashed with scheduled 1m candle boundary; 1m call awarded valid flag."
                logger.info("⚔️ [CLASH RESOLVED] %s for %s. 1m candle gets valid flag.", source, symbol)
                return RateGovernorDecision(
                    should_execute=True,
                    trigger_source=source,
                    valid_flag=True,
                    is_clash_promoted=True,
                    calls_in_window=0,
                    reason=reason,
                )
            else:
                source = "1M_CANDLE_CLOSE"
                reason = "Discrete 1-minute bar boundary closed. Scheduled Gemini API call executed."
                return RateGovernorDecision(
                    should_execute=True,
                    trigger_source=source,
                    valid_flag=True,
                    is_clash_promoted=False,
                    calls_in_window=0,
                    reason=reason,
                )

        # 2. Check for Sub-ms Anomaly Interrupt
        if anomaly_detected:
            # Clean history older than 60s
            history = self.anomaly_call_history.setdefault(symbol, [])
            history = [t for t in history if (now - t) < self.candle_interval]
            self.anomaly_call_history[symbol] = history

            last_anomaly = self.last_anomaly_ts.get(symbol)
            gap = (now - last_anomaly) if last_anomaly is not None else float("inf")
            cooldown_rem = max(0.0, self.anomaly_cooldown - gap)

            # Check: max 2 calls in 1m window AND minimum 25s cooldown gap
            if len(history) < self.max_anomaly_per_min and gap >= self.anomaly_cooldown:
                self.last_anomaly_ts[symbol] = now
                history.append(now)
                calls_now = len(history)
                detail = f": {anomaly_detail}" if anomaly_detail else ""
                source = f"ANOMALY_INTERRUPT{detail}"
                reason = (
                    f"Sub-ms anomaly detected ({anomaly_detail or 'volatility shock'}). "
                    f"Quota approved: call {calls_now}/{self.max_anomaly_per_min} in 1m (gap: {gap:.1f}s >= {self.anomaly_cooldown:.0f}s). "
                    "Early decision is valid."
                )
                logger.info("🚨 [ANOMALY VALID] %s for %s (Quota: %d/%d).", source, symbol, calls_now, self.max_anomaly_per_min)
                return RateGovernorDecision(
                    should_execute=True,
                    trigger_source=source,
                    valid_flag=True,
                    is_clash_promoted=False,
                    cooldown_remaining=0.0,
                    calls_in_window=calls_now,
                    reason=reason,
                )
            else:
                # Suppress to protect Gemini API key quota
                reason = (
                    f"Sub-ms anomaly detected but Gemini API rate-limited: "
                    f"calls in window={len(history)}/{self.max_anomaly_per_min}, "
                    f"cooldown_remaining={cooldown_rem:.1f}s."
                )
                logger.debug("🛡️ [ANOMALY SUPPRESSED] %s: %s", symbol, reason)
                return RateGovernorDecision(
                    should_execute=False,
                    trigger_source="ANOMALY_RATE_LIMITED",
                    valid_flag=False,
                    is_clash_promoted=False,
                    cooldown_remaining=cooldown_rem,
                    calls_in_window=len(history),
                    reason=reason,
                )

        # 3. Regular sub-ms tick without candle boundary or anomaly
        return RateGovernorDecision(
            should_execute=False,
            trigger_source="SUB_MS_DATAFLOW",
            valid_flag=False,
            is_clash_promoted=False,
            calls_in_window=len(self.anomaly_call_history.get(symbol, [])),
            reason="Sub-ms tick absorbed by PM gates without AI inference.",
        )
