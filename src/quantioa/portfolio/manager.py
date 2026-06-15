"""
Orchestrates multi-symbol allocation for the trading engine.
"""

from __future__ import annotations

import json
import logging
from typing import Dict, List, Optional

from quantioa.config import settings
from .universe import Universe, Nifty50Universe
from .correlation import CorrelationGuard
from .allocator import AssetAllocator
from .rebalancer import PortfolioRebalancer


logger = logging.getLogger(__name__)

# PM system prompt — Chief Risk Officer persona
_PM_SYSTEM_PROMPT = """\
You are the Chief Risk Officer for Quantioa, a crypto perpetual futures \
trading engine on Hyperliquid. A worker agent has submitted a trade proposal \
for your review.

Your job is to evaluate the proposal against the current portfolio state and \
decide whether to APPROVE or DENY execution.

STRICT RULES:
1. DENY if total category exposure (including new trade) would exceed 40%.
2. DENY if total open positions would exceed 8.
3. DENY if available margin is less than 20% of total equity.
4. DENY if the proposed symbol already has 2+ open positions.
5. DENY if worker confidence < 0.6 for a non-anomaly-triggered proposal.
6. APPROVE only if risk/reward from entry/stop/target is credibly > 2:1.
7. DENY if liquidation price is within 3% of current mark price.

Respond ONLY with valid JSON:
{"decision": "APPROVE" | "DENY", "reason": "<max 150 chars>"}
"""


