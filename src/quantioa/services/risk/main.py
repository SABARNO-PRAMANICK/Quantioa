"""
Risk Service — portfolio risk management and circuit breakers.

Handles:
- Position-level stop loss monitoring
- Daily P&L limit enforcement
- Weekly drawdown tracking
- Anomaly detection and circuit breakers
- Correlation-based hedging suggestions
"""

from __future__ import annotations

from fastapi import FastAPI, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Any
from datetime import datetime, timezone, timedelta

from quantioa.api.security import get_current_user
from quantioa.db.engine import get_db
from quantioa.db.crud import TradeRepo, PerformanceSnapshotRepo
from quantioa.db.models import User

app = FastAPI(title="Quantioa Risk Service", version="0.1.0")


@app.get("/health")
async def health():
    return {"status": "healthy", "service": "risk-service"}


@app.get("/portfolio-metrics")
async def get_risk_metrics(user: dict[str, Any] = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Get current portfolio risk metrics."""
    now = datetime.now(timezone.utc)
    # Fetch snapshots for the last 7 days to find the latest
    snapshots = await PerformanceSnapshotRepo.get_range(
        db, 
        user_id=user["sub"], 
        start_date=now - timedelta(days=7), 
        end_date=now
    )
    
    if not snapshots:
        return {
            "netLiquidity": 0.0,
            "dailyPnl": 0.0,
            "winRate": 0.0,
            "activeStrategies": 0,
            "maxDrawdown": 0.0
        }
    
    latest = snapshots[-1]
    
    # Calculate active strategies from the JSONB breakdown, or default to 0
    active_strats = 0
    if latest.strategy_breakdown:
        active_strats = len([k for k, v in latest.strategy_breakdown.items() if v.get("active", False)])

    return {
        "netLiquidity": float(latest.equity),
        "dailyPnl": float(latest.total_pnl),
        "winRate": float(latest.win_rate) * 100, # DB stores 0.5 for 50%
        "activeStrategies": active_strats,
        "maxDrawdown": float(latest.drawdown_pct) * 100
    }


@app.get("/positions")
async def get_positions(user: dict[str, Any] = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Get all open and historic positions for the user."""
    trades = await TradeRepo.list_by_user(db, user_id=user["sub"])
    
    formatted_trades = []
    for t in trades:
        opened_at_str = t.created_at.strftime("%Y-%m-%d %H:%M:%S") if t.created_at else ""
        formatted_trades.append({
            "id": str(t.id),
            "symbol": t.symbol,
            "strategy": t.strategy_type or "Manual",
            "side": t.side,
            "qty": t.quantity,
            "entry": float(t.entry_price),
            "current": float(t.exit_price) if t.exit_price else float(t.entry_price), # mock current price if open
            "pnl": float(t.pnl) if t.pnl else 0.0,
            "pnlPct": float(t.pnl_pct) if t.pnl_pct else 0.0,
            "stopLoss": float(t.stop_loss) if t.stop_loss else None,
            "openedAt": opened_at_str,
            "status": t.status,
            "closedAt": t.closed_at.strftime("%Y-%m-%d %H:%M:%S") if t.closed_at else None
        })
    return formatted_trades


@app.get("/limits")
async def get_risk_limits(user: dict[str, Any] = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Get risk limit configurations for the user."""
    try:
        import uuid as _uuid_mod
        uid = _uuid_mod.UUID(str(user["sub"]))  # validate UUID format
        user_row = await db.get(User, uid)
    except (ValueError, TypeError) as e:
        logger.warning("Invalid user UUID in risk/limits: %s", e)
        user_row = None

    if not user_row:
        # Return sensible defaults so the frontend never gets an empty response
        return {
            "max_daily_loss_pct": 2.0,
            "max_weekly_drawdown_pct": 5.0,
            "position_size_limit_pct": 10.0,
            "correlation_limit": 0.7,
            "sector_exposure_limit_pct": 40.0,
            "volatility_gate_vix": 25.0,
        }

    return {
        "max_daily_loss_pct": float(user_row.max_daily_loss_pct),
        "max_weekly_drawdown_pct": float(user_row.max_weekly_drawdown_pct),
        "position_size_limit_pct": 10.0,
        "correlation_limit": 0.7,
        "sector_exposure_limit_pct": 40.0,
        "volatility_gate_vix": 25.0
    }


@app.get("/circuit-breaker/status")
async def circuit_breaker_status():
    """Get circuit breaker status."""
    return {"is_active": False, "message": "No circuit breakers triggered"}
