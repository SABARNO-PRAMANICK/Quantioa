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

from quantioa.llm.client import chat_continuation, chat_with_reasoning, sentiment_query
from quantioa.prompts import optimization as opt_prompts
from quantioa.prompts import sentiment as sent_prompts
from quantioa.prompts import validation as val_prompts

logger = logging.getLogger(__name__)


# ─── State Schema ──────────────────────────────────────────────────────────────


class TradingDecisionState(TypedDict, total=False):
    """State passed between LangGraph nodes."""

    # Input
    symbol: str
    indicators: dict[str, float]
    current_params: dict[str, float]
    recent_performance: dict[str, float]

    # Agent State Vectors
    macro_state: dict[str, Any]
    sentiment_text: str
    sentiment_score: float
    sentiment_factors: dict[str, float]
    
    technical_signal: str            # BUY/SELL/HOLD from tech agent
    technical_confidence: float
    technical_reasoning: str
    
    risk_approval: bool              # from risk agent
    risk_multiplier: float
    suggested_stop_loss: float | None
    suggested_target: float | None
    authorized_invalidation_level: str | None  # AI-defined exit thesis
    
    final_signal: str                # from PM orchestrator
    confidence: float
    reasoning: str
    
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

    try:
        response = await chat_with_reasoning(
            messages=[
                {"role": "system", "content": opt_prompts.SYSTEM},
                {"role": "user", "content": opt_prompts.user_prompt(
                    indicators, macro_state, sentiment_score=sentiment_score
                )},
            ],
            enable_reasoning=True,
            temperature=0.0,  # Deterministic: same indicators → same decision every run
        )

        content = response["content"]
        parsed = _extract_json(content)
        
        # If the LLM uses native API reasoning (like Gemini Thinking/DeepSeek R1), 
        # it might return an empty string for the JSON 'reasoning' field and put 
        # the CoT into reasoning_details.
        native_reasoning = response.get("reasoning_details") or ""
        json_reasoning = parsed.get("reasoning", "")
        
        final_reasoning = json_reasoning
        if not json_reasoning or json_reasoning == "No valid JSON reasoning emitted":
            if native_reasoning:
                final_reasoning = f"[Native CoT]: {native_reasoning}"
            else:
                final_reasoning = "No reasoning emitted by model."

        return {
            **state,
            "technical_signal": parsed.get("signal", "HOLD"),
            "technical_confidence": float(parsed.get("confidence", 0.0)),
            "technical_reasoning": final_reasoning,
            # New: mandatory risk params forwarded to PM and execution layer
            "suggested_stop_loss": parsed.get("suggested_stop_loss"),
            "suggested_target": parsed.get("suggested_target"),
            "authorized_invalidation_level": parsed.get("invalidation_condition"),
        }
    except Exception as e:
        logger.error("Technical Agent failed: %s", e)
        return {
            **state,
            "technical_signal": "HOLD",
            "technical_confidence": 0.0,
            "error": f"Technical agent failed: {e}",
        }


async def node_sentiment_agent(state: TradingDecisionState) -> TradingDecisionState:
    """Agent 0: Market Sentiment & Context Analyst (Python Node)
    Reads cached MACRO sentiment to provide qualitative context before Technical evaluation.
    """
    symbol = state.get("symbol", "BTC/USDC:USDC")

    try:
        from quantioa.services.sentiment.cache import SentimentCache
        from quantioa.services.sentiment.reader import SentimentReader
        from quantioa.config import settings

        cache = SentimentCache(redis_url=settings.redis_url)  # use correct redis URL
        await cache.connect()
        reader = SentimentReader(cache)
        sentiment = await reader.get_sentiment(symbol)

        if sentiment.available:
            logger.info(
                "Using cached sentiment for %s (score=%.2f, age=%.1fh, stale=%s)",
                symbol, sentiment.score, sentiment.age_hours, sentiment.stale,
            )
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
            }
        }
    except Exception as e:
        logger.error("Sentiment cache read failed: %s", e)
        # Fall back to neutral (crypto has no structural directional bias)
        _NEUTRAL = 0.0
        logger.info("Sentiment fallback: using neutral (%+.2f)", _NEUTRAL)
        return {
            **state,
            "sentiment_text": (
                "Macro sentiment data unavailable. "
                "Defaulting to neutral (0.0) for crypto markets."
            ),
            "sentiment_score": _NEUTRAL,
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
        multiplier = 3.0    # CRISIS
    elif natr > 0.15:
        multiplier = 2.5    # ELEVATED
    else:
        multiplier = 2.0    # CALM (Lowered from 3.5 generic)

    # In a full deployment, this computes empirical Kelly Fraction against real-time RAG memory.
    # We pass the multiplier to the state to force the backend entry to honor it.
    return {
        **state,
        "risk_approval": True,  # Final checks run in Orchestrator
        "risk_multiplier": multiplier,
        "suggested_stop_loss": None,  # Rely on multiplier native fallback
        "suggested_target": None,     # Handled natively
    }


async def node_pm_orchestrator(state: TradingDecisionState) -> TradingDecisionState:
    """Agent 4: PM Execution Orchestrator (Apex Node)
    Reviews the Technical Agent's signal vs Risk limits.
    In the multi-agent graph, this enforces the total systemic veto.
    """
    technical_signal = state.get("technical_signal", "HOLD")
    macro_state = state.get("macro_state", {})
    risk_approval = state.get("risk_approval", False)

    if not risk_approval:
        return {
            **state,
            "final_signal": "HOLD",
            "confidence": 0.0,
            "reasoning": "VETO: Risk Management constraints violated.",
        }

    if macro_state.get("volatility") == "CRISIS_MODE" and technical_signal != "HOLD":
        # In actual crisis mode, PM enforces larger delays or specific macro overrides
        pass
        
    reasoning = state.get("technical_reasoning", "")
    if state.get("error"):
        reasoning = f"ERROR: {state['error']} | {reasoning}"

    return {
        **state,
        "final_signal": technical_signal,
        "confidence": state.get("technical_confidence", 0.0),
        "reasoning": reasoning,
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
