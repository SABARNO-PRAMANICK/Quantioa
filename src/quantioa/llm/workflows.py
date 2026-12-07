"""
LangGraph Trading Decision Workflow.

Models the AI-augmented trading decision pipeline as a stateful graph:

    ┌──────────────┐
    │ Analyze      │ ← Indicators + market data
    │ Performance  │
    └──────┬───────┘
           │
    ┌──────▼───────┐
    │  Optimize    │ ← AI model with reasoning
    │  Parameters  │
    └──────┬───────┘
           │
    ┌──────▼───────┐
    │  Sentiment   │ ← Perplexity Sonar Pro
    │  Analysis    │
    └──────┬───────┘
           │
    ┌──────▼───────┐
    │  Validate    │ ← AI model (continued reasoning)
    │  Decision    │
    └──────┬───────┘
           │
    ┌──────▼───────┐
    │  Generate    │ ← Final signal + explanation
    │  Signal      │
    └──────────────┘

Each node processes the shared state and passes it forward.
Conditional edges handle retries and fallbacks.
"""

from __future__ import annotations

import json
import logging
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph

from quantioa.llm.client import (
    chat_continuation,
    chat_with_reasoning,
    sentiment_query,
)
from quantioa.prompts import optimization as opt_prompts
from quantioa.qs_api.partitioning import MultiAgentCapitalPartitioner
from quantioa.qs_api.qdt_router import QuantumDecisionRouter
from quantioa.qs_api.snn_filter import AdaptiveZScoreTrigger, LeakyIntegrateAndFireSNN
from quantioa.qs_api.vt_obpi import VolatilityTargetedOBPI

_azte = AdaptiveZScoreTrigger(window_size=60, z_threshold=2.0)
_snn = LeakyIntegrateAndFireSNN(membrane_time_constant=10.0, threshold=1.0)
_vt_obpi = VolatilityTargetedOBPI(target_volatility=0.50)

# FLC: Default GP first-loss risk budget (overridden by backtest state if present)
_DEFAULT_GP_FLC_CUSHION = 3000.0

logger = logging.getLogger(__name__)


# ─── State Schema ──────────────────────────────────────────────────────────────


class TradingDecisionState(TypedDict, total=False):
    """State passed between LangGraph nodes."""

    # Input
    symbol: str
    indicators: dict[str, float]
    current_params: dict[str, float]
    recent_performance: dict[str, float]
    current_total_capital: float  # Added for QS-API
    peak_equity: float  # Added for dynamic floor
    recent_candles: list[dict]  # Sliding window of preceding candles
    trigger_reason: str  # e.g. PERIODIC_60M, CONFIRMED_BREAKOUT, ANOMALY, RETRACTION
    is_anomaly: bool  # True if anomaly/retraction/breakout triggered

    # Agent State Vectors
    macro_state: dict[str, Any]
    sentiment_text: str
    sentiment_score: float
    intraday_sentiment_score: float
    macro_sentiment_score: float
    session_sentiment_score: float
    sentiment_horizons: dict[str, Any]
    execution_directive: dict[str, Any]
    sentiment_factors: dict[str, float]

    technical_signal: str  # BUY/SELL/HOLD from tech agent
    technical_confidence: float
    technical_reasoning: str

    risk_approval: bool  # from risk agent
    risk_multiplier: float
    suggested_stop_loss: float | None
    suggested_target: float | None
    authorized_invalidation_level: str | None  # AI-defined exit thesis

    final_signal: str  # from PM orchestrator
    confidence: float
    reasoning: str

    # Trajectory Telemetry
    system_prompt: str
    user_prompt: str
    raw_response: str
    raw_parsed_json: dict[str, Any]
    latency_ms: int
    token_metrics: dict[str, int]
    deployed_model: str
    route_id: str
    vt_obpi_put_delta: float
    qdt_approved: bool
    qdt_effective_confidence: float
    azte_anomaly: bool
    snn_absorbed: bool
    pm_veto_enacted: bool
    pm_veto_reason: str | None

    # Control
    error: str | None
    retry_count: int


# ─── Node Functions ────────────────────────────────────────────────────────────


async def node_macro_agent(state: TradingDecisionState) -> TradingDecisionState:
    """Agent 1: Macroeconomic & Volatility Analyst
    Ingests NATR (VIX Surrogate) and 3000-EMA structural trend,
    outputting a deterministic global system regime.
    """
    indicators = state.get("indicators", {})

    macro_vector = {
        "regime": indicators.get("market_regime", "UNKNOWN"),
        "volatility": indicators.get("volatility_regime", "NORMAL"),
        "natr": indicators.get("natr", 0.0),
        "price_vs_ema": indicators.get("price_vs_ema3000_pct", 0.0),
        "close_vs_vwap": indicators.get("close_vs_vwap_pct", 0.0),
    }

    return {**state, "macro_state": macro_vector}


async def node_technical_agent(state: TradingDecisionState) -> TradingDecisionState:
    """Agent 2: Technical Quantitative Agent (LLM)
    Evaluates the 4-layer confluence matrix with CoT reasoning.
    Returns a weighted signal + mandatory stop/target/invalidation params.
    """
    macro_state = state.get("macro_state", {})
    indicators = state.get("indicators", {})
    sentiment_score = state.get("sentiment_score", 0.0)
    intraday_score = state.get("intraday_sentiment_score", sentiment_score)
    macro_score = state.get("macro_sentiment_score", sentiment_score)
    recent_candles = state.get("recent_candles", [])

    try:
        # Prompt-Level State Injection with Multi-Horizon Relativity
        market_regime = indicators.get("market_regime", "NEUTRAL")

        # Multi-Horizon Confluence Check:
        # If intraday tape (1h-4h) shows positive bounce while macro (72h) is negative,
        # an intraday trader must NOT be locked into SHORT_ONLY!
        if intraday_score >= 0.15 and macro_score <= -0.20:
            market_regime = "COUNTER_TREND_RELIEF"
            directional_mode = "TWO_WAY"
            trend_guidance = (
                f"Multi-day macro backdrop is restrictive ({macro_score:+.2f}), but immediate intraday tape (1h-4h) "
                f"is actively bullish ({intraday_score:+.2f}) off support. High-probability LONG scalps are PERMITTED "
                f"toward overhead resistance ($83,800 - $84,200). Enforce strict invalidation stop loss below local low."
            )
        elif intraday_score <= -0.15 and macro_score >= 0.20:
            market_regime = "INTRADAY_PULLBACK"
            directional_mode = "TWO_WAY"
            trend_guidance = (
                f"Macro backdrop is bullish ({macro_score:+.2f}), but immediate intraday tape is pulling back "
                f"({intraday_score:+.2f}). Look for oversold bounce entries or short-term hedge scalps."
            )
        elif sentiment_score <= -0.30:
            market_regime = "BEARISH"
            directional_mode = "SHORT_ONLY"
            trend_guidance = "Focus on identifying high-probability short trend entries and breakdowns. If the market is rallying or indicators conflict, output HOLD rather than LONG."
        elif sentiment_score >= 0.30:
            market_regime = "BULLISH"
            directional_mode = "LONG_ONLY"
            trend_guidance = "Focus on identifying high-probability long trend entries. If the market is pulling back or indicators conflict, output HOLD rather than SHORT."
        else:
            directional_mode = "TWO_WAY"
            trend_guidance = "You may evaluate both LONG and SHORT setups based on technical momentum, volume profile, and sentiment confluence. Output HOLD if confluence is weak."

        macro_state["regime"] = market_regime
        indicators["market_regime"] = market_regime

        dynamic_constraints = f"""
[EXECUTION ENVELOPE CONSTRAINTS]
The portfolio trades with an intraday edge capturing fast momentum while respecting macro boundaries.
Cost-Awareness Rule: round-trip taker cost is ~5 bps of price. Never request a directional flip on micro-noise (EMA9/EMA21 separation or |MACD histogram| below the cost hurdle) — output HOLD instead.
Micro Hysteresis Regime State: {market_regime}
Execution Constraint Mode: {directional_mode}
Composite Sentiment Score: {sentiment_score:.2f} (Intraday Tape 1h-4h: {intraday_score:+.2f}, Macro 72h: {macro_score:+.2f})
DIRECTIONAL GUIDANCE: {trend_guidance}
"""
        system_content = opt_prompts.SYSTEM + "\n" + dynamic_constraints
        user_content = opt_prompts.user_prompt(
            indicators, macro_state, sentiment_score=sentiment_score, recent_candles=recent_candles
        )

        trigger_reason = state.get("trigger_reason", "PERIODIC_60M")
        is_anomaly = state.get("is_anomaly", False) or trigger_reason in ("CONFIRMED_BREAKOUT", "ANOMALY", "RETRACTION")
        target_model = "alpha-generator-anomaly" if is_anomaly else "alpha-generator-routine"

        response = await chat_with_reasoning(
            messages=[
                {"role": "system", "content": system_content},
                {"role": "user", "content": user_content},
            ],
            model=target_model,
            enable_reasoning=is_anomaly,
            temperature=0.0,
        )

        content = response["content"]
        parsed = _extract_json(content)

        native_reasoning = response.get("reasoning_details") or ""
        json_reasoning = parsed.get("reasoning", "")

        final_reasoning = json_reasoning
        if native_reasoning:
            final_reasoning = f"{json_reasoning}\n\n[Native CoT]: {native_reasoning}".strip()
        elif not json_reasoning or json_reasoning == "No valid JSON reasoning emitted":
            final_reasoning = "No reasoning emitted by model."

        return {
            **state,
            "technical_signal": parsed.get("signal") or parsed.get("action", "HOLD"),
            "technical_confidence": float(parsed.get("confidence", 0.0)),
            "technical_reasoning": final_reasoning,
            "suggested_stop_loss": parsed.get("suggested_stop_loss"),
            "suggested_target": parsed.get("suggested_target"),
            "authorized_invalidation_level": parsed.get("invalidation_condition"),
            # Trajectory Telemetry
            "system_prompt": system_content,
            "user_prompt": user_content,
            "raw_response": content,
            "raw_parsed_json": parsed,
            "latency_ms": int(response.get("latency_ms", 0)),
            "token_metrics": {
                "prompt_tokens": int(response.get("prompt_tokens", 0)),
                "completion_tokens": int(response.get("completion_tokens", 0)),
                "reasoning_tokens": int(response.get("reasoning_tokens", 0)),
            },
            "deployed_model": response.get("model", "gemini/gemini-3.5-flash-lite"),
            "route_id": response.get("route_id", "gemini-01-flash-lite"),
        }
    except Exception as e:
        logger.error("Technical Agent failed: %s", e)
        return {
            **state,
            "technical_signal": "HOLD",
            "technical_confidence": 0.0,
            "error": f"Technical agent failed: {e}",
            "system_prompt": system_content if "system_content" in locals() else "",
            "user_prompt": user_content if "user_content" in locals() else "",
        }


