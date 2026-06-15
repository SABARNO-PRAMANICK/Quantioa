"""
8-Layer Perpetual Margin Risk Engine.

Replaces the old 2-layer ATR-based equity risk system with a perp-native
architecture designed for leveraged crypto perpetual futures.

Layers:
  1. Liquidation Price Gate   — reject if entry pushes P_liq within 2% of mark price
  2. Mark Price Protection    — use exchange mark price, not last traded price
  3. Tiered Margin Check      — maintenance margin must exceed 150% of threshold
  4. Funding Erosion Tracker  — track cumulative funding cost, veto if > 0.5%/day
  5. Portfolio Drawdown Veto  — 0.6% trailing drawdown = halt all trading
  6. Cascade Detection        — detect liquidation cascades via OI drop + price velocity
  7. Correlation Check        — reject if new position correlation > 0.7 with existing
  8. ADL Awareness            — reduce size when auto-deleverage risk is HIGH
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from quantioa.config import settings

logger = logging.getLogger(__name__)


# ─── Data Structures ──────────────────────────────────────────────────────────


@dataclass(slots=True)
class RiskCheckResult:
    """Result of a risk layer evaluation."""

    layer: str         # Which layer triggered
    passed: bool       # True = safe, False = blocked
    reason: str = ""   # Human-readable explanation
    severity: float = 0.0  # 0.0 = info, 1.0 = critical


@dataclass
class FundingTracker:
    """Tracks cumulative funding payments per symbol."""

    symbol: str
    cumulative_funding: float = 0.0  # Total funding paid (positive = paid out)
    last_funding_rate: float = 0.0
    last_funding_time: float = 0.0
    position_value: float = 0.0      # Notional value of position

    @property
    def funding_cost_pct(self) -> float:
        """Funding cost as percentage of position value."""
        if self.position_value == 0:
            return 0.0
        return abs(self.cumulative_funding) / self.position_value * 100


@dataclass
class CascadeIndicator:
    """Tracks signs of a liquidation cascade."""

    oi_drop_pct: float = 0.0       # Open interest drop in last N minutes
    price_velocity: float = 0.0     # Price change rate ($/sec)
    liquidation_volume: float = 0.0 # Volume from liquidation orders
    is_cascade: bool = False


# ─── 8-Layer Risk Engine ──────────────────────────────────────────────────────


class PerpMarginRisk:
    """8-layer perpetual margin risk engine.

    Every proposed trade must pass ALL 8 layers before execution.
    Any single layer veto = trade is rejected.

    Usage::

        risk = PerpMarginRisk(capital=50_000)

        # Before placing any trade:
        results = await risk.evaluate_entry(
            symbol="BTC/USDC:USDC",
            side="LONG",
            size_usd=5000,
            leverage=5,
            mark_price=67000.0,
            liquidation_price=54000.0,
            funding_rate=0.0001,
            current_positions=[...],
        )

        if risk.all_passed(results):
            # Safe to trade
        else:
            # Log rejections and skip
    """

    def __init__(
        self,
        capital: float = 50_000.0,
        liquidation_cushion_pct: float | None = None,
        max_trailing_drawdown_pct: float | None = None,
        max_daily_funding_pct: float = 0.5,
        correlation_threshold: float = 0.7,
        maintenance_margin_buffer: float = 1.5,
    ) -> None:
        self._capital = capital
        self._peak_equity = capital
        self._current_equity = capital

        # Layer 1: Liquidation cushion (default 2% from config)
        self._liq_cushion_pct = liquidation_cushion_pct or settings.liquidation_cushion_pct

        # Layer 4: Max daily funding cost
        self._max_daily_funding_pct = max_daily_funding_pct

        # Layer 5: Trailing drawdown (default 0.6% from config)
        self._max_drawdown_pct = max_trailing_drawdown_pct or settings.max_trailing_drawdown_pct

        # Layer 6: Cascade detection thresholds
        self._cascade_oi_drop_threshold = 5.0   # 5% OI drop in 5 min
        self._cascade_velocity_threshold = 50.0  # $50/sec price velocity

        # Layer 7: Correlation threshold
        self._correlation_threshold = correlation_threshold

        # Layer 3: Maintenance margin buffer
        self._margin_buffer = maintenance_margin_buffer

        # Internal state
        self._funding_trackers: dict[str, FundingTracker] = {}
        self._halted = False
        self._halt_reason = ""
        self._consecutive_losses = 0

    # ─── Layer 1: Liquidation Price Gate ──────────────────────────────────

    def _check_liquidation_gate(
        self,
        mark_price: float,
        liquidation_price: float | None,
        side: str,
    ) -> RiskCheckResult:
        """Reject if liquidation price is within cushion distance of mark price.

        For LONG: liq_price should be well below mark_price.
        For SHORT: liq_price should be well above mark_price.
        """
        if liquidation_price is None or liquidation_price == 0 or mark_price == 0:
            return RiskCheckResult(
                layer="L1_LIQUIDATION_GATE",
                passed=False,
                reason="Liquidation price unavailable — cannot assess risk",
                severity=1.0,
            )

        distance_pct = abs(mark_price - liquidation_price) / mark_price * 100

        if distance_pct < self._liq_cushion_pct:
            return RiskCheckResult(
                layer="L1_LIQUIDATION_GATE",
                passed=False,
                reason=(
                    f"Liquidation too close: {distance_pct:.2f}% "
                    f"(min: {self._liq_cushion_pct:.1f}%). "
                    f"Mark={mark_price:.2f}, Liq={liquidation_price:.2f}"
                ),
                severity=1.0,
            )

        return RiskCheckResult(
            layer="L1_LIQUIDATION_GATE",
            passed=True,
            reason=f"Safe: {distance_pct:.2f}% distance from liquidation",
        )

    # ─── Layer 2: Mark Price Protection ──────────────────────────────────

    def _check_mark_price_protection(
        self,
        mark_price: float,
        last_traded_price: float,
    ) -> RiskCheckResult:
        """Reject if mark price diverges > 0.5% from last traded price.

        Large divergence indicates potential oracle manipulation or
        extreme market dislocation.
        """
        if mark_price == 0 or last_traded_price == 0:
            return RiskCheckResult(
                layer="L2_MARK_PRICE",
                passed=False,
                reason="Mark or last price is zero",
                severity=0.8,
            )

        divergence_pct = abs(mark_price - last_traded_price) / mark_price * 100

        if divergence_pct > 0.5:
            return RiskCheckResult(
                layer="L2_MARK_PRICE",
                passed=False,
                reason=(
                    f"Mark-price divergence: {divergence_pct:.3f}% "
                    f"(mark={mark_price:.2f}, last={last_traded_price:.2f})"
                ),
                severity=0.7,
            )

        return RiskCheckResult(
            layer="L2_MARK_PRICE",
            passed=True,
            reason=f"Mark-price aligned: {divergence_pct:.3f}% divergence",
        )

    # ─── Layer 3: Tiered Margin Check ────────────────────────────────────

    def _check_margin_adequacy(
        self,
        available_margin: float,
        required_margin: float,
    ) -> RiskCheckResult:
        """Reject if available margin < 150% of required maintenance margin.

        The buffer ensures we never get close to forced liquidation.
        """
        if required_margin <= 0:
            return RiskCheckResult(
                layer="L3_MARGIN_CHECK",
                passed=True,
                reason="No margin requirement (paper or zero-size order)",
            )

        margin_ratio = available_margin / required_margin

        if margin_ratio < self._margin_buffer:
            return RiskCheckResult(
                layer="L3_MARGIN_CHECK",
                passed=False,
                reason=(
                    f"Insufficient margin: {margin_ratio:.2f}x "
                    f"(min: {self._margin_buffer:.1f}x). "
                    f"Available=${available_margin:.2f}, Required=${required_margin:.2f}"
                ),
                severity=0.9,
            )

        return RiskCheckResult(
            layer="L3_MARGIN_CHECK",
            passed=True,
            reason=f"Margin adequate: {margin_ratio:.2f}x of maintenance",
        )

    # ─── Layer 4: Funding Erosion Tracker ────────────────────────────────

    def _check_funding_erosion(
        self,
        symbol: str,
        funding_rate: float,
        position_value: float,
        side: str,
    ) -> RiskCheckResult:
        """Veto if cumulative funding cost exceeds threshold.

        Positive funding rate = longs pay shorts.
        We track this per-symbol and flag when daily cost is excessive.
        """
        if symbol not in self._funding_trackers:
            self._funding_trackers[symbol] = FundingTracker(symbol=symbol)

        tracker = self._funding_trackers[symbol]
        tracker.position_value = position_value

        # Estimate 8-hour funding payment
        # Funding is paid every 8 hours on Hyperliquid
        per_payment = abs(funding_rate) * position_value
        daily_cost = per_payment * 3  # 3 payments per day

        # Check if entering on wrong side of funding
        paying_funding = (side == "LONG" and funding_rate > 0) or \
                         (side == "SHORT" and funding_rate < 0)

        daily_cost_pct = daily_cost / position_value * 100 if position_value > 0 else 0

        if paying_funding and daily_cost_pct > self._max_daily_funding_pct:
            return RiskCheckResult(
                layer="L4_FUNDING_EROSION",
                passed=False,
                reason=(
                    f"Funding too expensive: {daily_cost_pct:.3f}%/day "
                    f"(max: {self._max_daily_funding_pct:.1f}%). "
                    f"Rate={funding_rate:.6f}, side={side}"
                ),
                severity=0.5,
            )

        # Note: receiving funding = positive signal
        if not paying_funding and abs(funding_rate) > 0.0005:
            return RiskCheckResult(
                layer="L4_FUNDING_EROSION",
                passed=True,
                reason=f"EARNING funding: {abs(daily_cost_pct):.3f}%/day (contrarian signal)",
            )

        return RiskCheckResult(
            layer="L4_FUNDING_EROSION",
            passed=True,
            reason=f"Funding acceptable: {daily_cost_pct:.3f}%/day",
        )

    # ─── Layer 5: Portfolio Drawdown Veto ────────────────────────────────

    def _check_drawdown_veto(self) -> RiskCheckResult:
        """Halt ALL trading if trailing drawdown exceeds threshold.

        This is the nuclear option — 0.6% drawdown from peak = full halt.
        """
        if self._peak_equity == 0:
            return RiskCheckResult(
                layer="L5_DRAWDOWN_VETO",
                passed=True,
                reason="No equity tracked yet",
            )

        drawdown_pct = (self._peak_equity - self._current_equity) / self._peak_equity * 100

        if drawdown_pct >= self._max_drawdown_pct:
            self._halted = True
            self._halt_reason = f"Trailing drawdown: {drawdown_pct:.3f}%"
            return RiskCheckResult(
                layer="L5_DRAWDOWN_VETO",
                passed=False,
                reason=(
                    f"PORTFOLIO HALT: {drawdown_pct:.3f}% drawdown "
                    f"(max: {self._max_drawdown_pct:.1f}%). "
                    f"Peak=${self._peak_equity:.2f}, Current=${self._current_equity:.2f}"
                ),
                severity=1.0,
            )

        return RiskCheckResult(
            layer="L5_DRAWDOWN_VETO",
            passed=True,
            reason=f"Drawdown safe: {drawdown_pct:.3f}% (max: {self._max_drawdown_pct:.1f}%)",
        )

    # ─── Layer 6: Cascade Detection ──────────────────────────────────────

    def _check_cascade_detection(
        self,
        oi_change_pct: float = 0.0,
        price_velocity: float = 0.0,
    ) -> RiskCheckResult:
        """Detect liquidation cascades via open interest drop + price velocity.

        During a cascade: OI drops sharply (liquidations closing) while
        price moves rapidly in one direction. This is the most dangerous
        time to enter a position.
        """
        is_cascade = (
            abs(oi_change_pct) > self._cascade_oi_drop_threshold
            and abs(price_velocity) > self._cascade_velocity_threshold
        )

        if is_cascade:
            return RiskCheckResult(
                layer="L6_CASCADE",
                passed=False,
                reason=(
                    f"LIQUIDATION CASCADE DETECTED: "
                    f"OI change={oi_change_pct:+.2f}%, "
                    f"Price velocity=${price_velocity:.2f}/sec"
                ),
                severity=1.0,
            )

        return RiskCheckResult(
            layer="L6_CASCADE",
            passed=True,
            reason=f"No cascade: OI={oi_change_pct:+.2f}%, vel=${price_velocity:.2f}/s",
        )

    # ─── Layer 7: Correlation Check ──────────────────────────────────────

    def _check_correlation(
        self,
        symbol: str,
        current_positions: list[dict],
    ) -> RiskCheckResult:
        """Reject if new position is too correlated with existing portfolio.

        Uses a simplified approach: BTC and ETH are highly correlated (~0.85),
        so holding both at 5x leverage is effectively 10x on the same bet.

        Correlation matrix (simplified, hardcoded for V1):
        - BTC ↔ ETH: 0.85
        - BTC ↔ SOL: 0.75
        - ETH ↔ SOL: 0.78
        - Everything else: 0.5 (assumed moderate correlation)
        """
        # V1: Simple correlation matrix for major pairs
        _CORR: dict[tuple[str, str], float] = {
            ("BTC", "ETH"): 0.85,
            ("BTC", "SOL"): 0.75,
            ("ETH", "SOL"): 0.78,
            ("BTC", "AVAX"): 0.70,
            ("ETH", "AVAX"): 0.72,
        }

        def _base_asset(sym: str) -> str:
            """Extract base asset from ccxt symbol format."""
            return sym.split("/")[0] if "/" in sym else sym

        new_asset = _base_asset(symbol)
        max_correlation = 0.0
        correlated_with = ""

        for pos in current_positions:
            existing_asset = _base_asset(pos.get("symbol", ""))
            if existing_asset == new_asset:
                continue  # Adding to same position is fine

            # Check both directions in correlation matrix
            sorted_assets = sorted([new_asset, existing_asset])
            pair = (sorted_assets[0], sorted_assets[1])
            corr = _CORR.get(pair, 0.5)  # Default 0.5 for unknown pairs

            if corr > max_correlation:
                max_correlation = corr
                correlated_with = existing_asset

        if max_correlation > self._correlation_threshold:
            return RiskCheckResult(
                layer="L7_CORRELATION",
                passed=False,
                reason=(
                    f"Too correlated: {new_asset}↔{correlated_with} "
                    f"= {max_correlation:.2f} (max: {self._correlation_threshold:.2f})"
                ),
                severity=0.6,
            )

        return RiskCheckResult(
            layer="L7_CORRELATION",
            passed=True,
            reason=f"Correlation safe: max={max_correlation:.2f}",
        )

    # ─── Layer 8: ADL Awareness ──────────────────────────────────────────

    def _check_adl_risk(
        self,
        adl_quartile: int = 0,
    ) -> RiskCheckResult:
        """Reduce size when auto-deleverage risk is high.

        On Hyperliquid, if your position is in the top ADL quartile (4),
        you may be forcefully deleveraged even if not liquidated.

        Quartiles: 0 = unknown, 1 = low risk, 4 = high risk.
        """
        if adl_quartile >= 4:
            return RiskCheckResult(
                layer="L8_ADL",
                passed=False,
                reason=f"ADL risk HIGH (quartile={adl_quartile}): reduce exposure",
                severity=0.7,
            )

        if adl_quartile >= 3:
            return RiskCheckResult(
                layer="L8_ADL",
                passed=True,
                reason=f"ADL risk ELEVATED (quartile={adl_quartile}): consider reducing",
                severity=0.3,
            )

        return RiskCheckResult(
            layer="L8_ADL",
            passed=True,
            reason=f"ADL risk low (quartile={adl_quartile})",
        )

    # ─── Main Evaluation ─────────────────────────────────────────────────

    def evaluate_entry(
        self,
        symbol: str,
        side: str,
        size_usd: float,
        leverage: int,
        mark_price: float,
        last_traded_price: float | None = None,
        liquidation_price: float | None = None,
        funding_rate: float = 0.0,
        available_margin: float = 0.0,
        required_margin: float = 0.0,
        current_positions: list[dict] | None = None,
        oi_change_pct: float = 0.0,
        price_velocity: float = 0.0,
        adl_quartile: int = 0,
    ) -> list[RiskCheckResult]:
        """Run all 8 risk layers on a proposed trade.

        Returns list of RiskCheckResults. ALL must pass for trade approval.
        """
        results: list[RiskCheckResult] = []

        # Layer 1: Liquidation price gate
        results.append(self._check_liquidation_gate(mark_price, liquidation_price, side))

        # Layer 2: Mark price protection
        ltp = last_traded_price or mark_price
        results.append(self._check_mark_price_protection(mark_price, ltp))

        # Layer 3: Tiered margin check
        results.append(self._check_margin_adequacy(available_margin, required_margin))

        # Layer 4: Funding erosion
        results.append(self._check_funding_erosion(symbol, funding_rate, size_usd, side))

        # Layer 5: Portfolio drawdown veto
        results.append(self._check_drawdown_veto())

        # Layer 6: Cascade detection
        results.append(self._check_cascade_detection(oi_change_pct, price_velocity))

        # Layer 7: Correlation check
        positions = current_positions or []
        results.append(self._check_correlation(symbol, positions))

        # Layer 8: ADL awareness
        results.append(self._check_adl_risk(adl_quartile))

        # Log summary
        failed = [r for r in results if not r.passed]
        if failed:
            for r in failed:
                logger.warning("RISK VETO [%s]: %s", r.layer, r.reason)
        else:
            logger.info(
                "RISK APPROVED: %s %s %s $%.0f @ %dx",
                symbol, side, "entry", size_usd, leverage,
            )

        return results

    @staticmethod
    def all_passed(results: list[RiskCheckResult]) -> bool:
        """Check if all risk layers passed."""
        return all(r.passed for r in results)

    # ─── Equity Updates ──────────────────────────────────────────────────

    def update_equity(self, new_equity: float) -> None:
        """Update current equity and peak for drawdown tracking."""
        self._current_equity = new_equity
        if new_equity > self._peak_equity:
            self._peak_equity = new_equity

    def record_trade_pnl(self, pnl: float) -> None:
        """Record a closed trade's P&L."""
        self._current_equity += pnl
        if self._current_equity > self._peak_equity:
            self._peak_equity = self._current_equity
        if pnl < 0:
            self._consecutive_losses += 1
        else:
            self._consecutive_losses = 0

    def record_funding_payment(self, symbol: str, amount: float) -> None:
        """Record a funding payment for a symbol."""
        if symbol not in self._funding_trackers:
            self._funding_trackers[symbol] = FundingTracker(symbol=symbol)
        self._funding_trackers[symbol].cumulative_funding += amount

    @property
    def is_halted(self) -> bool:
        return self._halted

    @property
    def halt_reason(self) -> str:
        return self._halt_reason

    def reset_halt(self) -> None:
        """Manual reset of portfolio halt (requires operator intervention)."""
        self._halted = False
        self._halt_reason = ""
        logger.warning("RISK HALT MANUALLY RESET by operator")

    def get_status(self) -> dict[str, Any]:
        """Current risk engine status for dashboard/monitoring."""
        dd = 0.0
        if self._peak_equity > 0:
            dd = (self._peak_equity - self._current_equity) / self._peak_equity * 100
        return {
            "capital": self._capital,
            "current_equity": self._current_equity,
            "peak_equity": self._peak_equity,
            "drawdown_pct": round(dd, 4),
            "max_drawdown_pct": self._max_drawdown_pct,
            "halted": self._halted,
            "halt_reason": self._halt_reason,
            "consecutive_losses": self._consecutive_losses,
            "funding_trackers": {
                s: {"cumulative": t.cumulative_funding, "cost_pct": t.funding_cost_pct}
                for s, t in self._funding_trackers.items()
            },
        }
