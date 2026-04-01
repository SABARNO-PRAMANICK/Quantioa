import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse

from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.engine.data_source import HistoricalDataSource
from quantioa.engine.trading_loop import TradingLoop
from quantioa.models.types import TradeSide

# The real AI logic
try:
    from quantioa.llm.workflows import build_trading_decision_graph
except ImportError:
    pass

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("backtest_service")

app = FastAPI(title="Quantioa Backtest Service", version="0.1.0")


def format_sse(event_type: str, data: dict) -> str:
    """Format data as Server-Sent Event."""
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n"


@app.get("/stream")
async def stream_backtest():
    """
    Server-Sent Events endpoint that runs the actual TradingLoop (including the OpenRouter LLM AI)
    and streams every candle, trade, and AI thought process to the React frontend.
    """
    # 1. Look for downloaded 1-week data file
    upstox_dir = Path("data/upstox")
    data_files = list(upstox_dir.glob("*_3m_*.csv")) if upstox_dir.exists() else []
    
    if not data_files:
        raise HTTPException(
            status_code=400,
            detail="No 3-minute historical data found. Please run fetch_upstox_history.py for 7 days first."
        )

    data_path = str(data_files[-1])
    logger.info("Initializing Live Streaming Backtest with %s...", data_path)

    async def event_generator():
        # Yield connection success
        yield format_sse("status", {"message": "Streaming connected. Initializing LangGraph Engine..."})
        
        # Build components
        source = HistoricalDataSource(file_path=data_path, symbol="NIFTY50")
        broker = PaperTradingAdapter(initial_capital=10_000_000.0)
        
        # Load the real AI multi-agent workflow
        try:
            ai_graph = build_trading_decision_graph()
            yield format_sse("log", {"level": "info", "message": "🧠 Multi-Agent LangGraph Workflow mounted dynamically."})
        except Exception as e:
            yield format_sse("log", {"level": "warn", "message": f"Could not load LangGraph: {e}. Falling back to standard filters."})
            ai_graph = None

        # Build Loop
        loop = TradingLoop(
            broker=broker,
            capital=10_000_000.0,
            symbol="NIFTY50",
            trade_quantity=1
        )
        
        # Send initial config to frontend
        yield format_sse("config", {"capital": 10000000.0, "symbol": "NIFTY50", "file": data_path})
        
        # 3-minute fallback counters
        minutes_since_last_ai = 0
        
        # Start processing
        async for event in source.get_events():
            # Process tick via non-AI filters first (Phase 1-4 increments)
            result = await loop.process_tick(event)
            
            # Prepare candle update for React Chart
            candle_data = {
                "timestamp": datetime.fromtimestamp(event.timestamp).isoformat(),
                "price": event.close,
                "equity": loop.risk.current_equity
            }
            
            # Evaluate 3-Minute hard fallback or Non-AI trigger
            should_invoke_ai = False
            trigger_reason = ""
            
            if "signal" in result and getattr(result["signal"].signal, "value", result["signal"].signal) != "HOLD":
                should_invoke_ai = True
                trigger_reason = f"Non-AI Momentum Indicator Triggered ({result['signal'].confidence:.2f})"
            else:
                minutes_since_last_ai += 1
                if minutes_since_last_ai >= 3:
                    should_invoke_ai = True
                    trigger_reason = "3-Minute Portfolio Sync Fallback"
                    
            if should_invoke_ai:
                yield format_sse("log", {"level": "ai_trigger", "message": f"🧠 Triggering LLM: {trigger_reason}"})
                
                if ai_graph:
                    try:
                        # Feed the genuine state of the backtest loop into the LangChain AI 
                        initial_state = {
                            "symbol": "NIFTY50",
                            "indicators": {
                                "rsi": result.get("indicators", {}).get("rsi", 50.0),
                                "atr": result.get("indicators", {}).get("atr", 0.0),
                                "macd_hist": result.get("indicators", {}).get("macd_hist", 0.0)
                            },
                            "current_params": {},
                            "recent_performance": {
                                "total_trades": len(loop.kelly._trades),
                                "win_rate": loop.summary().get("win_rate", 0.0),
                                "max_drawdown": loop.summary().get("max_drawdown", 0.0),
                            }
                        }
                        
                        yield format_sse("log", {"level": "ai_thought", "message": f"[Risk Node] Passing live {event.close} OHLC state into AI Agents."})
                        
                        # EXECUTE GENUINE AI WORKFLOW
                        graph_result = await ai_graph.ainvoke(initial_state)
                        
                        decision = graph_result.get("final_signal", "HOLD")
                        ai_reasoning = graph_result.get("reasoning", "No explanation.")
                        
                        yield format_sse("log", {"level": "ai_thought", "message": f"[Sentiment Analysis] Final Reason: {ai_reasoning}"})
                        yield format_sse("log", {"level": "ai_decision", "message": f"LangGraph Output: {decision}"})
                        
                        # Force loop to overwrite the non-ai execution decision with the AI's final say
                        result["action"] = decision
                        
                    except Exception as e:
                        logger.error(f"LangGraph execution failed: {e}")
                        yield format_sse("log", {"level": "warn", "message": f"LangGraph error: {e}. Defaulting to HOLD."})
                        decision = "HOLD"
                else:
                    decision = "HOLD" if minutes_since_last_ai >= 3 and not "signal" in result else "ENTRY"
                    yield format_sse("log", {"level": "ai_decision", "message": "Using fallback technicals..."})
                
                minutes_since_last_ai = 0

            # If trade happened, notify frontend
            if result.get("action") in ("ENTRY", "EXIT", "STOPPED"):
                side = loop._position_side if loop._position_side else "FLAT"
                pnl = result.get("pnl", 0.0)
                trade_msg = f"Trade Executed: {result['action']} {side} @ {event.close} | P&L: ₹{pnl:.2f}"
                yield format_sse("trade", {"message": trade_msg, "action": result["action"], "price": event.close})

            # Send candle to frontend tick-by-tick
            yield format_sse("tick", candle_data)
            
            # Artificial throttle so the chart draws smoothly and doesn't instantly finish in 1 second
            await asyncio.sleep(0.05)
            
        # Simulation Finished
        final_stats = loop.summary()
        yield format_sse("status", {"message": "Backtest Complete", "stats": final_stats})

    return StreamingResponse(event_generator(), media_type="text/event-stream")
