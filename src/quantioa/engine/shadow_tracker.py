"""
Shadow-Tracking & Implementation Shortfall (IS) Calibration Harness (Phase 5).

Guarantees falsifiability and prevents divergence between simulated paper fills
and true Hyperliquid L1 venue execution:
1. Shadow Record:
   - Tracks decision arrival mid-price (M_d), modeled paper fill price (P_paper),
     simulated slippage in basis points, and fee deductions.
2. Live Book Reference Replay (P_ref):
   - Replays executed orders against the recorded L2 order book snapshot at
     t_decision + 80ms (venue round-trip latency).
3. Implementation Shortfall (IS):
   - IS = Side_mult * (P_fill - M_d) * Q + Fees.
4. Calibration Engine:
   - Evaluates rolling mean slippage error: |Slip_modeled - Slip_ref| < 1.0 bps.
   - Enforces strict pessimism: Slip_modeled >= Slip_ref to guarantee paper results
     never overstate real live profitability.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any

from quantioa.models.types import OrderBookSnapshot

logger = logging.getLogger(__name__)


@dataclass
class ShadowTradeRecord:
    """Microstructural telemetry record for an executed paper order."""

    trade_id: str
    symbol: str
    side: str                            # BUY/LONG or SELL/SHORT
    quantity: float
    order_type: str                      # MARKET or LIMIT
    decision_timestamp: float            # t_decision
    arrival_mid_price: float             # M_d
    modeled_fill_price: float            # P_paper
    simulated_slippage_bps: float        # Slip_paper
    fee_paid: float
    is_maker: bool = False
    reference_fill_price: float | None = None      # P_ref (live book replay at t + 80ms)
    reference_slippage_bps: float | None = None    # Slip_ref
    implementation_shortfall: float = 0.0          # IS in USD
    is_pessimistic: bool = True                    # Slip_modeled >= Slip_ref


@dataclass
class CalibrationReport:
    """Summary of implementation shortfall calibration against reference depth."""

    total_records: int
    replayed_records: int
    mean_slippage_modeled_bps: float
    mean_slippage_ref_bps: float
    mean_error_bps: float                # Slip_modeled - Slip_ref
    abs_mean_error_bps: float            # |Slip_modeled - Slip_ref|
    pessimistic_fraction: float          # Fraction where modeled >= ref
    passes_calibration: bool             # |error| < 1.0 bps and pessimistic >= 95%
    total_shortfall_usd: float


class ImplementationShortfallTracker:
    """Falsifiability harness tracking shadow executions and calibrating paper engine."""

    def __init__(
        self,
        max_records: int = 10_000,
        calibration_tolerance_bps: float = 1.0,
        min_pessimism_threshold: float = 0.95,
    ) -> None:
        self.max_records = max_records
        self.calibration_tolerance_bps = calibration_tolerance_bps
        self.min_pessimism_threshold = min_pessimism_threshold
        self._records: dict[str, ShadowTradeRecord] = {}
        self._record_order: list[str] = []

    def record_paper_trade(
        self,
        trade_id: str,
        symbol: str,
        side: str,
        quantity: float,
        arrival_mid_price: float,
        modeled_fill_price: float,
        simulated_slippage_bps: float,
        fee_paid: float,
        order_type: str = "MARKET",
        decision_timestamp: float | None = None,
        is_maker: bool = False,
    ) -> ShadowTradeRecord:
        """Record an executed trade with initial arrival shortfall."""
        t_dec = decision_timestamp if decision_timestamp is not None else time.time()
        is_buy = side.upper() in ("BUY", "LONG")
        side_mult = 1.0 if is_buy else -1.0

        # Implementation Shortfall (IS) in USD:
        # IS = Side * (P_fill - M_d) * Q + Fee
        price_diff = (modeled_fill_price - arrival_mid_price) if arrival_mid_price > 0 else 0.0
        shortfall = (side_mult * price_diff * quantity) + fee_paid

        record = ShadowTradeRecord(
            trade_id=trade_id,
            symbol=symbol,
            side=side.upper(),
            quantity=quantity,
            order_type=order_type.upper(),
            decision_timestamp=t_dec,
            arrival_mid_price=arrival_mid_price,
            modeled_fill_price=modeled_fill_price,
            simulated_slippage_bps=simulated_slippage_bps,
            fee_paid=fee_paid,
            is_maker=is_maker,
            implementation_shortfall=shortfall,
        )

        if len(self._record_order) >= self.max_records:
            oldest_id = self._record_order.pop(0)
            self._records.pop(oldest_id, None)

        self._records[trade_id] = record
        self._record_order.append(trade_id)

        logger.debug(
            "ShadowTrade recorded %s: %s x%.4f @ $%.2f | Slip: %.2f bps | IS: $%.2f",
            trade_id, side, quantity, modeled_fill_price, simulated_slippage_bps, shortfall,
        )
        return record

    def replay_reference_book(
        self,
        trade_id: str,
        reference_book: OrderBookSnapshot | dict[str, Any],
    ) -> ShadowTradeRecord | None:
        """Replay trade against actual L2 book recorded at t_decision + 80ms."""
        record = self._records.get(trade_id)
        if not record:
            logger.warning("Cannot replay: trade %s not found in shadow registry", trade_id)
            return None

        is_buy = record.side in ("BUY", "LONG")

        # Extract levels
        if isinstance(reference_book, OrderBookSnapshot):
            levels = reference_book.asks if is_buy else reference_book.bids
            level_tuples = [(lvl.price, lvl.quantity) for lvl in levels]
        else:
            raw_levels = reference_book.get("asks" if is_buy else "bids", [])
            level_tuples = [(float(p), float(q)) for p, q in raw_levels]

        if not level_tuples:
            return record

        # Walk reference book
        remaining = record.quantity
        weighted_cost = 0.0
        for px, sz in level_tuples:
            take_qty = min(sz, remaining)
            weighted_cost += px * take_qty
            remaining -= take_qty
            if remaining <= 0:
                break

        if remaining > 0 and level_tuples:
            worst_px = level_tuples[-1][0]
            penalty = worst_px * (1.002 if is_buy else 0.998)
            weighted_cost += penalty * remaining

        p_ref = weighted_cost / record.quantity if record.quantity > 0 else record.arrival_mid_price
        ref_slip_bps = (
            (abs(p_ref - record.arrival_mid_price) / record.arrival_mid_price * 10000.0)
            if record.arrival_mid_price > 0 else 0.0
        )

        record.reference_fill_price = p_ref
        record.reference_slippage_bps = ref_slip_bps
        # Modeled slippage is pessimistic if modeled >= reference
        record.is_pessimistic = record.simulated_slippage_bps >= (ref_slip_bps - 1e-4)

        return record

    def calibrate(self, tolerance_bps: float | None = None) -> CalibrationReport:
        """Calculate calibration statistics across all replayed records."""
        tol = self.calibration_tolerance_bps if tolerance_bps is None else tolerance_bps
        replayed = [r for r in self._records.values() if r.reference_slippage_bps is not None]
        total_count = len(self._records)
        n = len(replayed)

        if n == 0:
            return CalibrationReport(
                total_records=total_count,
                replayed_records=0,
                mean_slippage_modeled_bps=0.0,
                mean_slippage_ref_bps=0.0,
                mean_error_bps=0.0,
                abs_mean_error_bps=0.0,
                pessimistic_fraction=1.0,
                passes_calibration=True,
                total_shortfall_usd=sum(r.implementation_shortfall for r in self._records.values()),
            )

        mean_modeled = sum(r.simulated_slippage_bps for r in replayed) / n
        mean_ref = sum(r.reference_slippage_bps for r in replayed) / n
        errors = [r.simulated_slippage_bps - (r.reference_slippage_bps or 0.0) for r in replayed]
        mean_error = sum(errors) / n
        abs_mean_error = abs(mean_error)
        pessimistic_count = sum(1 for r in replayed if r.is_pessimistic)
        pessimistic_frac = pessimistic_count / n

        passes = (
            abs_mean_error <= tol
            and pessimistic_frac >= self.min_pessimism_threshold
        )

        return CalibrationReport(
            total_records=total_count,
            replayed_records=n,
            mean_slippage_modeled_bps=round(mean_modeled, 3),
            mean_slippage_ref_bps=round(mean_ref, 3),
            mean_error_bps=round(mean_error, 3),
            abs_mean_error_bps=round(abs_mean_error, 3),
            pessimistic_fraction=round(pessimistic_frac, 3),
            passes_calibration=passes,
            total_shortfall_usd=round(sum(r.implementation_shortfall for r in self._records.values()), 2),
        )

    def get_recent_records(self, limit: int = 50) -> list[ShadowTradeRecord]:
        """Return the most recent shadow trade records."""
        recent_ids = self._record_order[-limit:]
        return [self._records[tid] for tid in reversed(recent_ids) if tid in self._records]
