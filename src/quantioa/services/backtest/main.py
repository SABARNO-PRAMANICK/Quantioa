"""
Quantioa Backtest SSE Microservice

Streams the real TradingLoop + LangGraph AI workflow to the React frontend
via Server-Sent Events (SSE). Every tick, trade, and AI thought is pushed
as a JSON event so the investor sees the system's brain working live.
"""

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.engine.historical_source import HistoricalDataSource
from quantioa.engine.trading_loop import TradingLoop

# Import the real LangGraph AI decision workflow
try:
    from quantioa.llm.workflows import build_trading_decision_graph
    _LANGGRAPH_AVAILABLE = True
except ImportError:
    _LANGGRAPH_AVAILABLE = False

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("backtest_service")

app = FastAPI(title="Quantioa Backtest Service", version="0.1.0")

# CORS for local development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {"status": "healthy", "service": "backtest-service"}


def _format_sse(event_type: str, data: dict) -> str:
    """Format a dict as a Server-Sent Event frame."""
    return f"event: {event_type}\ndata: {json.dumps(data, default=str)}\n\n"


def _find_data_file(data_dir: str = "data", timeframe: str = "3m") -> str | None:
    """Search for the best available historical data file.
    
    Priority:
      1. data/upstox/*_{timeframe}_*.csv
      2. data/upstox/*.csv       (any Upstox CSV)
      3. data/nifty50/*.csv      (bundled sample data)
    """
    base = Path(data_dir)
    
    # Priority 1: Specified timeframe upstox data
    upstox_dir = base / "upstox"
    if upstox_dir.exists():
        for pattern in [f"*_{timeframe}_*.csv", "*.csv"]:
            files = sorted(upstox_dir.glob(pattern))
            if files:
                return str(files[-1])
    
    # Priority 2: Bundled NIFTY50 daily data (for demo fallback)
    nifty_dir = base / "nifty50"
    if nifty_dir.exists():
        files = sorted(nifty_dir.glob("*.csv"))
        if files:
            return str(files[-1])
    
    return None


