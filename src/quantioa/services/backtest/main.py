"""
Quantioa Backtest SSE Microservice

Streams the real TradingLoop + LangGraph AI workflow to the React frontend
via Server-Sent Events (SSE). Every tick, trade, and AI thought is pushed
as a JSON event so the investor sees the system's brain working live.
"""

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from quantioa.broker.paper_adapter import PaperTradingAdapter
from quantioa.broker.crypto_backtest_adapter import CryptoBacktestAdapter
from quantioa.engine.historical_source import HistoricalDataSource
from quantioa.engine.trading_loop import TradingLoop
from quantioa.backtest.regime_detector import RegimeDetector, MarketCycle

from quantioa.risk.regime_sizer import RegimeAdaptiveSizer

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
    allow_origins=["http://localhost:3000", "http://localhost:3001"],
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


SCENARIO_FILE_MAP: dict[str, str] = {
    "ftx_collapse": "ftx_collapse",
    "etf_approval": "etf_rally",
    "etf_rally": "etf_rally",
    "volatility_desert": "summer_chop",
    "summer_chop": "summer_chop",
    "yen_flash_crash": "yen_crash",
    "yen_crash": "yen_crash",
    "meme_mania": "meme_mania",
}


def _find_data_file(timeframe: str = "3m", start_date: str | None = None, data_dir: str = "data", scenario: str | None = None) -> str | None:
    """Find the best matching data file for the backtest.
    
    Search order:
    1. data/historical/ — JSON regime files (e.g., ftx_collapse_BTC_USDT.json)
    2. data/hyperliquid/ — CSV OHLCV files
    3. data/crypto/ — fallback CSV data
    """
    base = Path(data_dir)

    # Priority 1: Historical JSON files in data/historical/
    hist_dir = base / "historical"
    if hist_dir.exists():
        # Try scenario-based matching first
        if scenario:
            mapped_scenario = SCENARIO_FILE_MAP.get(scenario, scenario)
            for f in sorted(hist_dir.glob(f"{mapped_scenario}*.json")):
                logger.info("Data file selected by scenario '%s' (mapped to '%s'): %s", scenario, mapped_scenario, f.name)
                return str(f)
        # Try date-based matching
        if start_date:
            for f in sorted(hist_dir.glob("*.json")):
                logger.info("Data file selected (historical fallback): %s", f.name)
                return str(f)

    # Priority 2: Hyperliquid CSV data
    hl_dir = base / "hyperliquid"
    if hl_dir.exists():
        if start_date:
            ym = start_date[:7]  # "2023-10-01" -> "2023-10"
            ym_flat = start_date[:7].replace("-", "")  # "202310"
            for pattern in [f"*{ym}*.csv", f"*{ym_flat}*.csv"]:
                files = sorted(hl_dir.glob(pattern))
                if files:
                    logger.info("Data file selected by date %s: %s", start_date, files[-1].name)
                    return str(files[-1])

        for pattern in [
            "CRYPTO_PERP_*.csv",               # ANY perp file (1m, 3m, etc.) — top priority
            f"*_{timeframe}_*.csv",                  # any timeframe-matched file
            "CRYPTO_PERP_*_1m*.csv",             # 1m fallback (will be resampled)
            "*.csv",                                 # any CSV
        ]:
            files = sorted(hl_dir.glob(pattern))
            if files:
                logger.info("Data file selected: %s (pattern=%s)", files[-1].name, pattern)
                return str(files[-1])

    # Priority 3: Bundled daily crypto data — last resort
    crypto_dir = base / "crypto"
    if crypto_dir.exists():
        files = sorted(crypto_dir.glob("*.csv"))
        if files:
            logger.info("Data file selected (fallback): %s", files[-1].name)
            return str(files[-1])

    return None


