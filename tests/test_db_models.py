"""
Tests for database models and CRUD operations.

Uses SQLite in-memory for fast testing without Postgres.
JSONB columns are compiled as JSON for SQLite compatibility.
"""

from __future__ import annotations

import uuid
import pytest
from sqlalchemy import JSON, create_engine, event, inspect, select
from sqlalchemy.orm import Session, sessionmaker

from quantioa.db.base import Base
from quantioa.db.models import (
    AIDecisionLog,
    AuditTrail,
    PerformanceSnapshot,
    Trade,
    User,
    WalletConnection,
)

# ── SQLite-compatible engine ──────────────────────────────────────────────────
# Override JSONB → JSON for SQLite (JSONB is Postgres-only)

from sqlalchemy.dialects.postgresql import JSONB


@event.listens_for(Base.metadata, "before_create")
def _patch_jsonb_for_sqlite(target, connection, **kw):
    """Replace JSONB columns with JSON for SQLite tests."""
    if connection.dialect.name == "sqlite":
        for table in target.tables.values():
            for col in table.columns:
                if isinstance(col.type, JSONB):
                    col.type = JSON()


_TEST_ENGINE = create_engine("sqlite:///:memory:", echo=False)
_TestSession = sessionmaker(bind=_TEST_ENGINE)


@pytest.fixture(autouse=True)
def setup_db():
    """Create all tables before each test, drop after."""
    Base.metadata.create_all(_TEST_ENGINE)
    yield
    Base.metadata.drop_all(_TEST_ENGINE)


@pytest.fixture
def db():
    """Provide a transactional test session."""
    session = _TestSession()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


# ── Table Structure Tests ────────────────────────────────────────────────────


def test_all_tables_created():
    """Verify all 6 tables exist."""
    inspector = inspect(_TEST_ENGINE)
    tables = inspector.get_table_names()
    assert "users" in tables
    assert "wallet_connections" in tables
    assert "trades" in tables
    assert "ai_decision_log" in tables
    assert "audit_trail" in tables
    assert "performance_snapshots" in tables


def test_user_table_columns():
    inspector = inspect(_TEST_ENGINE)
    columns = {col["name"] for col in inspector.get_columns("users")}
    required = {
        "id", "wallet_address", "role", "is_active", "display_name",
        "risk_tolerance", "max_daily_loss_pct", "max_weekly_drawdown_pct",
        "created_at", "updated_at", "last_login_at",
    }
    assert required.issubset(columns), f"Missing columns: {required - columns}"


def test_trade_table_columns():
    inspector = inspect(_TEST_ENGINE)
    columns = {col["name"] for col in inspector.get_columns("trades")}
    required = {
        "id", "user_id", "symbol", "side", "quantity",
        "entry_price", "exit_price", "pnl", "pnl_pct",
        "ai_reasoning", "ai_model_used", "status", "exit_reason",
        "exchange_order_id", "strategy_id",
    }
    assert required.issubset(columns), f"Missing columns: {required - columns}"


def test_ai_decision_log_columns():
    inspector = inspect(_TEST_ENGINE)
    columns = {col["name"] for col in inspector.get_columns("ai_decision_log")}
    required = {
        "id", "user_id", "symbol", "decision_type",
        "signal", "confidence", "model_id", "reasoning",
        "action_taken", "created_at",
    }
    assert required.issubset(columns), f"Missing columns: {required - columns}"


def test_wallet_connections_unique_constraint():
    """Verify user can only have one connection per exchange type."""
    inspector = inspect(_TEST_ENGINE)
    unique_constraints = inspector.get_unique_constraints("wallet_connections")
    constraint_columns = [
        tuple(c["column_names"]) for c in unique_constraints
    ]
    assert ("user_id", "exchange_type") in constraint_columns


# ── Model CRUD Tests ─────────────────────────────────────────────────────────


def test_create_user(db: Session):
    user = User(
        wallet_address="0x1234567890123456789012345678901234567890",
        role="TRADER",
    )
    db.add(user)
    db.flush()
    assert user.id is not None
    assert user.wallet_address == "0x1234567890123456789012345678901234567890"
    assert user.role == "TRADER"
    assert user.is_active is True


def test_user_unique_wallet(db: Session):
    u1 = User(wallet_address="0xabc", role="TRADER")
    u2 = User(wallet_address="0xabc", role="TRADER")
    db.add(u1)
    db.flush()
    db.add(u2)
    with pytest.raises(Exception):  # IntegrityError
        db.flush()


def test_create_wallet_connection(db: Session):
    user = User(wallet_address="0xuser", role="TRADER")
    db.add(user)
    db.flush()

    conn = WalletConnection(
        user_id=user.id,
        exchange_type="HYPERLIQUID",
        sub_account_address="0xsub",
        is_authorized=True,
    )
    db.add(conn)
    db.flush()
    assert conn.id is not None
    assert conn.exchange_type == "HYPERLIQUID"


def test_create_trade(db: Session):
    user = User(wallet_address="0xtrader", role="TRADER")
    db.add(user)
    db.flush()

    trade = Trade(
        user_id=user.id,
        symbol="BTC/USDT",
        side="LONG",
        quantity=1,
        entry_price=50000.0,
        status="OPEN",
    )
    db.add(trade)
    db.flush()
    assert trade.id is not None
    assert trade.symbol == "BTC/USDT"


def test_create_ai_decision(db: Session):
    user = User(wallet_address="0xai", role="TRADER")
    db.add(user)
    db.flush()

    decision = AIDecisionLog(
        user_id=user.id,
        symbol="BTC/USDT",
        decision_type="SIGNAL_GENERATION",
        signal="BUY",
        confidence=0.85,
        model_id="google/gemini-3.1-flash-lite-preview",
        reasoning="Strong momentum indicators...",
    )
    db.add(decision)
    db.flush()
    assert decision.id is not None


def test_create_audit_trail(db: Session):
    user = User(wallet_address="0xaudit", role="TRADER")
    db.add(user)
    db.flush()

    entry = AuditTrail(
        user_id=user.id,
        action="LOGIN",
        ip_address="127.0.0.1",
    )
    db.add(entry)
    db.flush()
    assert entry.id is not None


def test_cascade_delete_user(db: Session):
    """Deleting a user should cascade-delete all related records."""
    user = User(wallet_address="0xcascade", role="TRADER")
    db.add(user)
    db.flush()

    trade = Trade(
        user_id=user.id, symbol="BTC/USDT", side="LONG",
        quantity=1, entry_price=50000.0,
    )
    conn = WalletConnection(
        user_id=user.id, exchange_type="HYPERLIQUID",
    )
    db.add_all([trade, conn])
    db.flush()

    assert db.execute(
        select(Trade).where(Trade.user_id == user.id)
    ).scalar_one_or_none() is not None

    db.delete(user)
    db.flush()

    assert db.execute(
        select(Trade).where(Trade.user_id == user.id)
    ).scalar_one_or_none() is None
    assert db.execute(
        select(WalletConnection).where(WalletConnection.user_id == user.id)
    ).scalar_one_or_none() is None


def test_user_repr():
    user = User(wallet_address="0xrepr", role="TRADER")
    assert "0xrepr" in repr(user)
    assert "TRADER" in repr(user)


def test_trade_repr():
    trade = Trade(
        user_id=uuid.uuid4(), symbol="BTC/USDT", side="SHORT",
        quantity=1, entry_price=50000.0, status="OPEN",
    )
    assert "BTC/USDT" in repr(trade)
    assert "SHORT" in repr(trade)
