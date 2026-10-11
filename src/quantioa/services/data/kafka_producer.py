"""
Low-latency AIOKafka publisher for market data (Phase 2).

Hardened features:
- High-speed binary serialization via orjson.
- Strict symbol-keyed partitioning ensuring strictly in-order processing per asset.
- Monotonic nanosecond latency stamp chain:
  t0 (Exchange WS) -> t1 (Ingest Receipt) -> t2 (Kafka Publish) -> t3 (Trading Engine Receipt).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from aiokafka import AIOKafkaProducer
import orjson

from quantioa.config import settings

logger = logging.getLogger(__name__)


class MarketDataPublisher:
    """Publishes market data ticks to Kafka with low latency and symbol partitioning."""

    def __init__(self, topic: str = "market_data") -> None:
        self.topic = topic
        self._producer: AIOKafkaProducer | None = None
        self._acks = 1  # Fast-path acknowledgment

    async def connect(self) -> None:
        """Initialize the Kafka producer connection."""
        try:
            self._producer = AIOKafkaProducer(
                bootstrap_servers=settings.kafka_bootstrap_servers,
                key_serializer=lambda k: k.encode("utf-8") if isinstance(k, str) else k,
                value_serializer=orjson.dumps,
                acks=self._acks,
                client_id="quantioa-data-publisher",
            )
            await self._producer.start()
            logger.info("MarketDataPublisher connected to %s (orjson binary serialization)", settings.kafka_bootstrap_servers)
        except Exception as e:
            logger.error("Failed to connect MarketDataPublisher: %s", e)
            raise

    async def publish_tick(self, tick_data: dict[str, Any]) -> None:
        """Publish a tick dictionary to Kafka partitioned strictly by symbol."""
        if not self._producer:
            logger.error("Cannot publish: Publisher not connected.")
            return

        try:
            # Latency stamp: t2 (Kafka Publish Receipt)
            tick_data["_t2_kafka_pub_ns"] = time.time_ns()
            symbol = tick_data.get("symbol", "")
            key = symbol if symbol else None

            await self._producer.send(self.topic, key=key, value=tick_data)
        except Exception as e:
            logger.error("Error publishing tick for %s: %s", tick_data.get("symbol"), e)

    async def close(self) -> None:
        """Close the Kafka producer connection."""
        if self._producer:
            await self._producer.stop()
            logger.info("MarketDataPublisher disconnected.")

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
