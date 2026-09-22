"""Add TimescaleDB market_ticks hypertable

Revision ID: 123456abcdef
Revises: 22c57845ebaa
Create Date: 2026-03-16 18:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '123456abcdef'
down_revision: Union[str, None] = '22c57845ebaa'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # We must ensure timescaledb extension exists since it's required for hypertable
    import logging
    logger = logging.getLogger("alembic")
    has_timescaledb = False
    bind = op.get_bind()
    ext_available = bind.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'")).scalar()
    if ext_available:
        try:
            op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE;")
            has_timescaledb = True
        except Exception as e:
            logger.warning("TimescaleDB extension failed to load: %s", e)
    else:
        logger.warning("TimescaleDB extension not available in this postgres instance. Falling back to standard table.")

    # 1. Create the standard PostgreSQL table
    op.create_table(
        'market_ticks',
        sa.Column('time', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('symbol', sa.Text(), nullable=False),
        sa.Column('open', sa.Float(), nullable=True),
        sa.Column('high', sa.Float(), nullable=True),
        sa.Column('low', sa.Float(), nullable=True),
        sa.Column('close', sa.Float(), nullable=False),
        sa.Column('volume', sa.BigInteger(), server_default='0'),
        sa.Column('bid', sa.Float(), nullable=True),
        sa.Column('ask', sa.Float(), nullable=True),
        sa.Column('bid_qty', sa.Integer(), nullable=True),
        sa.Column('ask_qty', sa.Integer(), nullable=True),
    )

    # 2. Convert standard table to TimescaleDB hypertable partitioned on 'time'
    if has_timescaledb:
        try:
            op.execute(
                "SELECT create_hypertable('market_ticks', 'time', if_not_exists => TRUE);"
            )
        except Exception as e:
            logger.warning("Failed to convert market_ticks to hypertable: %s", e)
            has_timescaledb = False

    # 3. Create index for faster querying
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_ticks_symbol_time ON market_ticks (symbol, time DESC);"
    )

    # 4. Create Materialized View for Candlesticks
    if has_timescaledb:
        try:
            op.execute("""
                CREATE MATERIALIZED VIEW IF NOT EXISTS candles_1m
                WITH (timescaledb.continuous) AS
                SELECT
                    time_bucket('1 minute', time) AS bucket,
                    symbol,
                    first(open, time) AS open,
                    max(high) AS high,
                    min(low) AS low,
                    last(close, time) AS close,
                    sum(volume) AS volume
                FROM market_ticks
                GROUP BY bucket, symbol;
            """)

            # 5. Add refresh policy for continuous aggregate (every minute)
            op.execute("""
                SELECT add_continuous_aggregate_policy('candles_1m',
                    start_offset => INTERVAL '3 minutes',
                    end_offset => INTERVAL '1 minute',
                    schedule_interval => INTERVAL '1 minute');
            """)
        except Exception as e:
            logger.warning("Failed to create TimescaleDB continuous aggregates/policies: %s", e)


def downgrade() -> None:
    op.execute("DROP MATERIALIZED VIEW IF NOT EXISTS candles_1m CASCADE;")
    op.drop_table('market_ticks')
    # extension is left intact