@app.get("/stream")
async def stream_backtest(
    capital: float = Query(default=10_000_000.0, description="Initial capital in INR"),
    symbol: str = Query(default="NIFTY50", description="Symbol to backtest"),
    timeframe: str = Query(default="3m", description="Timeframe for the backtest"),
    start_date: str | None = Query(default=None, description="Start date (YYYY-MM-DD)"),
    end_date: str | None = Query(default=None, description="End date (YYYY-MM-DD)"),
    throttle_ms: int = Query(default=50, ge=10, le=500, description="Delay between events in ms"),
):
    """Stream a live backtest via Server-Sent Events.
    
    Runs the full TradingLoop (indicators → signals → risk → execution)
    against historical data. When the periodic AI fallback triggers,
    it invokes the real LangGraph multi-agent workflow (OpenRouter LLM).
    """
    data_path = _find_data_file(timeframe=timeframe)
    if not data_path:
        raise HTTPException(
            status_code=400,
            detail=(
                "No historical data found. Please either:\n"
                "  1. Run: python scripts/fetch_upstox_history.py --instrument NSE_EQ|INE848E01016 --interval 3 --start 2025-03-01 --end 2025-03-31\n"
                "  2. Or ensure data/nifty50/NIFTY50_2024.csv exists."
            ),
        )

    logger.info("Starting SSE backtest stream with %s (capital=₹%.0f)", data_path, capital)

    async def event_generator():
        # ── Phase 1: Initialization ──────────────────────────────────
        yield _format_sse("status", {"message": "Connecting to backtest engine..."})

        source = HistoricalDataSource(
            file_path=data_path, 
            symbol=symbol, 
            start_date=start_date, 
            end_date=end_date
        )
        broker = PaperTradingAdapter(initial_capital=capital)

        # Mount the real LangGraph AI workflow
        ai_graph = None
        if _LANGGRAPH_AVAILABLE:
            try:
                ai_graph = build_trading_decision_graph()
                yield _format_sse("log", {
                    "level": "info",
                    "message": "🧠 LangGraph Multi-Agent AI Workflow mounted successfully.",
                })
            except Exception as e:
                logger.warning("LangGraph init failed: %s", e)
                yield _format_sse("log", {
                    "level": "warn",
                    "message": f"LangGraph unavailable ({e}). Using technical filters only.",
                })
        else:
            yield _format_sse("log", {
                "level": "warn",
                "message": "LangGraph not installed. Using technical filters only.",
            })

        loop = TradingLoop(
            broker=broker,
            capital=capital,
            symbol=symbol,
            trade_quantity=1,
        )

        yield _format_sse("config", {
            "capital": capital,
            "symbol": symbol,
            "file": data_path,
            "ai_enabled": ai_graph is not None,
        })

        # ── Phase 2: Tick-by-tick processing ─────────────────────────
        ticks_since_last_ai = 0
        tick_count = 0
        peak_equity = capital
        fallback_ticks = 3 if timeframe == "1m" else 1

        async for event in source.get_events():
            tick_count += 1
            
            # Run through the full production pipeline
            result = await loop.process_tick(event)

            # Current equity from the risk framework
            current_equity = loop.risk.current_equity
            if current_equity > peak_equity:
                peak_equity = current_equity

            # Stream candle data to the chart
            candle = {
                "timestamp": datetime.fromtimestamp(event.timestamp).isoformat(),
                "open": event.open,
                "high": event.high,
                "low": event.low,
                "close": event.close,
                "volume": event.volume,
                "equity": current_equity,
                "drawdown_pct": round(
                    ((peak_equity - current_equity) / peak_equity) * 100, 4
                ) if peak_equity > 0 else 0,
            }

            # ── AI Invocation Logic ──────────────────────────────────
            should_invoke_ai = False
            trigger_reason = ""

            # Check if the non-AI signal generator produced a non-HOLD signal
            signal = result.get("signal")
            if signal is not None:
                sig_val = getattr(signal.signal, "value", str(signal.signal))
                if sig_val != "HOLD":
                    should_invoke_ai = True
                    trigger_reason = f"Indicator signal detected: {sig_val} (conf={signal.confidence:.2f})"

            # Periodic Portfolio Manager Sync (every 3 minutes)
            ticks_since_last_ai += 1
            if ticks_since_last_ai >= fallback_ticks and not should_invoke_ai:
                should_invoke_ai = True
                trigger_reason = "3-Minute Portfolio Manager Sync"

            if should_invoke_ai and ai_graph is not None:
                yield _format_sse("log", {
                    "level": "ai_trigger",
                    "message": f"🧠 Triggering AI: {trigger_reason}",
                })

                try:
                    # Build state from live loop indicators (access internal state directly)
                    # MACD histogram = fast EMA - slow EMA - signal EMA(fast-slow)
                    _macd_fast = loop.indicators.macd._ema_fast.value
                    _macd_slow = loop.indicators.macd._ema_slow.value
                    _macd_line = _macd_fast - _macd_slow
                    _macd_signal = loop.indicators.macd._ema_signal.value
                    _macd_hist = _macd_line - _macd_signal
                    
                    ind_dict = {
                        "rsi": loop.indicators.rsi.value,
                        "atr": loop.indicators.atr.value,
                        "macd_hist": _macd_hist,
                    }

                    # Compute live performance stats
                    trades_list = list(loop.kelly._trades)
                    wins = sum(1 for t in trades_list if t.is_winner)
                    win_rate = (wins / len(trades_list) * 100) if trades_list else 0.0
                    dd_pct = ((peak_equity - current_equity) / peak_equity * 100) if peak_equity > 0 else 0.0

                    initial_state = {
                        "symbol": symbol,
                        "indicators": ind_dict,
                        "current_params": {},
                        "recent_performance": {
                            "total_trades": len(trades_list),
                            "win_rate": win_rate,
                            "max_drawdown": dd_pct,
                            "sharpe_ratio": 0.0,  # live approx not computed per-tick
                        },
                    }

                    yield _format_sse("log", {
                        "level": "ai_thought",
                        "message": f"[Analyze] RSI={ind_dict['rsi']:.1f} ATR={ind_dict['atr']:.4f} MACD_H={ind_dict['macd_hist']:.4f}",
                    })

                    # ── EXECUTE REAL LANGGRAPH WORKFLOW ───────────────
                    graph_result = await ai_graph.ainvoke(initial_state)

                    decision = graph_result.get("final_signal", "HOLD")
                    confidence = graph_result.get("confidence", 0.0)
                    reasoning = graph_result.get("reasoning", "No reasoning returned.")

                    # Truncate reasoning for the terminal display
                    reasoning_short = reasoning[:200] + "..." if len(reasoning) > 200 else reasoning

                    yield _format_sse("log", {
                        "level": "ai_thought",
                        "message": f"[Reasoning] {reasoning_short}",
                    })
                    yield _format_sse("log", {
                        "level": "ai_decision",
                        "message": f"Decision: {decision} (confidence={confidence:.0%})",
                    })

                except Exception as e:
                    logger.error("LangGraph execution failed: %s", e)
                    yield _format_sse("log", {
                        "level": "warn",
                        "message": f"AI error: {e}. Continuing with technical filters.",
                    })

                ticks_since_last_ai = 0

            elif should_invoke_ai and ai_graph is None:
                # No AI available — just log the fallback
                yield _format_sse("log", {
                    "level": "ai_decision",
                    "message": f"[Fallback] Technical filter only: {trigger_reason}",
                })
                ticks_since_last_ai = 0

            # ── Trade Notifications ──────────────────────────────────
            action = result.get("action", "HOLD")
            if action in ("ENTRY", "EXIT", "STOPPED"):
                side = loop._position_side or "FLAT"
                pnl = result.get("pnl", 0.0)
                yield _format_sse("trade", {
                    "action": action,
                    "side": side,
                    "price": event.close,
                    "pnl": round(pnl, 2) if pnl else 0.0,
                    "message": f"{'💸' if action == 'ENTRY' else '🔒'} {action} {side} @ ₹{event.close:,.2f}"
                    + (f" | P&L: ₹{pnl:,.2f}" if pnl else ""),
                })

            # Send tick to frontend
            yield _format_sse("tick", candle)

            # Throttle for smooth chart rendering
            await asyncio.sleep(throttle_ms / 1000.0)

        # ── Phase 3: Final Summary ───────────────────────────────────
        trades_list = list(loop.kelly._trades)
        wins = sum(1 for t in trades_list if t.is_winner)
        total_pnl = loop.stats.total_pnl
        final_equity = loop.risk.current_equity
        total_return_pct = ((final_equity - capital) / capital) * 100
        max_dd_pct = ((peak_equity - min(peak_equity, final_equity)) / peak_equity) * 100 if peak_equity > 0 else 0

        final_stats = {
            "ticks_processed": loop.stats.ticks_processed,
            "total_trades": len(trades_list),
            "wins": wins,
            "win_rate": round((wins / len(trades_list) * 100) if trades_list else 0, 2),
            "total_pnl": round(total_pnl, 2),
            "final_equity": round(final_equity, 2),
            "total_return_pct": round(total_return_pct, 4),
            "max_drawdown_pct": round(max_dd_pct, 4),
            "stops_hit": loop.stats.stops_hit,
        }

        yield _format_sse("status", {"message": "Backtest Complete", "stats": final_stats})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )
