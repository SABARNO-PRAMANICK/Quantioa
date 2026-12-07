"""Trajectory Dataset Schema for Quantioa Multi-Agent AI Swarm Engine."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class CandleItem(BaseModel):
    timestamp: float | str = 0.0
    open: float = 0.0
    high: float = 0.0
    low: float = 0.0
    close: float = 0.0
    volume: float = 0.0
    vwap: Optional[float] = None
    spread: Optional[float] = None


class MarketSnapshot(BaseModel):
    current_price: float = 0.0
    indicators: Dict[str, Any] = Field(default_factory=dict)
    microstructure: Dict[str, Any] = Field(default_factory=dict)
    macro_sentiment: Dict[str, Any] = Field(default_factory=dict)
    previous_candles_window: List[Dict[str, Any]] = Field(default_factory=list)


class LLMInteraction(BaseModel):
    agent_role: str = "technical_agent"
    deployed_model: str = "gemini/gemini-3.5-flash-lite"
    route_id: str = "gemini-01-flash-lite"
    latency_ms: int = 0
    token_metrics: Dict[str, int] = Field(default_factory=lambda: {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "reasoning_tokens": 0,
    })
    system_prompt: str = ""
    user_prompt: str = ""
    raw_response_text: str = ""
    extracted_cot_reasoning: str = ""
    parsed_json: Dict[str, Any] = Field(default_factory=dict)


class MultiAgentDeliberation(BaseModel):
    technical_proposed_signal: str = "HOLD"
    technical_confidence: float = 0.0
    risk_multiplier: float = 2.0
    vt_obpi_put_delta: float = 1.0
    qdt_router_approved: bool = True
    qdt_effective_confidence: float = 0.0
    azte_anomaly_detected: bool = False
    snn_scam_wick_absorbed: bool = False
    final_pm_decision: str = "HOLD"
    pm_veto_enacted: bool = False
    pm_veto_reason: Optional[str] = None


class TradeExecution(BaseModel):
    trade_id: Optional[str] = None
    order_placed: bool = False
    entry_price: Optional[float] = None
    position_size_usd: float = 0.0
    quantity: float = 0.0
    side: str = ""
    kelly_fraction_used: float = 0.25
    initial_stop_loss: Optional[float] = None
    initial_take_profit: Optional[float] = None
    predicted_slippage_bps: float = 0.5
    realized_slippage_bps: Optional[float] = None


class ExPostFinancialOutcomes(BaseModel):
    status: str = "PENDING"  # WIN | LOSS | SCRATCH | VETOED_NO_TRADE | PENDING
    forward_returns: Dict[str, Optional[float]] = Field(default_factory=lambda: {
        "t_1m_pct": None,
        "t_3m_pct": None,
        "t_5m_pct": None,
        "t_15m_pct": None,
        "t_1h_pct": None,
    })
    max_favorable_excursion_pct: float = 0.0
    max_adverse_excursion_pct: float = 0.0
    realized_pnl_usd: Optional[float] = None
    realized_pnl_pct: Optional[float] = None
    exit_reason: Optional[str] = None
    holding_duration_seconds: int = 0
    holding_duration_ticks: int = 0
    final_exit_price: Optional[float] = None


class QuantioaTrajectoryRecord(BaseModel):
    trajectory_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    session_id: str = ""
    scenario_name: str = ""
    symbol: str = "BTC/USDT"
    timeframe: str = "1m"
    timestamp_ns: int = Field(default_factory=lambda: int(time.time() * 1_000_000_000))
    timestamp_iso: str = Field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    
    market_snapshot: MarketSnapshot = Field(default_factory=MarketSnapshot)
    llm_interaction: LLMInteraction = Field(default_factory=LLMInteraction)
    multi_agent_deliberation: MultiAgentDeliberation = Field(default_factory=MultiAgentDeliberation)
    trade_execution: TradeExecution = Field(default_factory=TradeExecution)
    ex_post_outcomes: ExPostFinancialOutcomes = Field(default_factory=ExPostFinancialOutcomes)

    def to_flat_dict(self) -> Dict[str, Any]:
        """Flatten record for high-performance tabular Parquet serialization."""
        return {
            "trajectory_id": self.trajectory_id,
            "session_id": self.session_id,
            "scenario_name": self.scenario_name,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "timestamp_ns": self.timestamp_ns,
            "timestamp_iso": self.timestamp_iso,
            
            # Market Snapshot
            "current_price": self.market_snapshot.current_price,
            "rsi": self.market_snapshot.indicators.get("rsi"),
            "atr": self.market_snapshot.indicators.get("atr"),
            "natr": self.market_snapshot.indicators.get("natr"),
            "macd_hist": self.market_snapshot.indicators.get("macd_hist"),
            "ema_3000": self.market_snapshot.indicators.get("ema_3000"),
            "price_vs_ema3000_pct": self.market_snapshot.indicators.get("price_vs_ema3000_pct"),
            "vwap": self.market_snapshot.indicators.get("vwap"),
            "close_vs_vwap_pct": self.market_snapshot.indicators.get("close_vs_vwap_pct"),
            "market_regime": self.market_snapshot.indicators.get("market_regime"),
            "volatility_regime": self.market_snapshot.indicators.get("volatility_regime"),
            "vpin_toxicity": self.market_snapshot.microstructure.get("vpin_toxicity", 0.0),
            "sentiment_score": self.market_snapshot.macro_sentiment.get("score", self.market_snapshot.macro_sentiment.get("sentiment_score", 0.0)),
            "sentiment_summary": self.market_snapshot.macro_sentiment.get("summary", self.market_snapshot.macro_sentiment.get("sentiment_text", "")),
            "recent_candles_json": json.dumps(self.market_snapshot.previous_candles_window, default=str),
            
            # LLM Interaction
            "agent_role": self.llm_interaction.agent_role,
            "deployed_model": self.llm_interaction.deployed_model,
            "route_id": self.llm_interaction.route_id,
            "latency_ms": self.llm_interaction.latency_ms,
            "prompt_tokens": self.llm_interaction.token_metrics.get("prompt_tokens", 0),
            "completion_tokens": self.llm_interaction.token_metrics.get("completion_tokens", 0),
            "system_prompt": self.llm_interaction.system_prompt,
            "user_prompt": self.llm_interaction.user_prompt,
            "raw_response_text": self.llm_interaction.raw_response_text,
            "extracted_cot_reasoning": self.llm_interaction.extracted_cot_reasoning,
            "parsed_json": json.dumps(self.llm_interaction.parsed_json, default=str),
            
            # Risk & Deliberation
            "technical_proposed_signal": self.multi_agent_deliberation.technical_proposed_signal,
            "technical_confidence": self.multi_agent_deliberation.technical_confidence,
            "risk_multiplier": self.multi_agent_deliberation.risk_multiplier,
            "vt_obpi_put_delta": self.multi_agent_deliberation.vt_obpi_put_delta,
            "qdt_router_approved": self.multi_agent_deliberation.qdt_router_approved,
            "qdt_effective_confidence": self.multi_agent_deliberation.qdt_effective_confidence,
            "azte_anomaly_detected": self.multi_agent_deliberation.azte_anomaly_detected,
            "snn_scam_wick_absorbed": self.multi_agent_deliberation.snn_scam_wick_absorbed,
            "final_pm_decision": self.multi_agent_deliberation.final_pm_decision,
            "pm_veto_enacted": self.multi_agent_deliberation.pm_veto_enacted,
            "pm_veto_reason": self.multi_agent_deliberation.pm_veto_reason,
            
            # Execution
            "trade_id": self.trade_execution.trade_id,
            "order_placed": self.trade_execution.order_placed,
            "entry_price": self.trade_execution.entry_price,
            "position_size_usd": self.trade_execution.position_size_usd,
            "quantity": self.trade_execution.quantity,
            "side": self.trade_execution.side,
            
            # Ex-Post Outcomes
            "status": self.ex_post_outcomes.status,
            "return_1m_pct": self.ex_post_outcomes.forward_returns.get("t_1m_pct"),
            "return_3m_pct": self.ex_post_outcomes.forward_returns.get("t_3m_pct"),
            "return_5m_pct": self.ex_post_outcomes.forward_returns.get("t_5m_pct"),
            "return_15m_pct": self.ex_post_outcomes.forward_returns.get("t_15m_pct"),
            "return_1h_pct": self.ex_post_outcomes.forward_returns.get("t_1h_pct"),
            "max_favorable_excursion_pct": self.ex_post_outcomes.max_favorable_excursion_pct,
            "max_adverse_excursion_pct": self.ex_post_outcomes.max_adverse_excursion_pct,
            "realized_pnl_usd": self.ex_post_outcomes.realized_pnl_usd,
            "realized_pnl_pct": self.ex_post_outcomes.realized_pnl_pct,
            "exit_reason": self.ex_post_outcomes.exit_reason,
            "holding_duration_seconds": self.ex_post_outcomes.holding_duration_seconds,
            "final_exit_price": self.ex_post_outcomes.final_exit_price,
        }
