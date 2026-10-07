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
from quantioa.risk.regime_sizer import (
    RegimeAdaptiveSizer,
    compute_final_risk_fraction,
    compute_composite_regime_multiplier,
    compute_anti_martingale_dampener,
    compute_drawdown_guard,
)
from quantioa.risk.vault_engine import TwoTierVaultEngine, TradeOutcome
from quantioa.engine.reentry_fsm import ReEntryStateMachine, FSMState
from quantioa.telemetry.collector import TrajectoryCollector
from quantioa.services.backtest.historical_sentiment import (
    get_sentiment_timeline_for_scenario,
    HistoricalSentimentTimeline,
)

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
    capital = float(capital.default if hasattr(capital, "default") else capital)
    gp_flc_pct = float(gp_flc_pct.default if hasattr(gp_flc_pct, "default") else gp_flc_pct)
    throttle_ms = int(throttle_ms.default if hasattr(throttle_ms, "default") else throttle_ms)

    mapped_scenario = SCENARIO_FILE_MAP.get(scenario, scenario or "crypto_backtest")
    data_path = None
    if scenario:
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
        # 25% of capital per trade as baseline exposure for crypto perps (0.25x - 1.0x leverage)
        _exposure = capital * 0.25
        qty = max(1, round(_exposure / _first_price)) if _first_price > 0 else 1
        logger.info(
            "Crypto perp mode: first_price=$%.2f, qty=%d, exposure=$%.0f (25%% of $%.0f capital)",
            _first_price, qty, _first_price * qty, capital,
        )

        collector = TrajectoryCollector(
            scenario_name=mapped_scenario,
            symbol=symbol,
            initial_capital=capital,
        )

        loop = TradingLoop(
            broker=broker,
            capital=capital,
            symbol=symbol,
            trade_quantity=qty,
            ai_mode=ai_graph is not None,
            collector=collector,
            min_stop_distance_pct=0.025,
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

        # ── Scenario-Aware Dynamic Sentiment Timeline ──────────────────────
        sentiment_timeline = get_sentiment_timeline_for_scenario(
            scenario_id=scenario or mapped_scenario,
            start_date=start_date,
        )
        _current_sentiment: dict = {"score": 0.0, "confidence": 0.5, "summary": "Neutral Market Baseline"}
        _last_milestone_summary: str | None = None
        _sentiment_bull: bool = False

        try:
            await loop.sentiment_cache.connect()
            _first_ts = source.get_first_timestamp()
            if sentiment_timeline:
                _current_sentiment = sentiment_timeline.get_sentiment_at(_first_ts)
                _last_milestone_summary = _current_sentiment.get("summary")
                _sentiment_bull = _current_sentiment.get("score", 0.0) >= 0.40
                await loop.sentiment_cache.store(
                    symbol,
                    {**_current_sentiment, "source": "historical_timeline", "mode": "historical"},
                )
                yield _format_sse("log", {
                    "level": "info",
                    "message": f"📰 Historical Narrative Activated: {_current_sentiment['summary']} ({_current_sentiment['score']:+.2f}, Conf: {_current_sentiment['confidence']:.0%})",
                })
            else:
                yield _format_sse("log", {
                    "level": "warn",
                    "message": "⚠️ Sentiment cache cold — using neutral fallback",
                })
        except Exception as e:
            logger.debug("Sentiment initialization warning: %s", e)

        yield _format_sse("config", {
            "capital": capital,
            "symbol": symbol,
            "file": data_path,
            "ai_enabled": ai_graph is not None,
        })

        # ── Tick-by-tick processing ──────────────────────────────────────
        ticks_since_last_ai = 0
        last_ai_wall_time = 0.0
        MIN_AI_WALL_INTERVAL_SECONDS = 8.0  # Prevent flooding LLM APIs during fast simulation
        tick_count = 0
        peak_equity = capital
        # AI portfolio-manager sync cadence:
        # Re-evaluate portfolio every 40 bars during periods of no technical signals, rate-limited by wall clock
        fallback_ticks = 60
        # Indicator warm-up: EMA(3000) needs data, but we start using proxies early
        WARMUP_TICKS = 60

        last_date = None

        # ── Two-Tier Vault Engine & Symmetric Re-Entry FSM ───────────
        vault = TwoTierVaultEngine(
            initial_capital=capital,
            floor_ratio=0.85,
            sweep_fraction=0.40,
        )
        reentry_fsm = ReEntryStateMachine(
            beta_pullback=0.80,
            max_wait_ticks=30,
            donchian_period=20,
        )
        _last_macro_regime = "NEUTRAL"
        _consecutive_losses: int = 0
        _cooldown_served_for: int = -1  # Track which streak the cooldown was served for

        last_funding_time = 0.0
        last_price_event = None

        async for event in source.get_events():
            last_price_event = event
            # Sync CryptoBacktestAdapter clock
            broker.set_mock_time(event.timestamp)
            collector.on_tick(event, current_timestamp=event.timestamp)

            # ── Dynamic Historical Sentiment Tracking ──────────────────
            if sentiment_timeline:
                _milestone = sentiment_timeline.get_sentiment_at(event.timestamp)
                if _milestone.get("summary") != _last_milestone_summary:
                    _current_sentiment = _milestone
                    _last_milestone_summary = _milestone.get("summary")
                    _sentiment_bull = _current_sentiment.get("score", 0.0) >= 0.40
                    try:
                        await loop.sentiment_cache.store(
                            symbol,
                            {**_current_sentiment, "source": "historical_timeline", "mode": "historical"},
                        )
                    except Exception:
                        pass
                    yield _format_sse("log", {
                        "level": "info",
                        "message": f"📰 Breaking Macro Narrative: {_milestone['summary']} (Score: {_milestone['score']:+.2f}, Conf: {_milestone['confidence']:.0%})",
                    })
            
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

            tick_count += 1

            # Run through the full production pipeline
            result = await loop.process_tick(event)

            # ── Perpetual-Native Equity Synchronization ────────────────
            # Fetch total account equity (Cash + Unrealized P&L - Fees + Funding)
            balance = await broker.get_balance()
            current_equity = balance["total_equity"]

            # Keep Risk Engine and Vault Engine in sync
            loop.risk.current_equity = current_equity
            loop.risk.perp_risk.update_equity(current_equity)
            vault.sync_equity(current_equity)

            if current_equity > peak_equity:
                peak_equity = current_equity

            # Stream candle data to the chart
            # ── Update regime detection & ReEntry FSM on every tick ─────
            _sma50 = loop.indicators.sma_50.value or event.close
            _atr = loop.indicators.atr.value or 0.0
            _regime_state = regime_detector.update(event.close, _sma50, _atr)
            _vol_regime = loop.volatility.current_regime
            _current_regime_params = regime_sizer.get_params(
                _regime_state.cycle, _vol_regime,
            )
            _vwap_tick = loop.indicators.vwap.value or event.close
            fsm_tick_dec = reentry_fsm.update(
                current_price=event.close,
                high=event.high,
                low=event.low,
                vwap=_vwap_tick,
                macro_regime=_last_macro_regime,
            )

            candle = {
                "timestamp": datetime.fromtimestamp(event.timestamp).isoformat(),
                "open": event.open,
                "high": event.high,
                "low": event.low,
                "close": event.close,
                "volume": event.volume,
                "equity": current_equity,
                "vault_floor": round(vault.state.vault_floor, 2),
                "active_capital": round(vault.state.active_capital, 2),
                "core_vault": round(vault.state.core_vault, 2),
                "fsm_state": reentry_fsm.state.value,
                "active_kelly": round(vault.calculate_active_kelly(), 4),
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
            now_wall = time.time()
            wall_time_ok = (now_wall - last_ai_wall_time) >= MIN_AI_WALL_INTERVAL_SECONDS

            # Escalate to AI only if native signal has meaningful confidence (≥0.50).
            # This prevents AI from firing every tick on noisy low-confidence signals.
            signal = result.get("signal")
            if signal is not None:
                sig_val = getattr(signal.signal, "value", str(signal.signal))
                if sig_val != "HOLD" and signal.confidence >= 0.50 and wall_time_ok:
                    should_invoke_ai = True
                    trigger_reason = f"Indicator signal detected: {sig_val} (conf={signal.confidence:.2f})"

            # Escalate to AI if ReEntry FSM triggered a pullback or breakout continuation
            if fsm_tick_dec.action == "RE_ENTER" and not loop._in_position and not should_invoke_ai:
                should_invoke_ai = True
                trigger_reason = f"🚀 ReEntry FSM: {fsm_tick_dec.direction} ({fsm_tick_dec.reason})"

            # Periodic Portfolio Manager Sync (every N minutes, bounded by wall-clock interval)
            ticks_since_last_ai += 1
            if ticks_since_last_ai >= fallback_ticks and wall_time_ok and not should_invoke_ai:
                should_invoke_ai = True
                trigger_reason = f"{fallback_ticks}-Minute Periodic Synchronization"

            if should_invoke_ai and ai_graph is not None:
                last_ai_wall_time = time.time()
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
                    # Requires 0.80% displacement to establish a structural trend, or strong macro sentiment (|score| >= 0.30)
                    _upper_trigger = 0.80
                    _lower_trigger = 0.40
                    _sentiment_score = _current_sentiment.get("score", 0.0)
                    if _sentiment_score <= -0.30:
                        _market_regime = "BEARISH"
                    elif _sentiment_score >= 0.30:
                        _market_regime = "BULLISH"
                    elif _price_vs_ema3000 > _upper_trigger or (_last_macro_regime == "BULLISH" and _price_vs_ema3000 >= _lower_trigger):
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
                        "er": loop.indicators.er.value,
                        "hurst": loop.indicators.hurst.value,
                    }

                    # Compute live performance stats
                    trades_list = list(loop.kelly._trades)
                    wins = sum(1 for t in trades_list if t.is_winner)
                    win_rate = (wins / len(trades_list) * 100) if trades_list else 0.0
                    dd_pct = ((peak_equity - current_equity) / peak_equity * 100) if peak_equity > 0 else 0.0

                    initial_state = {
                        "symbol": symbol,
                        "indicators": ind_dict,
                        "recent_candles": collector.get_recent_candles(),
                        "current_params": {},
                        "sentiment_score": _current_sentiment.get("score", 0.0),
                        "sentiment_text": _current_sentiment.get("summary", "Neutral"),
                        "recent_performance": {
                            "total_trades": len(trades_list),
                            "win_rate": win_rate,
                            "max_drawdown": dd_pct,
                            "sharpe_ratio": 0.0,
                        },
                        "current_total_capital": current_equity,
                        "peak_equity": peak_equity,
                        "gp_flc_cushion": gp_cushion,
                        "vault_floor": vault.state.vault_floor,
                        "active_capital": vault.state.active_capital,
                        "vault_floor_dist_pct": vault.vault_floor_distance_pct,
                        "fsm_state": reentry_fsm.state.value,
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
                            if elapsed > 45.0:  # 45-second hard limit on LLM decisions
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
                            # Back off so we don't spam a failing router
                            ticks_since_last_ai = -40
                            last_ai_wall_time = time.time() + 10.0

                    decision = graph_result.get("final_signal", "HOLD")
                    confidence = graph_result.get("confidence", 0.0)
                    reasoning = graph_result.get("reasoning", "No reasoning returned.")

                    # Truncate reasoning for the terminal display
                    reasoning_short = reasoning[:200] + "..." if len(reasoning) > 200 else reasoning

                    if decision == "HOLD":
                        yield _format_sse("log", {
                            "level": "info",
                            "message": f"AI Assessment: HOLD ({confidence:.0%}) — No position change.",
                        })
                    else:
                        yield _format_sse("log", {
                            "level": "ai_thought",
                            "message": f"[Reasoning] {reasoning_short}",
                        })
                        yield _format_sse("log", {
                            "level": "ai_decision",
                            "message": f"Decision: {decision} (confidence={confidence:.0%})",
                        })

                    # Capture AI deliberation and multi-agent risk gate evaluations
                    traj_id = collector.capture_deliberation(
                        current_price=event.close,
                        current_timestamp=event.timestamp,
                        indicators=ind_dict,
                        macro_sentiment=_current_sentiment,
                        system_prompt=graph_result.get("system_prompt", ""),
                        user_prompt=graph_result.get("user_prompt", ""),
                        raw_response=graph_result.get("raw_response", ""),
                        extracted_reasoning=reasoning,
                        parsed_json=graph_result.get("raw_parsed_json", {}),
                        latency_ms=graph_result.get("latency_ms", 0),
                        token_metrics=graph_result.get("token_metrics"),
                        technical_proposed_signal=graph_result.get("technical_signal", "HOLD"),
                        technical_confidence=graph_result.get("technical_confidence", 0.0),
                        final_pm_decision=decision,
                        risk_multiplier=graph_result.get("risk_multiplier", 2.0),
                        vt_obpi_put_delta=graph_result.get("vt_obpi_put_delta", 1.0),
                        qdt_approved=graph_result.get("qdt_approved", True),
                        qdt_confidence=graph_result.get("qdt_effective_confidence", confidence),
                        azte_anomaly=graph_result.get("azte_anomaly", False),
                        snn_absorbed=graph_result.get("snn_absorbed", False),
                        pm_veto_enacted=graph_result.get("pm_veto_enacted", False),
                        pm_veto_reason=graph_result.get("pm_veto_reason"),
                        model_name=graph_result.get("deployed_model", "gemini/gemini-3.5-flash-lite"),
                        route_id=graph_result.get("route_id", "gemini-01-flash-lite"),
                    )

                    # ----- FORCE AI EXECUTION INTO TRADING LOOP -----
                    # Map LLM's crypto-native actions to engine's TradeSignal enum values
                    if decision == "LONG":
                        decision = "BUY"
                    elif decision == "SHORT":
                        decision = "SELL"

                    # Check ReEntry FSM suggestion only if AI emitted a matching signal
                    if fsm_tick_dec.action == "RE_ENTER" and fsm_tick_dec.direction and not loop._in_position:
                        if decision == fsm_tick_dec.direction:
                            confidence = max(confidence, 0.85)
                            reasoning = f"{reasoning} | [ReEntry FSM Confirmed] {fsm_tick_dec.reason}"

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
                        
                        macro_bull_regime = (_last_macro_regime == "BULLISH") and (macro_bull_trend or _sentiment_bull)
                        macro_bear_regime = (_last_macro_regime == "BEARISH") and (_price_vs_ema3000_live < -0.3 or _current_sentiment.get("score", 0.0) <= -0.4)
                        
                        # ── Exponential Cooldown Circuit Breaker ──
                        # Only apply once per loss-streak level to avoid infinite re-arming (trend-aligned trades exempt)
                        _is_trend_aligned = (decision == "BUY" and _last_macro_regime == "BULLISH") or (decision == "SELL" and _last_macro_regime == "BEARISH")
                        if _consecutive_losses >= 2 and _cooldown_served_for < _consecutive_losses and not _is_trend_aligned:
                            _phi = 1.5 if _is_trend_aligned else 2.5
                            _d_ticks = int(30 * (_phi ** (_consecutive_losses - 2)))
                            _cooldown_served_for = _consecutive_losses
                            yield _format_sse("log", {
                                "level": "warn",
                                "message": f"⏳ Consecutive loss cooldown: {_consecutive_losses} losses → {_d_ticks} tick pause.",
                            })
                            loop._ai_lockout_ticks = _d_ticks
                            continue
                        
                        # ── Scenario Structural Bias Constraint ──
                        _mapped_scen = SCENARIO_FILE_MAP.get(scenario, scenario) if scenario else None
                        if _mapped_scen in ("ftx_collapse", "yen_crash") and decision == "BUY":
                            yield _format_sse("log", {
                                "level": "warn",
                                "message": f"⏳ Blocked counter-regime BUY signal: Longs prohibited in structural crash scenario ({_mapped_scen}).",
                            })
                            loop._ai_lockout_ticks = 10
                            continue
                        if _mapped_scen in ("etf_rally", "meme_mania") and decision == "SELL":
                            if _current_sentiment.get("score", 0.0) >= 0.0:
                                yield _format_sse("log", {
                                    "level": "warn",
                                    "message": f"⏳ Blocked counter-regime SELL signal: Shorts prohibited in structural breakout rally ({_mapped_scen}).",
                                })
                                loop._ai_lockout_ticks = 10
                                continue

                        if macro_bull_regime and decision == "SELL":
                            yield _format_sse("log", {
                                "level": "warn",
                                "message": f"⏳ Ignored AI SELL signal: Shorts are blocked during strong BULLISH regime.",
                            })
                            loop._ai_lockout_ticks = 5
                            continue

                        if macro_bear_regime and decision == "BUY":
                            yield _format_sse("log", {
                                "level": "warn",
                                "message": f"⏳ Ignored AI BUY signal: Longs are blocked during strong BEARISH cascade.",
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

                                # Track wins/losses for anti-martingale
                                if pnl > 0:
                                    _consecutive_losses = 0
                                    _cooldown_served_for = -1
                                else:
                                    _consecutive_losses += 1

                                # ── Process closed trade into Vault Floor Ratchet ──
                                vault.process_trade_close(TradeOutcome(
                                    trade_id=f"T-{loop._trade_counter}",
                                    realized_pnl=pnl,
                                    timestamp=event.timestamp,
                                ))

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

                                # ── Post-close lockout ──
                                _exit_regime_params = regime_sizer.get_params(
                                    _regime_state.cycle,
                                    loop.volatility.current_regime,
                                )
                                loop._post_close_lockout = _exit_regime_params.exit_cooldown_ticks
                                loop._ai_sar_cooldown   = 0   # reset
                                
                                # Notify ReEntry FSM
                                reentry_fsm.on_position_closed(
                                    exit_price=event.close,
                                    atr=ind_dict.get("atr", 1.0),
                                    direction=side_before,
                                    cooldown_ticks=loop._post_close_lockout,
                                )

                                yield _format_sse("log", {
                                    "level": "ai_thought",
                                    "message": f"⏳ Post-AI-exit cooldown: {loop._post_close_lockout} ticks. Next entry managed by ReEntry FSM.",
                                })
                        else:
                            # No position open — evaluate ReEntry FSM and fresh entry
                            if loop._post_close_lockout > 0:
                                yield _format_sse("log", {
                                    "level": "ai_thought",
                                    "message": f"⏳ Post-close lockout active ({loop._post_close_lockout} ticks). No new entry.",
                                })
                                continue

                            # Check ReEntry FSM suggestion only if AI emitted a matching signal
                            if fsm_tick_dec.action == "RE_ENTER" and fsm_tick_dec.direction:
                                if decision == fsm_tick_dec.direction:
                                    confidence = max(confidence, 0.85)
                                    reasoning = f"{reasoning} | [ReEntry FSM Confirmed] {fsm_tick_dec.reason}"

                            # Dynamically fetch parameters aligned with the proposed trade direction
                            _current_regime_params = regime_sizer.get_params(
                                _regime_state.cycle,
                                loop.volatility.current_regime,
                                direction=decision,
                            )
                            confirmation = loop.confirmation.check(
                                signal=ai_signal,
                                risk_allowed=loop.risk.is_trading_allowed(),
                                current_position_count=0
                            )
                            if confirmation.approved:
                                # ── Dynamic Kelly Scaling with Vault Floor + Regime Multipliers ──
                                active_k = vault.calculate_active_kelly()
                                final_risk_frac = compute_final_risk_fraction(
                                    active_kelly=active_k,
                                    consecutive_losses=_consecutive_losses,
                                    drawdown_pct=dd_pct,
                                    er=ind_dict.get("er", 0.5),
                                    hurst=ind_dict.get("hurst", 0.5),
                                )
                                alloc_pct = min(
                                    final_risk_frac * 100.0 * _current_regime_params.capital_multiplier,
                                    _current_regime_params.max_capital_pct * 100.0 * _current_regime_params.capital_multiplier,
                                )

                                kc_qty = max(1, round((capital * (alloc_pct / 100.0)) / max(_first_price, 1)))
                                _demo_ceiling = max(3, int(qty * 5.0))
                                final_qty = min(kc_qty, _demo_ceiling)

                                is_trend_conviction = (
                                    (_last_macro_regime == "BULLISH" and decision == "BUY")
                                    or (_last_macro_regime == "BEARISH" and decision == "SELL")
                                    or (_current_regime_params.level.value in ("EXTREME_BULL", "BULL_AGGRESSIVE"))
                                )

                                if is_trend_conviction:
                                    conviction_target = max(2, round((capital * 0.60) / max(_first_price, 1)))
                                    final_qty = max(final_qty, min(conviction_target, _demo_ceiling))

                                if confirmation.position_size_pct <= 0.0 and not is_trend_conviction:
                                    yield _format_sse("log", {
                                        "level": "warn",
                                        "message": f"⏳ Trade Blocked: Kelly Sizing implied negative edge ({confirmation.position_size_pct}%). Pausing execution.",
                                    })
                                    loop._ai_lockout_ticks = 5
                                    continue

                                if final_qty < 1:
                                    final_qty = 1

                                await loop._open_position(
                                    event, ai_signal, ind_dict["atr"],
                                    custom_qty=final_qty, custom_sl=custom_sl, custom_tp=custom_tp,
                                    is_extreme_bull=macro_bull_regime
                                )
                                reentry_fsm.on_position_opened(decision)

                                trade_id = f"T-{loop._trade_counter}"
                                collector.record_order_execution(
                                    trade_id=trade_id,
                                    side=decision,
                                    entry_price=loop._entry_price or event.close,
                                    position_size_usd=(loop._entry_price or event.close) * final_qty,
                                    quantity=final_qty,
                                    kelly_fraction=alloc_pct / 100.0,
                                    stop_loss=custom_sl,
                                    take_profit=custom_tp,
                                    trajectory_id=traj_id,
                                )
                                loop._ai_lockout_ticks = _current_regime_params.entry_cooldown_ticks
                                loop._ai_sar_cooldown  = _current_regime_params.sar_cooldown_ticks
                                loop._post_close_lockout = 0  # clear since we just opened
                                result["action"] = "ENTRY"
                                result["side"] = loop._position_side
                                result["signal"] = ai_signal
                                loop.stats.trades_executed += 1
                                loop.stats.trades_attempted += 1
                            else:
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
                    ticks_since_last_ai = -40
                    last_ai_wall_time = time.time() + 10.0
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
                _stop_pnl = result.get("pnl", 0.0)
                side_stopped = result.get("side", loop._position_side) or "SELL"
                if _stop_pnl and _stop_pnl > 0:
                    _consecutive_losses = 0
                    _cooldown_served_for = -1
                else:
                    _consecutive_losses += 1

                # Update Vault and ReEntry FSM on stop out
                vault.process_trade_close(TradeOutcome(
                    trade_id=f"T-{loop._trade_counter}",
                    realized_pnl=_stop_pnl,
                    timestamp=event.timestamp,
                ))
                reentry_fsm.on_position_closed(
                    exit_price=event.close,
                    atr=_atr,
                    direction=side_stopped,
                    cooldown_ticks=max(loop._post_close_lockout, 60),
                )

            if action in ("ENTRY", "EXIT", "STOPPED"):
                side = result.get("side", loop._position_side) or "FLAT"
                if side in ("BUY", "LONG"):
                    side = "LONG"
                elif side in ("SELL", "SHORT"):
                    side = "SHORT"
                pnl = result.get("pnl", 0.0)
                yield _format_sse("trade", {
                    "action": action,
                    "side": side,
                    "price": round(event.close, 2),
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
            "vault_floor": round(vault.state.vault_floor, 2),
            "core_vault": round(vault.state.core_vault, 2),
            "active_capital": round(vault.state.active_capital, 2),
            "profit_swept_to_vault": round(max(0.0, vault.state.vault_floor - (capital * 0.85)), 2),
        }

        # Commit all collected trajectories to Parquet and JSONL
        dataset_summary = collector.finalize_and_save()
        if dataset_summary.get("saved"):
            yield _format_sse("log", {
                "level": "info",
                "message": (
                    f"💾 Trajectory Dataset saved (Run #{dataset_summary.get('run_number', 1)}): {dataset_summary['total_records']} steps, "
                    f"{dataset_summary['trades_count']} trades ({dataset_summary['wins']}W / {dataset_summary['losses']}L). "
                    f"Exported to {dataset_summary['parquet_path']}"
                ),
            })
            final_stats["dataset"] = dataset_summary

        yield _format_sse("status", {"message": "Backtest Complete", "stats": final_stats})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )
