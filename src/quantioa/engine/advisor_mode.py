"""
AI Advisor Mode & Trade Confirmation Queue.

When execution mode is ADVISOR, the engine never places an autonomous entry
trade. Instead, it builds a full AdvisorProposal (entry, size, stop-loss,
take-profit, R:R, Trade/No-Trade zones, volume-adaptive pathway stats, and
Chain-of-Thought reasoning) and waits for explicit user confirmation ("YES").
"""

from __future__ import annotations

import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ExecutionMode(str, Enum):
    ADVISOR = "ADVISOR"  # No trade placed unless user confirms YES
    AUTO = "AUTO"        # Autonomous execution enabled


@dataclass
class AdvisorProposal:
    """Detailed trade recommendation awaiting explicit user confirmation."""

    symbol: str
    side: str               # "BUY" | "SELL"
    direction: str          # "LONG" | "SHORT"
    entry_price: float
    notional_usd: float
    quantity: float
    stop_loss: float
    take_profit: float | None
    risk_reward: float | None
    max_risk_usd: float
    expected_reward_usd: float
    confidence: float
    kelly_fraction: float
    rvol: float
    pathway_count: int
    win_probability: float
    trade_zone: dict[str, Any] | None
    no_trade_zone: dict[str, Any] | None
    reasoning: str
    orderflow_summary: dict[str, Any] | None = None
    source: str = "AI_ADVISOR"
    proposal_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "PENDING"  # PENDING | APPROVED | REJECTED | EXPIRED
    created_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 900.0)
    resolved_at: float | None = None

    def is_expired(self, now: float | None = None) -> bool:
        return (now or time.time()) >= self.expires_at

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "symbol": self.symbol,
            "side": self.side,
            "direction": self.direction,
            "entry_price": round(self.entry_price, 4),
            "notional_usd": round(self.notional_usd, 2),
            "quantity": round(self.quantity, 6),
            "stop_loss": round(self.stop_loss, 4),
            "take_profit": round(self.take_profit, 4) if self.take_profit is not None else None,
            "risk_reward": round(self.risk_reward, 2) if self.risk_reward is not None else None,
            "max_risk_usd": round(self.max_risk_usd, 2),
            "expected_reward_usd": round(self.expected_reward_usd, 2),
            "confidence": round(self.confidence, 3),
            "kelly_fraction": round(self.kelly_fraction, 4),
            "rvol": round(self.rvol, 2),
            "pathway_count": self.pathway_count,
            "win_probability": round(self.win_probability, 3),
            "trade_zone": self.trade_zone,
            "no_trade_zone": self.no_trade_zone,
            "reasoning": self.reasoning,
            "orderflow_summary": self.orderflow_summary,
            "source": self.source,
            "status": self.status,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "resolved_at": self.resolved_at,
        }


class AdvisorManager:
    """Manages execution mode (ADVISOR vs AUTO) and pending confirmations."""

    def __init__(self, initial_mode: ExecutionMode = ExecutionMode.ADVISOR) -> None:
        self.mode: ExecutionMode = initial_mode
        self._pending: dict[str, AdvisorProposal] = {}
        self._history: deque[AdvisorProposal] = deque(maxlen=25)

    @property
    def is_advisor_mode(self) -> bool:
        return self.mode == ExecutionMode.ADVISOR

    def set_mode(self, mode: str | ExecutionMode) -> ExecutionMode:
        resolved = ExecutionMode(str(mode).upper())
        self.mode = resolved
        return self.mode

    def _prune_expired(self) -> None:
        now = time.time()
        expired_ids = [
            pid for pid, p in self._pending.items() if p.is_expired(now)
        ]
        for pid in expired_ids:
            prop = self._pending.pop(pid)
            prop.status = "EXPIRED"
            prop.resolved_at = now
            self._history.append(prop)

    def add_or_update_proposal(self, proposal: AdvisorProposal) -> AdvisorProposal:
        """Queue a proposal, replacing any existing pending one for the same symbol."""
        self._prune_expired()
        existing_ids = [
            pid for pid, p in self._pending.items() if p.symbol == proposal.symbol
        ]
        for pid in existing_ids:
            self._pending.pop(pid, None)
        self._pending[proposal.proposal_id] = proposal
        return proposal

    def get_pending(self, symbol: str | None = None) -> list[AdvisorProposal]:
        self._prune_expired()
        items = list(self._pending.values())
        if symbol:
            items = [p for p in items if p.symbol == symbol]
        items.sort(key=lambda p: p.created_at, reverse=True)
        return items

    def resolve(self, proposal_id: str, approved: bool) -> AdvisorProposal | None:
        """Approve (YES) or reject (NO) a pending proposal."""
        self._prune_expired()
        prop = self._pending.pop(proposal_id, None)
        if prop is None:
            return None
        prop.status = "APPROVED" if approved else "REJECTED"
        prop.resolved_at = time.time()
        self._history.append(prop)
        return prop

    def clear_pending(self) -> None:
        self._pending.clear()

    def to_dict(self) -> dict[str, Any]:
        pending = self.get_pending()
        return {
            "mode": self.mode.value,
            "is_advisor_mode": self.is_advisor_mode,
            "pending_count": len(pending),
            "pending": [p.to_dict() for p in pending],
            "history": [p.to_dict() for p in reversed(self._history)][:10],
        }