async def node_sentiment_agent(state: TradingDecisionState) -> TradingDecisionState:
    """Agent 0: Market Sentiment & Context Analyst (Python Node)
    Reads cached MACRO sentiment to provide qualitative context before Technical evaluation.
    """
    symbol = state.get("symbol", "BTC/USDC:USDC")

    try:
        import os

        from quantioa.config import settings
        from quantioa.services.sentiment.cache import SentimentCache
        from quantioa.services.sentiment.reader import SentimentReader

        # Sentiment lives in the shared dedicated Redis namespace (DB 0); the
        # host service's own REDIS_URL may point at a different DB entirely.
        cache = SentimentCache(
            redis_url=os.environ.get("SENTIMENT_REDIS_URL") or settings.redis_url
        )
        await cache.connect()
        reader = SentimentReader(cache)
        sentiment = await reader.get_sentiment(symbol)

        if sentiment.available:
            logger.info(
                "Using cached sentiment for %s (composite=%.2f, intraday=%.2f, macro=%.2f, age=%.1fh, stale=%s)",
                symbol,
                sentiment.score,
                sentiment.intraday_score,
                sentiment.macro_score,
                sentiment.age_hours,
                sentiment.stale,
            )
            return {
                **state,
                "sentiment_text": sentiment.summary,
                "sentiment_score": sentiment.score,
                "intraday_sentiment_score": sentiment.intraday_score if sentiment.intraday_score != 0.0 else sentiment.score,
                "macro_sentiment_score": sentiment.macro_score if sentiment.macro_score != 0.0 else sentiment.score,
                "session_sentiment_score": sentiment.session_score if sentiment.session_score != 0.0 else sentiment.score,
                "sentiment_horizons": sentiment.time_horizons,
                "execution_directive": sentiment.execution_directive,
                "sentiment_factors": {
                    "on_chain_flows": sentiment.factors.on_chain_flows,
                    "global_macro": sentiment.factors.global_macro,
                    "regulatory": sentiment.factors.regulatory,
                    "defi_ecosystem": sentiment.factors.defi_ecosystem,
                    "derivatives_positioning": sentiment.factors.derivatives_positioning,
                },
            }
        elif "sentiment_score" in state:
            _s_score = float(state.get("sentiment_score", 0.0))
            _s_text = str(state.get("sentiment_text", "Historical Regime Sentiment"))
            logger.info("Using state-passed historical sentiment for %s (score=%.2f)", symbol, _s_score)
            return {
                **state,
                "sentiment_text": _s_text,
                "sentiment_score": _s_score,
                "sentiment_factors": {
                    "on_chain_flows": _s_score,
                    "global_macro": _s_score,
                    "regulatory": _s_score,
                    "defi_ecosystem": _s_score,
                    "derivatives_positioning": _s_score,
                },
            }
        else:
            logger.info("No cached sentiment for %s, using neutral", symbol)
            return {
                **state,
                "sentiment_text": sentiment.summary,
                "sentiment_score": sentiment.score,
                "sentiment_factors": {
                    "on_chain_flows": sentiment.factors.on_chain_flows,
                    "global_macro": sentiment.factors.global_macro,
                    "regulatory": sentiment.factors.regulatory,
                    "defi_ecosystem": sentiment.factors.defi_ecosystem,
                    "derivatives_positioning": sentiment.factors.derivatives_positioning,
                },
            }
    except Exception as e:
        logger.error("Sentiment cache read failed: %s", e)
        _fallback_score = float(state.get("sentiment_score", 0.0))
        _fallback_text = str(state.get("sentiment_text", "Macro sentiment data unavailable. Defaulting to neutral (0.0) for crypto markets."))
        logger.info("Sentiment fallback: using score (%+.2f)", _fallback_score)
        return {
            **state,
            "sentiment_text": _fallback_text,
            "sentiment_score": _fallback_score,
            "error": f"Sentiment cache read failed: {e}",
        }


