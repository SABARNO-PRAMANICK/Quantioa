"""
Crypto Backtest Adapter — Time Machine Exchange Simulator.

This adapter extends the PaperTradingAdapter logic but implements strict
crypto-native mechanics necessary for robust backtesting:
1. Friction & Slippage Model: Hyperliquid fees (Maker -0.01%, Taker 0.035%) + slippage.
2. 8-Hour Funding Rate Payments: Simulates carrying costs.
3. Time Machine Synchronization: Uses mock_time instead of time.time().
"""

import logging
from dataclasses import dataclass
from typing import Any

from quantioa.broker.paper_adapter import PaperTradingAdapter, PaperPosition, PaperOrder
from quantioa.models.enums import OrderStatus, TradeSide
from quantioa.models.types import Order, OrderResponse, Position

logger = logging.getLogger(__name__)


class CryptoBacktestAdapter(PaperTradingAdapter):
    """Simulated broker for accelerated historical crypto backtesting."""

    def __init__(self, initial_capital: float = 100_000.0) -> None:
        super().__init__(initial_capital)
        self._current_mock_time: float = 0.0
        self._funding_rates: dict[str, float] = {}  # Current funding rate per symbol
        self._volatility_factor: float = 1.0  # Used for synthetic slippage
        
        # Hyperliquid Fee Structure
        self.TAKER_FEE = 0.00035  # 3.5 bps
        self.MAKER_REBATE = -0.00010  # -1.0 bps
        self._total_fees_paid = 0.0
        self._total_funding_paid = 0.0

    # ─── Time Machine ────────────────────────────────────────────────────────

    def set_mock_time(self, timestamp: float) -> None:
        """Advance the internal clock for the backtester."""
        self._current_mock_time = timestamp

    def set_volatility(self, factor: float) -> None:
        """Set current volatility factor to scale slippage."""
        self._volatility_factor = factor

    def set_funding_rate(self, symbol: str, rate: float) -> None:
        """Update the current known funding rate for a symbol."""
        self._funding_rates[symbol] = rate

    # ─── Overrides ──────────────────────────────────────────────────────────

    async def get_funding_rate(self, symbol: str) -> float:
        """Return the historical funding rate."""
        return self._funding_rates.get(symbol, 0.0001)

    async def place_order(self, order: Order) -> OrderResponse:
        """Simulate order fill with fees and synthetic slippage."""
        symbol = order.symbol
        base_price = self._prices.get(symbol, order.price or 0.0)
        qty = order.quantity
        side = order.side.value if hasattr(order.side, "value") else str(order.side)
        side_enum = order.side if isinstance(order.side, TradeSide) else TradeSide(side)

        self._order_counter += 1
        order_id = f"BT-{self._order_counter:05d}"

        # Synthetic Slippage Model (Base slippage + volatility scaling)
        # Assuming market orders for simplicity unless specified
        base_slippage_bps = 2.0  # 2 bps default
        slippage_pct = (base_slippage_bps * self._volatility_factor) / 10000.0
        
        if side == "LONG":
            fill_price = base_price * (1 + slippage_pct)
        else:
            fill_price = base_price * (1 - slippage_pct)

        # Apply Fees (Assuming all market orders = taker fee)
        notional_value = fill_price * qty
        fee = notional_value * self.TAKER_FEE
        self._total_fees_paid += fee
        self._cash -= fee

        # Check if closing or reducing an existing position
        if symbol in self._positions:
            pos = self._positions[symbol]
            if (side == "SHORT" and pos.side == "LONG") or (side == "LONG" and pos.side == "SHORT"):
                # We are reducing or closing the position
                if qty >= pos.quantity:
                    # Full close
                    pnl = pos.unrealized_pnl(fill_price)
                    self._realized_pnl += pnl
                    self._cash += pnl
                    
                    remaining_qty = qty - pos.quantity
                    del self._positions[symbol]
                    logger.debug(
                        "BACKTEST CLOSE %s %s @ $%.2f | P&L: $%.2f | Fee: $%.2f",
                        side, symbol, fill_price, pnl, fee
                    )
                    
                    if remaining_qty > 0:
                        # Open reverse position
                        self._positions[symbol] = PaperPosition(
                            symbol=symbol,
                            side=side,
                            quantity=remaining_qty,
                            entry_price=fill_price,
                            timestamp=self._current_mock_time,
                        )
                        logger.debug("BACKTEST REVERSE OPEN %s %s x%d @ $%.2f", side, symbol, remaining_qty, fill_price)
                else:
                    # Partial close
                    pnl_fraction = qty / pos.quantity
                    total_pnl = pos.unrealized_pnl(fill_price)
                    pnl = total_pnl * pnl_fraction
                    self._realized_pnl += pnl
                    self._cash += pnl
                    pos.quantity -= qty
                    logger.debug(
                        "BACKTEST PARTIAL CLOSE %s %s x%d @ $%.2f | P&L: $%.2f | Remaining: x%d | Fee: $%.2f",
                        side, symbol, qty, fill_price, pnl, pos.quantity, fee
                    )
            else:
                # Add to position
                total_qty = pos.quantity + qty
                pos.entry_price = (pos.entry_price * pos.quantity + fill_price * qty) / total_qty
                pos.quantity = total_qty
                logger.debug(
                    "BACKTEST ADD %s %s +x%d @ avg $%.2f | Fee: $%.2f",
                    side, symbol, qty, pos.entry_price, fee
                )
        else:
            # Open new position
            self._positions[symbol] = PaperPosition(
                symbol=symbol,
                side=side,
                quantity=qty,
                entry_price=fill_price,
                timestamp=self._current_mock_time,
            )
            # DO NOT deduct fill_price * qty from self._cash (perpetual margin model)
            logger.debug("BACKTEST OPEN %s %s x%d @ $%.2f | Fee: $%.2f", side, symbol, qty, fill_price, fee)

        paper_order = PaperOrder(
            order_id=order_id,
            symbol=symbol,
            side=side,
            quantity=qty,
            price=fill_price,
            timestamp=self._current_mock_time,
        )
        self._orders.append(paper_order)

        return OrderResponse(
            order_id=order_id,
            status=OrderStatus.FILLED,
            symbol=symbol,
            side=side_enum,
            quantity=qty,
            filled_price=fill_price,
            filled_quantity=qty,
            timestamp=self._current_mock_time,
        )

    # ─── Backtest Specific Mechanics ────────────────────────────────────────

    def trigger_funding_event(self) -> dict[str, float]:
        """Deducts or adds funding payments for all open positions.
        
        Call this exactly once every 8 simulated hours.
        Returns a dictionary of funding payments by symbol.
        """
        payments = {}
        for symbol, pos in self._positions.items():
            rate = self._funding_rates.get(symbol, 0.0)
            if rate == 0.0:
                continue
            
            mark_price = self._prices.get(symbol, pos.entry_price)
            notional = pos.quantity * mark_price
            
            # Funding is typically paid by longs to shorts when positive.
            funding_payment = notional * rate
            
            if pos.side == "LONG":
                # Longs pay the funding rate
                payment = -funding_payment
            else:
                # Shorts receive the funding rate (if positive, they get money)
                payment = funding_payment
                
            self._cash += payment
            self._total_funding_paid += payment
            payments[symbol] = payment
            
            logger.debug(
                "FUNDING EVENT: %s | Pos: %s | Rate: %.4f%% | Payment: $%.2f",
                symbol, pos.side, rate * 100, payment
            )
        return payments

    def summary(self) -> str:
        base_summary = super().summary()
        return (
            f"{base_summary}\n"
            f"Total Fees Paid: ${self._total_fees_paid:,.2f}\n"
            f"Total Funding :  ${self._total_funding_paid:,.2f}\n"
        )
