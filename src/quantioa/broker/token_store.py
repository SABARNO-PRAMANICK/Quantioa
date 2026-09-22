"""
Secure token storage with Redis primary + JSON file fallback.

Production: Tokens stored in Redis for multi-service access.
Development: Falls back to local JSON files when Redis is unavailable.

Token key format: ``quantioa:token:{user_id}:{exchange}``
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from quantioa.broker.types import TokenPair
from quantioa.config import settings

logger = logging.getLogger(__name__)

# Default fallback storage path for development
_DEFAULT_TOKEN_DIR = Path.home() / ".quantioa" / "tokens"

# Redis key prefix
_REDIS_PREFIX = "quantioa:token"

# Token TTL in Redis — 7 days (API wallet keys don't expire, but we rotate)
_TOKEN_TTL_SECONDS = 7 * 24 * 3600


def _token_to_dict(token: TokenPair) -> dict:
    """Serialize a TokenPair to a JSON-safe dict."""
    return {
        "access_token": token.access_token,
        "token_type": token.token_type,
        "expires_at": token.expires_at,
        "refresh_token": token.refresh_token,
        "user_id": token.user_id,
        "exchanges": token.exchanges,
        "products": token.products,
    }


def _dict_to_token(data: dict) -> TokenPair:
    """Deserialize a dict to a TokenPair."""
    return TokenPair(
        access_token=data["access_token"],
        token_type=data.get("token_type", "Bearer"),
        expires_at=data.get("expires_at", 0.0),
        refresh_token=data.get("refresh_token", ""),
        user_id=data.get("user_id", ""),
        exchanges=data.get("exchanges", []),
        products=data.get("products", []),
    )


class TokenStore:
    """Persists and retrieves exchange tokens with Redis primary + file fallback.

    Uses Redis as the primary store for production (enables multi-service
    token sharing). Falls back to local JSON files when Redis is unavailable.

    Usage::

        store = TokenStore()
        store.save("0xabc...", "HYPERLIQUID", token_pair)
        token = store.load("0xabc...", "HYPERLIQUID")
    """

    def __init__(
        self,
        storage_dir: Path | None = None,
        redis_url: str | None = None,
    ) -> None:
        self._dir = storage_dir or _DEFAULT_TOKEN_DIR
        self._dir.mkdir(parents=True, exist_ok=True)

        self._redis = None
        self._redis_url = redis_url or settings.redis_url

        # Try to connect to Redis
        try:
            import redis

            self._redis = redis.Redis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=3,
            )
            # Verify connection
            self._redis.ping()
            logger.info("TokenStore: Redis connected at %s", self._redis_url)
        except Exception as e:
            logger.warning(
                "TokenStore: Redis unavailable (%s), using file fallback", e
            )
            self._redis = None

    # ── Redis key helpers ──────────────────────────────────────────────────

    @staticmethod
    def _redis_key(user_id: str, exchange: str) -> str:
        return f"{_REDIS_PREFIX}:{user_id}:{exchange.lower()}"

    # ── File path helpers ──────────────────────────────────────────────────

    def _token_path(self, user_id: str, exchange: str) -> Path:
        return self._dir / f"{user_id}_{exchange.lower()}.json"

    # ── Save ───────────────────────────────────────────────────────────────

    def save(self, user_id: str, exchange: str, token_pair: TokenPair) -> None:
        """Persist a token pair to Redis (primary) and file (backup)."""
        data = _token_to_dict(token_pair)
        json_str = json.dumps(data, indent=2)

        # Always save to file as backup
        path = self._token_path(user_id, exchange)
        path.write_text(json_str)
        os.chmod(path, 0o600)

        # Save to Redis if available
        if self._redis is not None:
            try:
                key = self._redis_key(user_id, exchange)
                self._redis.set(key, json_str, ex=_TOKEN_TTL_SECONDS)
                logger.info(
                    "Token saved to Redis for user=%s exchange=%s", user_id, exchange
                )
                return
            except Exception as e:
                logger.warning("Redis save failed, file backup used: %s", e)

        logger.info("Token saved to file for user=%s exchange=%s", user_id, exchange)

    # ── Load ───────────────────────────────────────────────────────────────

    def load(self, user_id: str, exchange: str) -> TokenPair | None:
        """Load a token pair from Redis (primary) or file (fallback).

        Returns ``None`` if no token is found in either store.
        """
        # Try Redis first
        if self._redis is not None:
            try:
                key = self._redis_key(user_id, exchange)
                raw = self._redis.get(key)
                if raw:
                    data = json.loads(raw)
                    return _dict_to_token(data)
            except Exception as e:
                logger.warning("Redis load failed, trying file: %s", e)

        # Fallback to file
        path = self._token_path(user_id, exchange)
        if not path.exists():
            return None

        try:
            data = json.loads(path.read_text())
            return _dict_to_token(data)
        except (json.JSONDecodeError, KeyError) as e:
            logger.warning("Failed to load token from file for user=%s: %s", user_id, e)
            return None

    # ── Delete ─────────────────────────────────────────────────────────────

    def delete(self, user_id: str, exchange: str) -> None:
        """Remove stored tokens for a user/exchange pair from both stores."""
        # Delete from Redis
        if self._redis is not None:
            try:
                key = self._redis_key(user_id, exchange)
                self._redis.delete(key)
            except Exception as e:
                logger.warning("Redis delete failed: %s", e)

        # Delete from file
        path = self._token_path(user_id, exchange)
        if path.exists():
            path.unlink()
            logger.info("Token deleted for user=%s exchange=%s", user_id, exchange)

    # ── Utility ────────────────────────────────────────────────────────────

    def has_token(self, user_id: str, exchange: str) -> bool:
        """Check if a token exists (regardless of validity)."""
        # Check Redis first
        if self._redis is not None:
            try:
                key = self._redis_key(user_id, exchange)
                if self._redis.exists(key):
                    return True
            except Exception:
                pass

        # Fallback to file
        return self._token_path(user_id, exchange).exists()