async def node_risk_agent(state: TradingDecisionState) -> TradingDecisionState:
    """Agent 3: Risk Management Agent (Python Node)
    Dynamically dictates stop multipliers based on the VIX proxy.
    Validates structural sizing constraints.
    """
    macro_state = state.get("macro_state", {})
    natr = macro_state.get("natr", 0.0)

    # Adaptive ATR Multiplier computation
    if natr > 0.20:
        multiplier = 3.0  # CRISIS
    elif natr > 0.15:
        multiplier = 2.5  # ELEVATED
    else:
        multiplier = 2.0  # CALM (Lowered from 3.5 generic)

    # In a full deployment, this computes empirical Kelly Fraction against real-time RAG memory.
    # We pass the multiplier to the state to force the backend entry to honor it.
    return {
        **state,
        "risk_approval": True,  # Final checks run in Orchestrator
        "risk_multiplier": multiplier,
        "suggested_stop_loss": None,  # Rely on multiplier native fallback
        "suggested_target": None,  # Handled natively
    }


async def node_pm_orchestrator(state: TradingDecisionState) -> TradingDecisionState:
    """Agent 4: PM Execution Orchestrator (Apex Node)
    Reviews the Technical Agent's signal vs Risk limits.
    In the multi-agent graph, this enforces the total systemic veto.
    """
    technical_signal = state.get("technical_signal", "HOLD")
    technical_confidence = state.get("technical_confidence", 0.0)
    macro_state = state.get("macro_state", {})
    risk_approval = state.get("risk_approval", False)

    if not risk_approval:
        return {
            **state,
            "final_signal": "HOLD",
            "confidence": 0.0,
            "reasoning": "VETO: Risk Management constraints violated.",
        }

    reasoning = state.get("technical_reasoning", "")

    # ─── QS-API Integration: AZTE Continuous Pre-Filter ──────────────────────────
    # The AZTE must be updated unconditionally on EVERY tick to maintain its rolling 
    # volatility window. If we only update it during QDT approvals, it misses 99% of data.
    current_price = state.get("indicators", {}).get("close", 1.0)
    synaptic_current = abs(state.get("indicators", {}).get("close_vs_vwap_pct", 0.0))
    is_anomaly = _azte.update_and_check(current_price)
    # ──────────────────────────────────────────────────────────────────────────────

    # ─── QS-API Integration: Phase 1 ──────────────────────────────────────────────
    # Instantiate the partitioner and QDT router to evaluate the signal.
    # In a real environment, total_capital comes from live brokers/risk engines.
    # Here we mock live capital state for the backtest orchestrator if not provided.
    current_total_capital = state.get("current_total_capital", 100000.0)  # Real equity
    gp_cushion = state.get("gp_flc_cushion", _DEFAULT_GP_FLC_CUSHION)  # GP risk budget
    vol_30d = macro_state.get("natr", 0.1)
    
    market_regime = state.get("indicators", {}).get("market_regime", "NEUTRAL")

    # ─── PRE-ROUTER HARD STOP: Real Equity Floor Check ────────────────────────
    # This checks the REAL equity (not the router's virtual capital).
    # If real equity has dropped below the Absolute Floor ($100k - GP Cushion), freeze.
    absolute_floor = 100000.0 - gp_cushion
    if current_total_capital < absolute_floor:
        return {
            **state,
            "final_signal": "HOLD",
            "confidence": 0.0,
            "reasoning": reasoning + f"\nCRISIS VETO: Real equity below absolute floor (${absolute_floor:,.0f}). All trading halted.",
        }

    # ─── MACRO ANTI-TREND FILTER ──────────────────────────────────────────────────
    # If the technical signal explicitly fights the macro regime (e.g. shorting a bull run),
    # we VETO it immediately to prevent whipsawing.
    if market_regime in ["BULLISH", "EXTREME_BULL"] and technical_signal == "SHORT":
        return {**state, "final_signal": "HOLD", "confidence": 0.0, "reasoning": reasoning + "\nVETO: Blocked SHORT signal during BULLISH regime."}
    elif market_regime in ["BEARISH", "EXTREME_BEAR"] and technical_signal == "LONG":
        return {**state, "final_signal": "HOLD", "confidence": 0.0, "reasoning": reasoning + "\nVETO: Blocked LONG signal during BEARISH regime."}

    # ─── QS-API Integration: Phase 2 (VT-OBPI Portfolio Insurance) ──────────────
    peak_equity = state.get("peak_equity", current_total_capital)
    dynamic_floor = max(absolute_floor, peak_equity - 0.015 * peak_equity)

    ideal_weight, _, _ = _vt_obpi.calculate_bands(
        spot_price=current_total_capital,
        floor_value=dynamic_floor,
        time_elapsed=0.01
    )
    if ideal_weight < 0.05:
        return {**state, "final_signal": "HOLD", "confidence": 0.0, "reasoning": reasoning + f"\n[QS-API] VETO: VT-OBPI Put Delta ({ideal_weight:.2f}) critically low. Halted to protect floor."}

    # Calculate dynamic simulated max loss (e.g. 2x ATR on a 5% allocation)
    atr = state.get("indicators", {}).get("atr", 10.0)
    qty = (current_total_capital * 0.05) / max(current_price, 1.0)
    simulated_max_loss = qty * (2 * atr)

    if technical_signal != "HOLD":
        # ─── FLC Architecture: GP Cushion as QDT Router Risk Budget ───────────
        # The GP's first-loss cushion is added ONLY for the QDT router's
        # CapitalState calculation. It does NOT inflate actual trading capital.
        # This gives the router a mathematical risk buffer so it can boost
        # 70% signals into 85%+ execution range from Day 1.
        routing_capital = current_total_capital + gp_cushion
        partitioner = MultiAgentCapitalPartitioner(
            initial_capital=100000.0, locked_profit_fraction=0.5
        )
        capital_state = partitioner.get_state(routing_capital)

        qdt_router = QuantumDecisionRouter(baseline_threshold=0.85)

        effective_confidence, approved, qs_api_reason = qdt_router.process_signal(
            raw_confidence=technical_confidence,
            vol_30d=vol_30d,
            simulated_max_loss=simulated_max_loss,
            capital_state=capital_state,
        )

        reasoning = f"{reasoning}\n[QS-API] {qs_api_reason}"

        if not approved:
            technical_signal = "HOLD"
            effective_confidence = 0.0
        else:
            # ─── QS-API Integration: Phase 3 (SNN Filter) ─────────────────────
            # If AZTE detected a sudden anomaly, it activates the SNN for this tick.
            if is_anomaly:
                if not _snn.process_current(synaptic_current):
                    technical_signal = "HOLD"
                    effective_confidence = 0.0
                    reasoning += "\n[QS-API] VETO: Scam wick detected. SNN absorbed the noise."
            # ──────────────────────────────────────────────────────────────────
    else:
        effective_confidence = technical_confidence
    # ──────────────────────────────────────────────────────────────────────────────

    if macro_state.get("volatility") == "CRISIS_MODE" and technical_signal != "HOLD":
        # In actual crisis mode, PM enforces larger delays or specific macro overrides
        pass

    pm_veto_enacted = False
    pm_veto_reason = None
    if technical_signal == "HOLD" and state.get("technical_signal") in ("LONG", "SHORT", "BUY", "SELL"):
        pm_veto_enacted = True
        pm_veto_reason = reasoning

    return {
        **state,
        "final_signal": technical_signal,
        "confidence": effective_confidence,
        "reasoning": reasoning,
        "risk_multiplier": state.get("risk_multiplier", 2.0),
        "vt_obpi_put_delta": ideal_weight if "ideal_weight" in locals() else 1.0,
        "qdt_approved": approved if "approved" in locals() else True,
        "qdt_effective_confidence": effective_confidence,
        "azte_anomaly": is_anomaly if "is_anomaly" in locals() else False,
        "snn_absorbed": not _snn.process_current(synaptic_current) if ("is_anomaly" in locals() and is_anomaly) else False,
        "pm_veto_enacted": pm_veto_enacted,
        "pm_veto_reason": pm_veto_reason,
    }


