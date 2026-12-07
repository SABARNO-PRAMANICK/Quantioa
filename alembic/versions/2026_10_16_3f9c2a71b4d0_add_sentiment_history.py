"""Add sentiment_history hypertable

Revision ID: 3f9c2a71b4d0
Revises: 123456abcdef
Create Date: 2026-10-16 00:00:00.000000

Persists AI sentiment + free news tone per symbol as an evaluable time series.
Uses a TimescaleDB hypertable when the extension is available, otherwise a
standard PostgreSQL table (same graceful pattern as market_ticks).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '3f9c2a71b4d0'
down_revision: Union[str, None] = '123456abcdef'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    import logging
    logger = logging.getLogger("alembic")

    has_timescaledb = False
    bind = op.get_bind()
    try:
        ext_available = bind.execute(
            sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'")
        ).scalar()
        if ext_available:
            op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE;")
            has_timescaledb = True
    except Exception as e:
        logger.warning("TimescaleDB extension unavailable for sentiment_history: %s", e)

    op.create_table(
        'sentiment_history',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            'time', sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column('symbol', sa.Text(), nullable=False),
        sa.Column('score', sa.Float(), nullable=True),
        sa.Column('confidence', sa.Float(), nullable=True),
        sa.Column('tone_avg', sa.Float(), nullable=True),
        sa.Column('geo_score', sa.Float(), nullable=True),
        sa.Column('source', sa.Text(), nullable=True),
        sa.Column('summary', sa.Text(), nullable=True),
        sa.Column('factors', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )

    if has_timescaledb:
        try:
            op.execute(
                "SELECT create_hypertable('sentiment_history', 'time', if_not_exists => TRUE);"
            )
        except Exception as e:
            logger.warning("Failed to convert sentiment_history to hypertable: %s", e)

    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_sentiment_symbol_time "
        "ON sentiment_history (symbol, time DESC);"
    )


def downgrade() -> None:
    op.drop_table('sentiment_history')
