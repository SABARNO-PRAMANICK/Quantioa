"""
CRUD repositories for Quantioa database models.

Each repository provides async create/read/update/delete operations
scoped to a user_id for multi-tenant isolation.

Usage::

    from quantioa.db.crud import UserRepo, TradeRepo

    async with AsyncSessionLocal() as db:
        user = await UserRepo.create(db, email="a@b.com", password_hash="...")
        trades = await TradeRepo.list_by_user(db, user.id, limit=50)
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update, delete, func, desc
from sqlalchemy.ext.asyncio import AsyncSession

from quantioa.db.models import (
    AIDecisionLog,
    AuditTrail,
    WalletConnection,
    PerformanceSnapshot,
    SentimentHistory,
    Trade,
    User,
)


# ── User Repository ──────────────────────────────────────────────────────────


class UserRepo:
    """CRUD operations for the users table."""

    @staticmethod
    async def create(
        db: AsyncSession,
        *,
        wallet_address: str,
        role: str = "FREE_TRADER",
        display_name: str | None = None,
    ) -> User:
        user = User(
            wallet_address=wallet_address,
            role=role,
            display_name=display_name,
        )
        db.add(user)
        await db.flush()
        return user

    @staticmethod
    async def get_by_id(db: AsyncSession, user_id: uuid.UUID) -> User | None:
        return await db.get(User, user_id)

    @staticmethod
    async def get_by_wallet_address(db: AsyncSession, wallet_address: str) -> User | None:
        result = await db.execute(select(User).where(User.wallet_address == wallet_address))
        return result.scalar_one_or_none()

    @staticmethod
    async def update_last_login(db: AsyncSession, user_id: uuid.UUID) -> None:
        await db.execute(
            update(User)
            .where(User.id == user_id)
            .values(last_login_at=datetime.now(timezone.utc))
        )

    @staticmethod
    async def update_role(db: AsyncSession, user_id: uuid.UUID, role: str) -> None:
        await db.execute(
            update(User).where(User.id == user_id).values(role=role)
        )

    @staticmethod
    async def accept_ai_disclosure(db: AsyncSession, user_id: uuid.UUID) -> None:
        await db.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                ai_disclosure_accepted=True,
                consent_timestamp=datetime.now(timezone.utc),
            )
        )

    @staticmethod
    async def count(db: AsyncSession) -> int:
        result = await db.execute(select(func.count()).select_from(User))
        return result.scalar_one()


# ── Broker Account Repository ────────────────────────────────────────────────


class WalletConnectionRepo:
    """CRUD for user broker connections."""

    @staticmethod
    async def upsert(
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        exchange_type: str,
        sub_account_address: str = "",
        is_authorized: bool = False,
    ) -> WalletConnection:
        """Insert or update a broker account for a user."""
        result = await db.execute(
            select(WalletConnection).where(
                WalletConnection.user_id == user_id,
                WalletConnection.exchange_type == exchange_type,
            )
        )
        account = result.scalar_one_or_none()

        if account:
            account.sub_account_address = sub_account_address
            account.is_authorized = is_authorized
            if is_authorized:
                account.authorized_at = datetime.now(timezone.utc)
        else:
            account = WalletConnection(
                user_id=user_id,
                exchange_type=exchange_type,
                sub_account_address=sub_account_address,
                is_authorized=is_authorized,
            )
            db.add(account)

        await db.flush()
        return account

    @staticmethod
    async def get_by_user_and_exchange(
        db: AsyncSession, user_id: uuid.UUID, exchange_type: str
    ) -> WalletConnection | None:
        result = await db.execute(
            select(WalletConnection).where(
                WalletConnection.user_id == user_id,
                WalletConnection.exchange_type == exchange_type,
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def list_by_user(
        db: AsyncSession, user_id: uuid.UUID
    ) -> list[WalletConnection]:
        result = await db.execute(
            select(WalletConnection).where(WalletConnection.user_id == user_id)
        )
        return list(result.scalars().all())

    @staticmethod
    async def disconnect(
        db: AsyncSession, user_id: uuid.UUID, exchange_type: str
    ) -> None:
        await db.execute(
            delete(WalletConnection).where(
                WalletConnection.user_id == user_id,
                WalletConnection.exchange_type == exchange_type,
            )
        )


# ── Trade Repository ─────────────────────────────────────────────────────────


class TradeRepo:
    """CRUD for trade records."""

    @staticmethod
    async def create(db: AsyncSession, **kwargs) -> Trade:
        trade = Trade(**kwargs)
        db.add(trade)
        await db.flush()
        return trade

    @staticmethod
    async def get_by_id(db: AsyncSession, trade_id: uuid.UUID) -> Trade | None:
        return await db.get(Trade, trade_id)

    @staticmethod
    async def list_by_user(
        db: AsyncSession,
        user_id: uuid.UUID,
        *,
        symbol: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Trade]:
        stmt = (
            select(Trade)
            .where(Trade.user_id == user_id)
            .order_by(Trade.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if symbol:
            stmt = stmt.where(Trade.symbol == symbol)
        if status:
            stmt = stmt.where(Trade.status == status)
        result = await db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def close_trade(
        db: AsyncSession,
        trade_id: uuid.UUID,
        *,
        exit_price: float,
        pnl: float,
        pnl_pct: float,
        exit_reason: str = "",
    ) -> None:
        await db.execute(
            update(Trade)
            .where(Trade.id == trade_id)
            .values(
                exit_price=exit_price,
                pnl=pnl,
                pnl_pct=pnl_pct,
                exit_reason=exit_reason,
                status="CLOSED",
                closed_at=datetime.now(timezone.utc),
            )
        )

    @staticmethod
    async def count_by_user(
        db: AsyncSession, user_id: uuid.UUID, status: str | None = None
    ) -> int:
        stmt = select(func.count()).select_from(Trade).where(Trade.user_id == user_id)
        if status:
            stmt = stmt.where(Trade.status == status)
        result = await db.execute(stmt)
        return result.scalar_one()


# ── AI Decision Log Repository ───────────────────────────────────────────────


class AIDecisionLogRepo:
    """CRUD for AI decision audit trail (SEBI 5-year retention)."""

    @staticmethod
    async def create(db: AsyncSession, **kwargs) -> AIDecisionLog:
        log = AIDecisionLog(**kwargs)
        db.add(log)
        await db.flush()
        return log

    @staticmethod
    async def list_by_user(
        db: AsyncSession,
        user_id: uuid.UUID,
        *,
        symbol: str | None = None,
        decision_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AIDecisionLog]:
        stmt = (
            select(AIDecisionLog)
            .where(AIDecisionLog.user_id == user_id)
            .order_by(AIDecisionLog.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if symbol:
            stmt = stmt.where(AIDecisionLog.symbol == symbol)
        if decision_type:
            stmt = stmt.where(AIDecisionLog.decision_type == decision_type)
        result = await db.execute(stmt)
        return list(result.scalars().all())


# ── Audit Trail Repository ──────────────────────────────────────────────────


class AuditTrailRepo:
    """CRUD for generic audit trail."""

    @staticmethod
    async def log_action(
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        action: str,
        resource_type: str = "",
        resource_id: str = "",
        details: dict | None = None,
        ip_address: str = "",
        user_agent: str = "",
    ) -> AuditTrail:
        entry = AuditTrail(
            user_id=user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details=details,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.add(entry)
        await db.flush()
        return entry

    @staticmethod
    async def list_by_user(
        db: AsyncSession,
        user_id: uuid.UUID,
        *,
        action: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[AuditTrail]:
        stmt = (
            select(AuditTrail)
            .where(AuditTrail.user_id == user_id)
            .order_by(AuditTrail.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if action:
            stmt = stmt.where(AuditTrail.action == action)
        result = await db.execute(stmt)
        return list(result.scalars().all())


# ── Performance Snapshot Repository ──────────────────────────────────────────


class PerformanceSnapshotRepo:
    """CRUD for daily performance snapshots."""

    @staticmethod
    async def upsert(
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        snapshot_date: datetime,
        **metrics,
    ) -> PerformanceSnapshot:
        result = await db.execute(
            select(PerformanceSnapshot).where(
                PerformanceSnapshot.user_id == user_id,
                PerformanceSnapshot.snapshot_date == snapshot_date,
            )
        )
        snap = result.scalar_one_or_none()

        if snap:
            for k, v in metrics.items():
                setattr(snap, k, v)
        else:
            snap = PerformanceSnapshot(
                user_id=user_id,
                snapshot_date=snapshot_date,
                **metrics,
            )
            db.add(snap)

        await db.flush()
        return snap

    @staticmethod
    async def get_range(
        db: AsyncSession,
        user_id: uuid.UUID,
        start_date: datetime,
        end_date: datetime,
    ) -> list[PerformanceSnapshot]:
        result = await db.execute(
            select(PerformanceSnapshot)
            .where(
                PerformanceSnapshot.user_id == user_id,
                PerformanceSnapshot.snapshot_date >= start_date,
                PerformanceSnapshot.snapshot_date <= end_date,
            )
            .order_by(PerformanceSnapshot.snapshot_date)
        )
        return list(result.scalars().all())


# ── Sentiment History Repository ─────────────────────────────────────────────


class SentimentHistoryRepo:
    """Append-only time series of AI sentiment + free news tone (evaluable history)."""

    @staticmethod
    async def record(
        db: AsyncSession,
        symbol: str,
        score: float,
        confidence: float,
        tone_avg: float = 0.0,
        geo_score: float = 0.0,
        source: str = "unknown",
        summary: str = "",
        factors: dict | None = None,
        payload: dict | None = None,
    ) -> SentimentHistory:
        row = SentimentHistory(
            symbol=symbol,
            score=score,
            confidence=confidence,
            tone_avg=tone_avg,
            geo_score=geo_score,
            source=source,
            summary=summary[:2000],
            factors=factors,
            payload=payload,
        )
        db.add(row)
        await db.flush()
        return row

    @staticmethod
    async def recent(
        db: AsyncSession,
        symbol: str | None = None,
        limit: int = 200,
    ) -> list[SentimentHistory]:
        stmt = select(SentimentHistory)
        if symbol:
            stmt = stmt.where(SentimentHistory.symbol == symbol)
        stmt = stmt.order_by(desc(SentimentHistory.time)).limit(max(1, min(limit, 1000)))
        result = await db.execute(stmt)
        return list(result.scalars().all())