def build_trading_decision_graph() -> CompiledStateGraph:
    """Build the LangGraph Decentralized Trading Agent Workflow.

    Returns a compiled graph that can be invoked with:
        result = await graph.ainvoke(initial_state)
    """
    graph = StateGraph(TradingDecisionState)

    # 1. Add Specialized Sub-Agents
    graph.add_node("node_sentiment_agent", node_sentiment_agent)
    graph.add_node("node_macro_agent", node_macro_agent)
    graph.add_node("node_technical_agent", node_technical_agent)
    graph.add_node("node_risk_agent", node_risk_agent)
    graph.add_node("node_pm_orchestrator", node_pm_orchestrator)

    # 2. Define Sequential Flow
    graph.set_entry_point("node_sentiment_agent")
    graph.add_edge("node_sentiment_agent", "node_macro_agent")
    graph.add_edge("node_macro_agent", "node_technical_agent")
    graph.add_edge("node_technical_agent", "node_risk_agent")
    graph.add_edge("node_risk_agent", "node_pm_orchestrator")
    graph.add_edge("node_pm_orchestrator", END)

    return graph.compile()


# ─── Helpers ───────────────────────────────────────────────────────────────────


def _extract_json(text: str) -> dict:
    """Best-effort JSON extraction from LLM response text."""
    # Try direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Try to find JSON block in markdown
    for marker in ("```json", "```"):
        if marker in text:
            start = text.index(marker) + len(marker)
            end = text.index("```", start)
            try:
                return json.loads(text[start:end].strip())
            except (json.JSONDecodeError, ValueError):
                pass

    # Try to find JSON object in text
    brace_start = text.find("{")
    brace_end = text.rfind("}") + 1
    if brace_start >= 0 and brace_end > brace_start:
        try:
            return json.loads(text[brace_start:brace_end])
        except json.JSONDecodeError:
            pass

    return {}


def should_retry(state: dict) -> str:
    error = state.get("error")
    retry_count = state.get("retry_count", 0)
    if error and retry_count < 2:
        return "retry"
    return "continue"


async def generate_signal(state: dict) -> dict:
    final_signal = state.get("final_signal", "HOLD")
    confidence = state.get("confidence", 0.0)
    reasoning = state.get("reasoning", "")

    if final_signal != "HOLD":
        if confidence < 0.65:
            final_signal = "HOLD"
        else:
            pct = int(confidence * 100)
            reasoning = f"{reasoning} [Signal: {final_signal} ({pct}% confidence)]"

    return {
        **state,
        "final_signal": final_signal,
        "reasoning": reasoning,
    }