class PortfolioManager:
    """Facade for the Portfolio Diversification Engine."""

    def __init__(self, universe: Optional[Universe] = None):
        self.universe = universe or Nifty50Universe()
        self.correlation_guard = CorrelationGuard(threshold=settings.correlation_threshold)
        self.allocator = AssetAllocator(self.universe)
        self.rebalancer = PortfolioRebalancer(self.universe)

    def is_trade_allowed(self, new_symbol: str, current_symbols: List[str]) -> bool:
        """Check if taking a new position violates the correlation limits."""
        if new_symbol not in self.universe.symbols:
            logger.warning(f"{new_symbol} not in allowed universe. Rejecting.")
            return False
        if not self.correlation_guard.is_trade_allowed(new_symbol, current_symbols):
            logger.info(f"{new_symbol} rejected due to high correlation with existing holdings.")
            return False
        return True

    def allocate_capital(
        self,
        symbol: str,
        total_equity: float,
        current_positions: Dict[str, float],
        base_allocation_pct: Optional[float] = None
    ) -> float:
        """Calculate capital to allocate to a trade."""
        return self.allocator.calculate_allocation(
            symbol=symbol,
            total_equity=total_equity,
            current_positions=current_positions,
            base_allocation_pct=base_allocation_pct
        )

    def check_rebalance_needs(self, total_equity: float, current_positions: Dict[str, float]) -> List[Dict]:
        """Check for positions that have drifted beyond limits."""
        return self.rebalancer.check_drift(total_equity, current_positions)

    def update_price_history(self, symbol: str, price: float) -> None:
        """Update the rolling correlation guard with new closing prices."""
        self.correlation_guard.add_price_point(symbol, price)

    async def evaluate_proposal(
        self,
        proposal,  # TradeProposal — avoid circular import
        portfolio_state: dict,
    ) -> dict:
        """Call the PM LLM to evaluate a worker's trade proposal.

        This is the only place in the swarm where the PM Gemini model runs.
        It evaluates risk, portfolio exposure, margin, and executes the
        Chief Risk Officer decision.

        Args:
            proposal: A TradeProposal dataclass from the worker pool.
            portfolio_state: Dict from get_portfolio_state() with equity,
                margin, open positions, and sector exposure.

        Returns:
            Dict with keys: approved (bool), reason (str).
        """
        from quantioa.llm.client import swarm_inference  # local import to avoid circular

        # Build the PM evaluation prompt
        risk_reward = 0.0
        if proposal.entry_price > 0 and proposal.stop_loss > 0 and proposal.take_profit > 0:
            risk = abs(proposal.entry_price - proposal.stop_loss)
            reward = abs(proposal.take_profit - proposal.entry_price)
            risk_reward = reward / risk if risk > 0 else 0.0

        user_prompt = f"""## Trade Proposal Review

**Symbol:** {proposal.symbol}
**Action:** {proposal.action}
**Entry Price:** ${proposal.entry_price:.2f}
**Stop Loss:** ${proposal.stop_loss:.2f}
**Take Profit:** ${proposal.take_profit:.2f}
**R/R Ratio:** {risk_reward:.2f}:1
**Worker Confidence:** {proposal.confidence:.2f}
**Reasoning:** {proposal.reasoning}

---

## Current Portfolio State

**Total Equity:** ${portfolio_state.get('total_equity', 0):,.0f}
**Available Margin:** ${portfolio_state.get('available_margin', 0):,.0f} \
({portfolio_state.get('margin_pct', 0):.1f}% of equity)
**Open Positions:** {portfolio_state.get('open_positions_count', 0)} / 8 max
**Active Positions for {proposal.symbol}:** {portfolio_state.get('symbol_trades_today', 0)}

**Category Exposure:**
{portfolio_state.get('sector_exposure_text', '_No positions open._')}

Based on the above, APPROVE or DENY this proposal.
"""

        try:
            result = await swarm_inference(
                system_prompt=_PM_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                model=settings.pm_model,
                temperature=0.2,  # PM must be very consistent
                max_tokens=256,
            )
            raw = result["content"].strip()
            # Strip markdown fencing
            if raw.startswith("```"):
                lines = raw.split("\n")
                raw = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

            data = json.loads(raw)
            decision = str(data.get("decision", "DENY")).upper()
            reason = str(data.get("reason", ""))[:200]
            approved = decision == "APPROVE"

        except Exception as exc:  # noqa: BLE001
            logger.error("PM evaluate_proposal: LLM call failed: %s — defaulting to DENY", exc)
            approved = False
            reason = f"PM inference error: {exc}"

        logger.info(
            "PM: %s %s (conf=%.2f) → %s | %s",
            proposal.action, proposal.symbol, proposal.confidence,
            "APPROVED" if approved else "DENIED", reason,
        )
        return {"approved": approved, "reason": reason}

    @staticmethod
    def get_portfolio_state(
        broker_positions: list,
        total_equity: float,
        universe,
        symbol_trades_today: dict | None = None,
    ) -> dict:
        """Build the portfolio state dict for PM evaluation prompts.

        Args:
            broker_positions: List of open position dicts from broker adapter.
            total_equity: Total portfolio equity in USDC.
            universe: Universe instance for sector classification.
            symbol_trades_today: Dict of {symbol: trade_count} for today.

        Returns:
            Structured dict consumed by evaluate_proposal().
        """
        open_count = len(broker_positions)
        allocated = sum(p.get("value", 0) for p in broker_positions)
        margin = total_equity - allocated
        margin_pct = (margin / total_equity * 100) if total_equity > 0 else 0.0

        # Sector exposure
        sector_counts: Dict[str, float] = {}
        for pos in broker_positions:
            sym = pos.get("symbol", "")
            sector = universe.get_sector(sym) if hasattr(universe, "get_sector") else "Unknown"
            pct = (pos.get("value", 0) / total_equity * 100) if total_equity > 0 else 0.0
            sector_counts[sector] = sector_counts.get(sector, 0.0) + pct

        sector_lines = [f"- {s}: {v:.1f}%" for s, v in sector_counts.items()]
        sector_text = "\n".join(sector_lines) if sector_lines else "_No positions open._"

        return {
            "total_equity": total_equity,
            "available_margin": margin,
            "margin_pct": margin_pct,
            "open_positions_count": open_count,
            "sector_exposure_text": sector_text,
            "symbol_trades_today": symbol_trades_today or {},
        }