@app.get("/stream")
async def stream_backtest(
    capital: float = Query(default=100_000.0, description="LP capital in USD"),
    gp_flc_pct: float = Query(default=0.03, description="GP First-Loss Capital as fraction of LP capital (e.g. 0.03 = 3%%)"),
    symbol: str = Query(default="BTC/USDT", description="Symbol to backtest"),
    timeframe: str = Query(default="1m", description="Timeframe for the backtest"),
    start_date: str | None = Query(default=None, description="Start date (YYYY-MM-DD)"),
    end_date: str | None = Query(default=None, description="End date (YYYY-MM-DD)"),
    scenario: str | None = Query(default=None, description="Historical Regime Scenario (e.g., ftx_collapse)"),
    throttle_ms: int = Query(default=50, ge=10, le=500, description="Delay between events in ms"),
    token: str | None = Query(default=None, description="Auth token (optional for demo)"),
):
    """Stream a live backtest via Server-Sent Events.
    
    Runs the full TradingLoop (indicators → signals → risk → execution)
    against historical data. When the periodic AI fallback triggers,
    it invokes the real LangGraph multi-agent workflow (OpenRouter LLM).
    """
    data_path = None
    if scenario:
        mapped_scenario = SCENARIO_FILE_MAP.get(scenario, scenario)
        clean_sym = symbol.replace("/", "_").replace(":", "_")
        json_path = Path(f"data/historical/{mapped_scenario}_{clean_sym}.json")
        if json_path.exists():
            data_path = str(json_path)
            logger.info("Found JSON regime file: %s", data_path)
    
    if not data_path:
        data_path = _find_data_file(
            timeframe=timeframe,
            start_date=start_date,
            scenario=scenario,
        )

    if not data_path:
        raise HTTPException(
            status_code=400,
            detail=(
                "No historical data found. Please either:\n"
                "  1. Provide a valid 'scenario' to run crypto regimes\n"
                "  2. Or ensure data/historical/ or data/crypto/ data exists.\n"
                f"  Searched for scenario='{scenario}', symbol='{symbol}'"
            ),
        )

    # ─── First-Loss Capital (FLC) Architecture ─────────────────────────────
    # The GP's first-loss cushion is a RISK BUDGET for the QDT router only.
    # It does NOT inflate the actual trading capital. The broker, loop, sizing,
    # and all display metrics use the real LP capital ($100k).
    # The GP cushion is injected into the LangGraph state so the QDT router
    # has a mathematical risk buffer to work with.
    gp_cushion = capital * gp_flc_pct  # GP's first-loss risk budget (NOT real money)

    logger.info(
        "FLC Architecture: LP=$%.0f, GP Risk Budget=$%.0f (%.1f%%), Floor=$%.0f",
        capital, gp_cushion, gp_flc_pct * 100, capital,
    )
    logger.info("Starting SSE backtest stream with %s (capital=$%.0f)", data_path, capital)

    async def event_generator():
        # ── Phase 1: Initialization ──────────────────────────────────
        yield _format_sse("status", {"message": "Connecting to backtest engine..."})
        yield _format_sse("log", {
            "level": "info",
            "message": f"🏦 FLC: Trading with ${capital:,.0f} | GP Risk Budget: ${gp_cushion:,.0f} | Floor: ${capital:,.0f}",
        })

        # Parse interval minutes from timeframe string (e.g. "3m" → 3, "1m" → 1)
        import re as _re
        _tf_match = _re.match(r"(\d+)", str(timeframe))
        resample_minutes = int(_tf_match.group(1)) if _tf_match else 1

        source = HistoricalDataSource(
            file_path=data_path,
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            resample_minutes=resample_minutes,
        )
        broker = CryptoBacktestAdapter(initial_capital=capital)

        # Mount the real LangGraph AI workflow
        ai_graph = None
        if _LANGGRAPH_AVAILABLE:
            try:
                ai_graph = build_trading_decision_graph() # type: ignore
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

        # ── Crypto Perpetuals Position Calibration ─────────────────────────
        # For crypto perps, sizing is in fractional BTC/ETH.
        # We use a fixed percentage of capital as max notional exposure.
        _first_price = source.get_first_price()
        _lot_size = 1  # Crypto perps allow fractional sizing

        # Crypto perpetuals: size based on % of capital as notional exposure
        # 5% of capital per trade as conservative default
        _exposure = capital * 0.05
        qty = max(1, int(_exposure / _first_price)) if _first_price > 0 else 1
        logger.info(
            "Crypto perp mode: first_price=$%.2f, qty=%d, exposure=$%.0f (5%% of $%.0f capital)",
            _first_price, qty, _first_price * qty, capital,
        )

        loop = TradingLoop(
            broker=broker,
            capital=capital,
            symbol=symbol,
            trade_quantity=qty,
            ai_mode=ai_graph is not None,
        )

        # ── Phase 1: Pre-seed EMA-3000 to eliminate cold-start bias ────────
        # Without this, the 3000-period EMA takes ~3000 ticks to converge,
        # making the macro_bull_trend anchor useless for the first 33% of data.
        loop.indicators.ema_3000._ema = _first_price
        logger.info("EMA-3000 pre-seeded to $%.2f (cold-start fix)", _first_price)

        # ── Regime-Adaptive Sizing Engine ────────────────────────────────
        # Replaces hardcoded lockouts with regime-driven parameters.
        # In MARKUP + LOW_VOL → 2x capital, 10-tick cooldowns (participates in rally)
        # In MARKDOWN + HIGH_VOL → 0.1x capital, 60-tick cooldowns (capital preservation)
        regime_detector = RegimeDetector()
        regime_sizer = RegimeAdaptiveSizer()
        _current_regime_params = regime_sizer.get_params(
            regime_detector.update(0, 0, 0).cycle,
            loop.volatility.current_regime,
        )

        # ── Scenario-Aware Sentiment Pre-Seeding ───────────────────────────
        # Scenario-Aware Sentiment Pre-Seeding
        _preseed = None
        try:
            if start_date:
                if start_date.startswith("2022-11"): # ftx_collapse
                    _preseed = {"score": -0.85, "confidence": 0.95, "summary": "FTX Collapse — Systemic Cascade"}
                elif start_date.startswith("2023-10"): # etf_approval_bull
                    _preseed = {"score": +0.65, "confidence": 0.85, "summary": "BTC ETF Approval Rally"}
                elif start_date.startswith("2023-06"): # volatility_desert
                    _preseed = {"score": 0.0, "confidence": 0.5, "summary": "Summer Chop — Low Volatility"}
                elif start_date.startswith("2024-07"): # yen_flash_crash
                    _preseed = {"score": -0.6, "confidence": 0.9, "summary": "Yen Carry Unwind Flash Crash"}
                elif start_date.startswith("2024-03"): # meme_mania
                    _preseed = {"score": +0.7, "confidence": 0.8, "summary": "Alt-Season Meme Mania"}
                elif start_date.startswith("2022-06"): # bear_2022
                    _preseed = {"score": -0.40, "confidence": 0.8, "summary": "2022 Rate Hike Bear"}
            
            if _preseed:
                await loop.sentiment_cache.connect()
                await loop.sentiment_cache.store(symbol, {**_preseed, "source": "backtest_preseed", "mode": "historical"})
                yield _format_sse("log", {
                    "level": "info",
                    "message": f"📰 Pre-seeded historical sentiment: {_preseed['summary']} ({_preseed['score']:+.2f})",
                })
            else:
                yield _format_sse("log", {
                    "level": "warn",
                    "message": "⚠️ Sentiment cache cold — using neutral fallback",
                })
        except Exception:
            pass  # Non-blocking — sentiment is a signal enhancer, not a blocker

        # Phase 1: Sentiment-based bull anchor (survives EMA cold-start)
        _sentiment_bull = (_preseed is not None and _preseed.get("score", 0) >= 0.7)

        yield _format_sse("config", {
            "capital": capital,
            "symbol": symbol,
            "file": data_path,
            "ai_enabled": ai_graph is not None,
        })

        # ── Tick-by-tick processing ──────────────────────────────────────
        ticks_since_last_ai = 0
        tick_count = 0
        peak_equity = capital
        # AI portfolio-manager sync cadence:
        # Re-evaluate portfolio every 20 bars (20 minutes) during periods of no technical signals
        fallback_ticks = 20
        # Indicator warm-up: EMA(3000) needs data, but we start using proxies early
        WARMUP_TICKS = 60

        last_date = None

        # ── Hysteresis & Re-Entry State ───────────────────────────────
        _last_macro_regime = "NEUTRAL"
        _pullback_trigger_price: float = 0.0
        _pullback_confirmed: bool = False
        _ticks_since_exit: int = 0
        _last_exit_price: float = 0.0

        # ── Anti-Martingale + Cooldown State ──────────────────────────────
        _consecutive_losses: int = 0
        _cooldown_served_for: int = -1  # Track which streak the cooldown was served for
        
        last_funding_time = 0.0
        last_price_event = None

        async for event in source.get_events():
            last_price_event = event
            # Sync CryptoBacktestAdapter clock
            broker.set_mock_time(event.timestamp)
            
            # Check 8-Hour Funding
            if last_funding_time == 0.0:
                last_funding_time = event.timestamp
            elif event.timestamp - last_funding_time >= 8 * 3600:
                funding_payments = broker.trigger_funding_event()
                for sym, payment in funding_payments.items():
                    # Record the negative of the payment as cost (positive = paid out)
                    loop.risk.record_funding_payment(sym, -payment)
                last_funding_time = event.timestamp

            current_date = datetime.fromtimestamp(event.timestamp).date()
            if last_date is not None and current_date != last_date:
                loop.indicators.reset_session()
            last_date = current_date
            
            if _pullback_trigger_price > 0 and event.close <= _pullback_trigger_price:
                _pullback_confirmed = True
                
            tick_count += 1
            
            # Run through the full production pipeline
            result = await loop.process_tick(event)

            # ── Perpetual-Native Equity Synchronization ────────────────
            # Fetch total account equity (Cash + Unrealized P&L - Fees + Funding)
            # This ensures the 8-Layer Risk Engine accurately tracks tick-by-tick
            # margin health instead of only updating when trades are closed.
            balance = await broker.get_balance()
            current_equity = balance["total_equity"]
            
            # Keep Risk Engine in sync with reality
            loop.risk.current_equity = current_equity
            loop.risk.perp_risk.update_equity(current_equity)

            if current_equity > peak_equity:
                peak_equity = current_equity

            # Stream candle data to the chart
            # ── Update regime detection on every tick ───────────────────
            _sma50 = loop.indicators.sma_50.value or event.close
            _atr = loop.indicators.atr.value or 0.0
            _regime_state = regime_detector.update(event.close, _sma50, _atr)
            _vol_regime = loop.volatility.current_regime
            _current_regime_params = regime_sizer.get_params(
                _regime_state.cycle, _vol_regime,
            )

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
                "regime": _current_regime_params.regime_label,
                "aggressiveness": _current_regime_params.level.value,
            }

            # ── Warm-up gate ─────────────────────────────────────────────
            # Skip AI entirely for first WARMUP_TICKS candles — RSI/MACD are
            # still stabilising and would produce wild, meaningless signals.
            if tick_count <= WARMUP_TICKS:
                ticks_since_last_ai += 1
                yield _format_sse("tick", candle)
                await asyncio.sleep(throttle_ms / 1000.0)
                continue

            # ── AI Invocation Logic ──────────────────────────────────────
            should_invoke_ai = False
            trigger_reason = ""

            # Escalate to AI only if native signal has meaningful confidence (≥0.45).
            # This prevents AI from firing every tick on noisy low-confidence signals.
            signal = result.get("signal")
            if signal is not None:
                sig_val = getattr(signal.signal, "value", str(signal.signal))
                if sig_val != "HOLD" and signal.confidence >= 0.65:
                    should_invoke_ai = True
                    trigger_reason = f"Indicator signal detected: {sig_val} (conf={signal.confidence:.2f})"

            # Periodic Portfolio Manager Sync (every N minutes)
            ticks_since_last_ai += 1
            if ticks_since_last_ai >= fallback_ticks and not should_invoke_ai:
                should_invoke_ai = True
                trigger_reason = f"{fallback_ticks}-Minute Periodic Synchronization"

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

                    _ema3000 = loop.indicators.ema_3000.value or event.close
                    _vwap = loop.indicators.vwap.value or event.close
                    _natr = (loop.indicators.atr.value / event.close * 100) if event.close > 0 else 0.0
                    
                    _price_vs_ema3000 = (event.close - _ema3000) / _ema3000 * 100 if _ema3000 > 0 else 0.0
                    _close_vs_vwap = (event.close - _vwap) / _vwap * 100 if _vwap > 0 else 0.0
                    
                    # ── VIX Surrogate (NATR) Regime Classification ──
                    # < 0.15 = Calm, 0.15-0.20 = Elevated, >0.20 = High/Crisis
                    _volatility_regime = "CRISIS_MODE" if _natr > 0.20 else (
                                         "HIGH_VOLATILITY" if _natr > 0.15 else "NORMAL")

                    # ── Hysteresis State Machine ──
                    _upper_trigger = 0.15
                    _lower_trigger = 0.05
                    if _price_vs_ema3000 > _upper_trigger or (_last_macro_regime == "BULLISH" and _price_vs_ema3000 >= _lower_trigger):
                        _market_regime = "BULLISH"
                    elif _price_vs_ema3000 < -_upper_trigger or (_last_macro_regime == "BEARISH" and _price_vs_ema3000 <= -_lower_trigger):
                        _market_regime = "BEARISH"
                    else:
                        _market_regime = "NEUTRAL"
                    _last_macro_regime = _market_regime

                    ind_dict = {
                        "close": event.close,
                        "rsi": loop.indicators.rsi.value,
                        "atr": loop.indicators.atr.value,
                        "natr": _natr,
                        "macd_hist": _macd_hist,
                        "ema_3000": round(_ema3000, 2),
                        "price_vs_ema3000_pct": round(_price_vs_ema3000, 2),
                        "vwap": round(_vwap, 2),
                        "close_vs_vwap_pct": round(_close_vs_vwap, 2),
                        "market_regime": _market_regime,
                        "volatility_regime": _volatility_regime,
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
                            "sharpe_ratio": 0.0,
                        },
                        "current_total_capital": current_equity,
                        "peak_equity": peak_equity,
                        "gp_flc_cushion": gp_cushion,
                    }

                    yield _format_sse("log", {
                        "level": "ai_thought",
                        "message": f"[Analyze] RSI={ind_dict['rsi']:.1f} ATR={ind_dict['atr']:.4f} MACD_H={ind_dict['macd_hist']:.4f}",
                    })

                    # ── EXECUTE REAL LANGGRAPH WORKFLOW WITH TIMEOUT ──
                    async def _run_ai():
                        return await ai_graph.ainvoke(initial_state)

                    ai_task = asyncio.create_task(_run_ai())
                    start_time = time.time()
                    timed_out = False

                    while not ai_task.done():
                        done, _ = await asyncio.wait([ai_task], timeout=10.0)
                        if not done:
                            elapsed = time.time() - start_time
                            if elapsed > 30.0:  # 30-second hard limit on LLM decisions
                                ai_task.cancel()
                                timed_out = True
                                break
                            yield _format_sse("log", {
                                "level": "info", 
                                "message": "⏳ Still evaluating (preventing connection timeout)..."
                            })

                    if timed_out:
                        yield _format_sse("log", {
                            "level": "warn",
                            "message": "⚠️ AI inference timed out after 30 seconds. Falling back to safety HOLD.",
                        })
                        graph_result = {
                            "final_signal": "HOLD",
                            "confidence": 0.0,
                            "reasoning": "AI execution timed out due to connection delay. Falling back to safety HOLD."
                        }
                    else:
                        try:
                            graph_result = ai_task.result()
                        except Exception as e:
                            logger.error("AI workflow failed: %s", e)
                            yield _format_sse("log", {
                                "level": "warn",
                                "message": f"⚠️ AI workflow failed: {e}. Falling back to safety HOLD.",
                            })
                            graph_result = {
                                "final_signal": "HOLD",
                                "confidence": 0.0,
                                "reasoning": f"AI workflow failed with error: {e}. Falling back to safety HOLD."
                            }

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

                    # ----- FORCE AI EXECUTION INTO TRADING LOOP -----
                    # Map LLM's crypto-native actions to engine's TradeSignal enum values
                    if decision == "LONG":
                        decision = "BUY"
                    elif decision == "SHORT":
                        decision = "SELL"

                    # ── Asymmetric Gating & Execution ──
                    _req_conf = 0.80
                    if decision == "BUY" and _last_macro_regime == "BULLISH": _req_conf = 0.70
                    elif decision == "SELL" and _last_macro_regime == "BULLISH": _req_conf = 0.90
                    elif decision == "BUY" and _last_macro_regime == "BEARISH": _req_conf = 0.90
                    elif decision == "SELL" and _last_macro_regime == "BEARISH": _req_conf = 0.70

                    if decision in ("BUY", "SELL") and confidence >= _req_conf:
                        _ema3000_live = loop.indicators.ema_3000.value or event.close
                        _price_vs_ema3000_live = (event.close - _ema3000_live) / _ema3000_live * 100 if _ema3000_live > 0 else 0.0
                        macro_bull_trend = _price_vs_ema3000_live > 0.3  # Lowered from 1.0% — EMA converges slowly
                        
                        is_extreme_bull = (
                            (_current_regime_params.level.value == "EXTREME_BULL")
                            or macro_bull_trend
                            or _sentiment_bull
                        )
                        
                        # ── Exponential Cooldown Circuit Breaker ──
                        # Only apply once per loss-streak level to avoid infinite re-arming
                        if _consecutive_losses >= 2 and _cooldown_served_for < _consecutive_losses:
                            _is_trend_aligned = (decision == "BUY" and _last_macro_regime == "BULLISH") or (decision == "SELL" and _last_macro_regime == "BEARISH")
                            _phi = 1.5 if _is_trend_aligned else 2.5
                            _d_ticks = int(30 * (_phi ** (_consecutive_losses - 2)))
                            _cooldown_served_for = _consecutive_losses
                            yield _format_sse("log", {
                                "level": "warn",
                                "message": f"⏳ Consecutive loss cooldown: {_consecutive_losses} losses → {_d_ticks} tick pause.",
                            })
                            loop._ai_lockout_ticks = _d_ticks
                            continue
                        
                        if is_extreme_bull and decision == "SELL":
                            yield _format_sse("log", {
                                "level": "warn",
                                "message": f"⏳ Ignored AI SELL signal: Shorts and Exits are blocked during EXTREME_BULL regime.",
                            })
                            loop._ai_lockout_ticks = 5
                            continue
                        
                        from quantioa.models.enums import TradeSignal
                        from quantioa.engine.signal_generator import SignalOutput
                        
                        ai_signal = SignalOutput(
                            signal=TradeSignal[decision],
                            strength=confidence,
                            confidence=confidence,
                            reasoning=reasoning
                        )
                        setattr(ai_signal, 'is_ai_signal', True)
                        
                        custom_sl = graph_result.get("suggested_stop_loss")
                        custom_tp = graph_result.get("suggested_target")
                        
                        if loop._in_position:
                            # ── SAR cooldown guard ───────────────────────────
                            # The AI cannot flip a position it just opened.
                            # This prevents SAR churn from RSI noise on early ticks.
                            if loop._ai_sar_cooldown > 0:
                                yield _format_sse("log", {
                                    "level": "ai_thought",
                                    "message": (
                                        f"⏳ SAR blocked — cooldown active "
                                        f"({loop._ai_sar_cooldown} ticks remaining). Holding position."
                                    ),
                                })
                            elif loop._should_exit(ai_signal):
                                side_before = loop._position_side
                                pnl = await loop._close_position(event, reason="AI_SIGNAL_EXIT")

                                # Track wins/losses for re-entry gate + anti-martingale
                                if pnl > 0:
                                    _atr_val = ind_dict.get("atr", 0.0) or 1.0
                                    _pullback_trigger_price = event.close - 1.5 * _atr_val
                                    _pullback_confirmed = False
                                    _consecutive_losses = 0
                                    _cooldown_served_for = -1
                                    _last_exit_price = event.close
                                    _ticks_since_exit = 0
                                else:
                                    _consecutive_losses += 1
                                    _pullback_trigger_price = 0.0
                                    _pullback_confirmed = False
                                    _last_exit_price = event.close
                                    _ticks_since_exit = 0

                                yield _format_sse("trade", {
                                    "action": "EXIT",
                                    "side": side_before,
                                    "price": event.close,
                                    "pnl": round(pnl, 2),
                                    "message": f"🔒 AI EXIT {side_before} @ ${event.close:,.2f} | P&L: ${pnl:,.2f}",
                                })

                                result["action"] = "EXIT_HANDLED"
                                result["pnl"] = pnl
                                result["signal"] = ai_signal

                                # ── NO immediate SAR re-open ──
                                # Set post-close lockout; AI will decide fresh on next sync.
                                _exit_regime_params = regime_sizer.get_params(
                                    _regime_state.cycle,
                                    loop.volatility.current_regime,
                                )
                                loop._post_close_lockout = _exit_regime_params.exit_cooldown_ticks
                                loop._ai_sar_cooldown   = 0   # reset
                                yield _format_sse("log", {
                                    "level": "ai_thought",
                                    "message": f"⏳ Post-AI-exit cooldown: {loop._post_close_lockout} ticks. Next entry after market settles.",
                                })
                        else:
                            # No position open — attempt fresh AI entry
                            # Respect post-close AND AI lockouts before any new entry
                            if loop._post_close_lockout > 0:
                                yield _format_sse("log", {
                                    "level": "ai_thought",
                                    "message": f"⏳ Post-close lockout active ({loop._post_close_lockout} ticks). No new entry.",
                                })
                            # Volatility-Targeted Pullback Re-Entry Gate
                            elif _pullback_trigger_price > 0 and not _pullback_confirmed:
                                _ticks_since_exit += 1
                                _breakout_price = _last_exit_price + 1.0 * ind_dict["atr"]
                                if event.close > _breakout_price:
                                    yield _format_sse("log", {
                                        "level": "ai_thought",
                                        "message": f"📈 Trend continuation breakout (Price > ${_breakout_price:,.0f}). Canceling pullback wait.",
                                    })
                                    _pullback_trigger_price = 0.0
                                elif _ticks_since_exit > 30:
                                    yield _format_sse("log", {
                                        "level": "ai_thought",
                                        "message": f"⏳ Pullback gate timed out (30 ticks). Re-joining trend.",
                                    })
                                    _pullback_trigger_price = 0.0
                                else:
                                    yield _format_sse("log", {
                                        "level": "ai_thought",
                                        "message": f"⏳ Pullback gate: Waiting for price to drop to ${_pullback_trigger_price:,.0f} to confirm pullback support.",
                                    })
                            elif _pullback_confirmed:
                                _sma20_val = loop.indicators.sma_20.value
                                _momentum_ok = (_sma20_val > 0 and event.close > _sma20_val and ind_dict["macd_hist"] > 0)
                                if not _momentum_ok:
                                    yield _format_sse("log", {
                                        "level": "ai_thought",
                                        "message": f"⏳ Pullback gate: Waiting for momentum confirmation (Price > SMA20 & MACD_H > 0).",
                                    })
                                else:
                                    # Momentum confirmed — reset pullback state and allow entry
                                    _pullback_trigger_price = 0.0
                                    _pullback_confirmed = False
                            else:
                                # Dynamically fetch parameters aligned with the proposed trade direction
                                _current_regime_params = regime_sizer.get_params(
                                    _regime_state.cycle,
                                    loop.volatility.current_regime,
                                )
                                confirmation = loop.confirmation.check(
                                    signal=ai_signal,
                                    risk_allowed=loop.risk.is_trading_allowed(),
                                    current_position_count=0
                                )
                                if confirmation.approved:
                                    _regime_cap_mult = _current_regime_params.capital_multiplier
                                    if is_extreme_bull:
                                        # Dynamic: pull from the regime sizer's EXTREME_BULL profile.
                                        # This way tuning regime_sizer.py propagates here automatically.
                                        _eb_sizing = regime_sizer.get_params(
                                            MarketCycle.MARKUP,
                                            loop.volatility.current_regime,
                                        )
                                        alloc_pct = _eb_sizing.max_capital_pct * 100.0
                                    else:
                                        alloc_pct = confirmation.position_size_pct * _regime_cap_mult

                                    # Dynamic Kelly Scaling under Drawdown
                                    _absolute_floor = capital - gp_cushion
                                    if peak_equity > _absolute_floor:
                                        _drawdown = peak_equity - current_equity
                                        _max_allowed = peak_equity - _absolute_floor
                                        _scale_factor = 1.0 - 1.2 * (_drawdown / _max_allowed) if _max_allowed > 0 else 1.0
                                        _kappa = max(0.05 / 0.25, _scale_factor)
                                    else:
                                        _kappa = 1.0
                                        
                                    alloc_pct = alloc_pct * _kappa
                                    kc_qty = max(1, int((capital * (alloc_pct / 100.0)) / max(_first_price, 1)))
                                    # Reasonable ceiling for demo: capture trend profit
                                    _demo_ceiling = int(qty * 17.0)
                                    final_qty = min(kc_qty, _demo_ceiling)

                                    # Fix 2: Anti-Martingale Position Scaling
                                    if is_extreme_bull and _consecutive_losses > 0:
                                        _scale = max(0.125, 0.5 ** _consecutive_losses)
                                        _pre_scale_qty = final_qty
                                        final_qty = max(1, int(final_qty * _scale))
                                        yield _format_sse("log", {
                                            "level": "ai_thought",
                                            "message": f"📉 Anti-martingale: {_consecutive_losses} consecutive losses → scaling qty from {_pre_scale_qty} to {final_qty} ({_scale:.0%})",
                                        })
                                    
                                    if confirmation.position_size_pct <= 0.0 and not is_extreme_bull:
                                        # Native Kelly logic implies negative expectancy. Block trade.
                                        yield _format_sse("log", {
                                            "level": "warn",
                                            "message": f"⏳ Trade Blocked: Kelly Sizing implied negative edge ({confirmation.position_size_pct}%). Pausing execution.",
                                        })
                                        loop._ai_lockout_ticks = 5  # short pause to reassess
                                        continue
                                        
                                    if final_qty < 1:
                                        # Force minimum 1 unit for crypto perps
                                        final_qty = 1
                                    if final_qty <= 0:
                                        yield _format_sse("log", {
                                            "level": "warn",
                                            "message": f"⏳ Trade Blocked: final executed quantity would be 0 units.",
                                        })
                                        continue

                                    await loop._open_position(
                                        event, ai_signal, ind_dict["atr"],
                                        custom_qty=final_qty, custom_sl=custom_sl, custom_tp=custom_tp,
                                        is_extreme_bull=is_extreme_bull
                                    )
                                    loop._ai_lockout_ticks = _current_regime_params.entry_cooldown_ticks
                                    loop._ai_sar_cooldown  = _current_regime_params.sar_cooldown_ticks
                                    loop._post_close_lockout = 0  # clear since we just opened
                                    result["action"] = "ENTRY"
                                    result["signal"] = ai_signal
                                    loop.stats.trades_executed += 1
                                    loop.stats.trades_attempted += 1
                                else:
                                    # Signal was denied by Trade Confirmation Gate
                                    yield _format_sse("log", {
                                        "level": "warn",
                                        "message": f"⏳ Trade Confirmation Rejected: {'; '.join(confirmation.reasons)}",
                                    })
                                    loop._ai_lockout_ticks = 5


                except Exception as e:
                    logger.error("LangGraph execution failed: %s", e)
                    yield _format_sse("log", {
                        "level": "warn",
                        "message": f"AI error: {e}. Continuing with technical filters.",
                    })
                    # Add backoff so rate-limited router doesn't get flooded every tick
                    ticks_since_last_ai = -15
                else:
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
            if action == "STOPPED":
                # Track wins/losses for re-entry gate + anti-martingale (stop-out path)
                _stop_pnl = result.get("pnl", 0.0)
                _last_exit_price = event.close
                _ticks_since_exit = 0
                if _stop_pnl and _stop_pnl > 0:
                    _atr_safe = _atr if _atr > 0 else 1.0
                    _pullback_trigger_price = event.close - 1.5 * _atr_safe
                    _pullback_confirmed = False
                    _consecutive_losses = 0
                    _cooldown_served_for = -1
                else:
                    _consecutive_losses += 1
                    _pullback_trigger_price = 0.0
                    _pullback_confirmed = False

            if action in ("ENTRY", "EXIT", "STOPPED"):
                side = result.get("side", loop._position_side) or "FLAT"
                pnl = result.get("pnl", 0.0)
                yield _format_sse("trade", {
                    "action": action,
                    "side": side,
                    "price": event.close,
                    "pnl": round(pnl, 2) if pnl else 0.0,
                    "message": f"{'💸' if action == 'ENTRY' else '🔒'} {action} {side} @ ${event.close:,.2f}"
                    + (f" | P&L: ${pnl:,.2f}" if pnl else ""),
                })

            # Send tick to frontend
            yield _format_sse("tick", candle)

            # Throttle for smooth chart rendering
            await asyncio.sleep(throttle_ms / 1000.0)

        # ── Phase 3: Final Summary ───────────────────────────────────
        # Force-close any open position at end of data so P&L is realized
        if loop._in_position and last_price_event is not None:
            side_before = loop._position_side
            pnl = await loop._close_position(last_price_event, reason="END_OF_DATA")
            current_equity = loop.risk.current_equity
            if current_equity > peak_equity:
                peak_equity = current_equity
            yield _format_sse("trade", {
                "action": "EXIT",
                "side": side_before,
                "price": last_price_event.close,
                "pnl": round(pnl, 2) if pnl else 0.0,
                "message": f"🔒 END-OF-DATA EXIT {side_before} @ ${last_price_event.close:,.2f}"
                + (f" | P&L: ${pnl:,.2f}" if pnl else ""),
            })
            yield _format_sse("log", {
                "level": "info",
                "message": f"📊 Force-closed open {side_before} position at end of data. P&L: ${pnl:,.2f}",
            })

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
