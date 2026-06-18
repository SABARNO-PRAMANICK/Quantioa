"""
Auth Service — SIWE (Sign-In With Ethereum) wallet authentication.

Handles:
- SIWE nonce generation and verification (EIP-4361)
- JWT access/refresh token management
- Wallet-based user registration (auto-create on first sign-in)
- Hyperliquid sub-account connection status
- API key management for programmatic access
- Performance fee tracking per wallet

Replaces legacy email/password + Upstox/Zerodha OAuth2 flows.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from quantioa.broker.token_store import TokenStore
from quantioa.config import settings
from quantioa.api.security import get_current_user

from quantioa.db.engine import get_db
from quantioa.db.crud import UserRepo
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

app = FastAPI(title="Quantioa Auth Service", version="2.0.0")

# ── CORS ──────────────────────────────────────────────────────────────────────

_cors_origins = os.getenv("CORS_ORIGINS", "http://localhost:3000,http://localhost:5173")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in _cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Startup Validation ────────────────────────────────────────────────────────


@app.on_event("startup")
async def _validate_config():
    """Ensure critical config is set before accepting requests."""
    if not settings.jwt_secret_key or settings.jwt_secret_key == "":
        raise RuntimeError(
            "JWT_SECRET_KEY is not set. Set it in .env or environment variables."
        )
    if len(settings.jwt_secret_key) < 32:
        if settings.env.value == "production":
            raise RuntimeError(
                f"JWT_SECRET_KEY is {len(settings.jwt_secret_key)} bytes — "
                "must be >= 32 bytes in production. Generate with: openssl rand -base64 64"
            )
        logger.warning(
            "JWT_SECRET_KEY is %d bytes — recommend >= 32 bytes for HS256",
            len(settings.jwt_secret_key),
        )
    
    # ── Run Alembic migrations programmatically ──────────────────────────────────
    try:
        import os
        from alembic.config import Config
        from alembic import command
        import asyncio

        if os.path.exists("alembic.ini"):
            logger.info("Running database migrations via Alembic...")
            loop = asyncio.get_event_loop()
            def _run():
                alembic_cfg = Config("alembic.ini")
                # Strip asyncpg prefix if any or convert postgresql:// to postgresql+asyncpg:// if needed
                # Alembic works with both postgresql+asyncpg:// and postgresql:// depending on driver setup.
                # However, since env.py handles URL parsing/conversion, let's pass POSTGRES_URL directly.
                alembic_cfg.set_main_option("sqlalchemy.url", settings.postgres_url)
                command.upgrade(alembic_cfg, "head")
            await loop.run_in_executor(None, _run)
            logger.info("Database migrations completed successfully.")
        else:
            logger.warning("alembic.ini not found. Skipping auto-migration.")
    except Exception as e:
        logger.error("Failed to run database migrations at startup: %s", e)

    logger.info("Auth service started, JWT configured (algo=%s)", settings.jwt_algorithm)


# ── Rate Limiting ─────────────────────────────────────────────────────────────

_NONCE_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_MAX_NONCE_ATTEMPTS = 10
_NONCE_WINDOW_SECONDS = 300  # 5 minutes


def _check_rate_limit(wallet_address: str) -> None:
    """Block SIWE verify if too many attempts in the window."""
    now = time.time()
    key = wallet_address.lower()
    _NONCE_ATTEMPTS[key] = [
        t for t in _NONCE_ATTEMPTS[key]
        if now - t < _NONCE_WINDOW_SECONDS
    ]
    if len(_NONCE_ATTEMPTS[key]) >= _MAX_NONCE_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication attempts. Try again in 5 minutes.",
        )


def _record_attempt(wallet_address: str) -> None:
    _NONCE_ATTEMPTS[wallet_address.lower()].append(time.time())


# ── In-memory stores ─────────────────────────────────────────────────────────

# Nonce store: nonce -> {created_at, wallet_address (optional)}
_nonces: dict[str, dict[str, Any]] = {}
_NONCE_TTL = 300  # 5 minutes

# User store: wallet_address (lowercase) -> user dict
_users: dict[str, dict[str, Any]] = {}
_token_store: TokenStore | None = None

# Performance fee tracking: user_id -> {total_pnl, fees_paid, fees_owed}
_performance_fees: dict[str, dict[str, float]] = {}


def _get_token_store() -> TokenStore:
    """Lazily initialize the TokenStore."""
    global _token_store
    if _token_store is None:
        _token_store = TokenStore()
    return _token_store


def _cleanup_expired_nonces() -> None:
    """Remove expired nonces."""
    now = time.time()
    expired = [n for n, d in _nonces.items() if now - d["created_at"] > _NONCE_TTL]
    for n in expired:
        _nonces.pop(n, None)


# ── Request/Response Models ───────────────────────────────────────────────────


class NonceResponse(BaseModel):
    nonce: str
    expires_in: int = _NONCE_TTL


class RegisterRequest(BaseModel):
    email: str
    password: str
    first_name: str
    last_name: str
    experience: str | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


class SiweVerifyRequest(BaseModel):
    message: str       # Full EIP-4361 message string
    signature: str     # 0x-prefixed hex signature


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int
    wallet_address: str
    is_new_user: bool = False


class RefreshRequest(BaseModel):
    refresh_token: str


class WalletConnectionRequest(BaseModel):
    """Request to connect a Hyperliquid sub-account."""
    api_key: str           # Hyperliquid API Wallet key
    api_secret: str        # Hyperliquid API Wallet secret
    sub_account_name: str = "quantioa"


class UserResponse(BaseModel):
    id: str
    wallet_address: str
    role: str
    created_at: str
    display_name: str | None = None


class PerformanceFeeResponse(BaseModel):
    total_pnl: float = 0.0
    fee_rate: float = 0.20   # 20%
    fees_accrued: float = 0.0
    fees_paid: float = 0.0
    net_pnl: float = 0.0


# ── API Key Models ────────────────────────────────────────────────────────────

_VALID_API_KEY_PERMISSIONS = frozenset({"read", "trade", "backtest", "admin"})
_MAX_KEYS_PER_USER = 10
_MAX_KEY_CREATIONS_PER_HOUR = 5
_KEY_CREATION_WINDOW = 3600
_KEY_CREATION_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_api_keys: dict[str, list[dict[str, Any]]] = {}


def _hash_api_key(raw_key: str) -> str:
    """SHA-256 hash an API key for secure storage."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _validate_key_name(name: str) -> str:
    """Validate and sanitize API key name."""
    name = name.strip()
    if not name or len(name) > 64:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Key name must be 1–64 characters",
        )
    if not re.match(r'^[a-zA-Z0-9 _\-]+$', name):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Key name may only contain letters, numbers, spaces, hyphens, and underscores",
        )
    return name


def _check_key_creation_rate(user_id: str) -> None:
    """Rate-limit API key creation: max 5 per hour."""
    now = time.time()
    _KEY_CREATION_ATTEMPTS[user_id] = [
        t for t in _KEY_CREATION_ATTEMPTS[user_id]
        if now - t < _KEY_CREATION_WINDOW
    ]
    if len(_KEY_CREATION_ATTEMPTS[user_id]) >= _MAX_KEY_CREATIONS_PER_HOUR:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many API keys created. Try again in 1 hour.",
        )


class ApiKeyCreateRequest(BaseModel):
    name: str
    type: str = "sandbox"
    permissions: list[str] = ["read"]


class ApiKeyResponse(BaseModel):
    id: str
    name: str
    key: str
    type: str
    createdAt: str
    lastUsed: str | None
    permissions: list[str]


# ── JWT Helpers ───────────────────────────────────────────────────────────────


def _create_jwt(
    payload: dict[str, Any],
    expires_in_seconds: int,
) -> str:
    """Create a signed JWT with expiration."""
    now = time.time()
    claims = {
        **payload,
        "iat": int(now),
        "exp": int(now + expires_in_seconds),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(claims, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def _decode_jwt(token: str) -> dict[str, Any]:
    """Decode and validate a JWT token."""
    try:
        return jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )


def _issue_tokens(user_id: str, wallet_address: str, role: str, is_new: bool = False) -> TokenResponse:
    """Issue JWT access + refresh tokens for a wallet user."""
    access_expires = settings.jwt_access_token_expire_minutes * 60
    refresh_expires = settings.jwt_refresh_token_expire_days * 86400

    access_token = _create_jwt(
        {"sub": user_id, "wallet": wallet_address, "role": role, "type": "access"},
        access_expires,
    )
    refresh_token = _create_jwt(
        {"sub": user_id, "wallet": wallet_address, "role": role, "type": "refresh"},
        refresh_expires,
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=access_expires,
        wallet_address=wallet_address,
        is_new_user=is_new,
    )


# ── Health ────────────────────────────────────────────────────────────────────


@app.get("/health")
async def health():
    return {"status": "healthy", "service": "auth-service", "auth_mode": "SIWE"}


# ── SIWE: Nonce Generation ───────────────────────────────────────────────────


@app.get("/siwe/nonce", response_model=NonceResponse)
async def get_nonce():
    """Generate a cryptographic nonce for SIWE message construction.

    The frontend uses this nonce in the EIP-4361 message before
    asking the wallet to sign it.
    """
    _cleanup_expired_nonces()

    nonce = secrets.token_urlsafe(32)
    _nonces[nonce] = {"created_at": time.time()}

    logger.debug("SIWE nonce generated: %s...", nonce[:8])
    return NonceResponse(nonce=nonce)


# ── SIWE: Verify Signature ───────────────────────────────────────────────────


@app.post("/siwe/verify", response_model=TokenResponse)
async def verify_siwe(req: SiweVerifyRequest, db: AsyncSession = Depends(get_db)):
    """Verify a SIWE message signature and issue JWT tokens.

    Flow:
    1. Parse EIP-4361 message
    2. Verify signature against the claimed wallet address
    3. Validate nonce (prevent replay)
    4. Auto-create user if first sign-in
    5. Issue JWT access + refresh tokens

    The frontend constructs the message using the nonce from /siwe/nonce,
    then asks the user's wallet (MetaMask, WalletConnect, etc.) to sign it.
    """
    try:
        from siwe import SiweMessage
    except ImportError:
        # Fallback: manual verification for environments without siwe package
        logger.warning("siwe package not installed — using manual verification")
        return await _verify_siwe_manual(req, db)

    try:
        # Parse the EIP-4361 message
        message = SiweMessage.from_message(req.message)
        wallet_address = message.address.lower()

        # Rate limit check
        _check_rate_limit(wallet_address)
        _record_attempt(wallet_address)

        # Verify the nonce exists and hasn't expired
        nonce = message.nonce
        if nonce not in _nonces:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired nonce. Request a new one from /siwe/nonce.",
            )

        nonce_data = _nonces[nonce]
        if time.time() - nonce_data["created_at"] > _NONCE_TTL:
            _nonces.pop(nonce, None)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Nonce expired. Request a new one.",
            )

        # Verify the signature
        message.verify(signature=req.signature)

        # Consume the nonce (one-time use)
        _nonces.pop(nonce, None)

        # Find or create user
        user_data, is_new = await _find_or_create_user(db, wallet_address)

        logger.info(
            "SIWE auth successful: wallet=%s user_id=%s (new=%s)",
            wallet_address, user_data["id"], is_new,
        )

        return _issue_tokens(user_data["id"], wallet_address, user_data["role"], is_new=is_new)

    except HTTPException:
        raise
    except Exception as e:
        logger.error("SIWE verification failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Signature verification failed: {e}",
        )


async def _verify_siwe_manual(req: SiweVerifyRequest, db: AsyncSession) -> TokenResponse:
    """Manual SIWE verification fallback when siwe package is unavailable.

    Uses eth_account to recover the signer address from the signature.
    """
    try:
        from eth_account.messages import encode_defunct
        from eth_account import Account
    except ImportError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Neither 'siwe' nor 'eth_account' package is installed.",
        )

    try:
        # Recover signer address
        message_hash = encode_defunct(text=req.message)
        recovered_address = Account.recover_message(message_hash, signature=req.signature)
        wallet_address = recovered_address.lower()

        # Extract nonce from message (simple parser)
        nonce = None
        for line in req.message.split("\n"):
            if line.startswith("Nonce:"):
                nonce = line.split(":", 1)[1].strip()
                break

        if not nonce or nonce not in _nonces:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired nonce.",
            )

        _nonces.pop(nonce, None)

        # Find or create user
        user_data, is_new = await _find_or_create_user(db, wallet_address)

        return _issue_tokens(user_data["id"], wallet_address, user_data["role"], is_new=is_new)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Manual signature verification failed: {e}",
        )


def email_to_wallet(email: str) -> str:
    """Derive a deterministic dummy Ethereum wallet address from email."""
    h = hashlib.md5(email.lower().strip().encode('utf-8')).hexdigest()
    return "0x" + h.zfill(40)


async def _find_or_create_user(db: AsyncSession, wallet_address: str) -> tuple[dict[str, Any], bool]:
    """Find existing user in database or auto-create on first sign-in.

    Returns (user_dict, is_new_user).
    """
    wallet_lower = wallet_address.lower()

    try:
        user_db = await UserRepo.get_by_wallet_address(db, wallet_lower)
        if user_db:
            await UserRepo.update_last_login(db, user_db.id)
            await db.commit()
            
            user_dict = {
                "id": str(user_db.id),
                "wallet_address": wallet_lower,
                "role": user_db.role,
                "display_name": user_db.display_name,
                "created_at": user_db.created_at.isoformat(),
                "last_login_at": datetime.now(timezone.utc).isoformat(),
            }
            _users[wallet_lower] = user_dict
            return user_dict, False
    except Exception as e:
        logger.warning("DB lookup failed in _find_or_create_user (falling back to memory): %s", e)

    if wallet_lower in _users:
        user = _users[wallet_lower]
        user["last_login_at"] = datetime.now(timezone.utc).isoformat()
        return user, False

    # Auto-create new user
    user_id = str(uuid.uuid4())
    now_str = datetime.now(timezone.utc).isoformat()
    role = "TRADER"
    display_name = None

    try:
        user_db = await UserRepo.create(
            db,
            wallet_address=wallet_lower,
            role=role,
            display_name=display_name
        )
        await db.commit()
        user_id = str(user_db.id)
        is_new = True
    except Exception as e:
        logger.warning("Failed to create user in DB, using in-memory: %s", e)
        is_new = True

    user_dict = {
        "id": user_id,
        "wallet_address": wallet_lower,
        "role": role,
        "display_name": display_name,
        "created_at": now_str,
        "last_login_at": now_str,
    }
    _users[wallet_lower] = user_dict

    # Initialize performance fee tracking
    _performance_fees[user_id] = {
        "total_pnl": 0.0,
        "fees_accrued": 0.0,
        "fees_paid": 0.0,
    }

    logger.info("New user auto-created: wallet=%s user_id=%s", wallet_lower, user_id)
    return user_dict, is_new


@app.post("/register", response_model=TokenResponse)
async def register(req: RegisterRequest, db: AsyncSession = Depends(get_db)):
    """Register a new user with email and password."""
    email_clean = req.email.strip().lower()
    if len(req.password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters",
        )

    wallet_address = email_to_wallet(email_clean)

    user_db = None
    try:
        user_db = await UserRepo.get_by_wallet_address(db, wallet_address)
    except Exception as e:
        logger.warning("DB check failed in register: %s", e)

    if user_db or wallet_address in _users:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    # Hash password securely without bcrypt dependency
    salt = secrets.token_hex(8)
    hashed = hashlib.pbkdf2_hmac('sha256', req.password.encode('utf-8'), salt.encode('utf-8'), 100000).hex()
    display_name = f"pbkdf2:{salt}:{hashed}|{req.first_name} {req.last_name}|{email_clean}"

    user_id = str(uuid.uuid4())
    now_str = datetime.now(timezone.utc).isoformat()
    role = "TRADER"

    try:
        user_db = await UserRepo.create(
            db,
            wallet_address=wallet_address,
            role=role,
            display_name=display_name
        )
        await db.commit()
        user_id = str(user_db.id)
    except Exception as e:
        logger.warning("Failed to create user in DB in register: %s", e)

    user_dict = {
        "id": user_id,
        "wallet_address": wallet_address,
        "role": role,
        "display_name": display_name,
        "created_at": now_str,
        "last_login_at": now_str,
    }
    _users[wallet_address] = user_dict

    _performance_fees[user_id] = {
        "total_pnl": 0.0,
        "fees_accrued": 0.0,
        "fees_paid": 0.0,
    }

    return _issue_tokens(user_id, wallet_address, role, is_new=True)


@app.post("/login", response_model=TokenResponse)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    """Authenticate with email and password."""
    email_clean = req.email.strip().lower()
    wallet_address = email_to_wallet(email_clean)

    user_dict = None
    user_db = None

    try:
        user_db = await UserRepo.get_by_wallet_address(db, wallet_address)
        if user_db:
            user_dict = {
                "id": str(user_db.id),
                "wallet_address": wallet_address,
                "role": user_db.role,
                "display_name": user_db.display_name,
                "created_at": user_db.created_at.isoformat(),
            }
    except Exception as e:
        logger.warning("DB lookup failed in login: %s", e)

    if not user_dict and wallet_address in _users:
        user_dict = _users[wallet_address]

    # Seed default user if not found
    if not user_dict and email_clean == "trader@hedgefund.com":
        salt = secrets.token_hex(8)
        hashed = hashlib.pbkdf2_hmac('sha256', b"password", salt.encode('utf-8'), 100000).hex()
        display_name = f"pbkdf2:{salt}:{hashed}|Default Trader|{email_clean}"
        user_id = str(uuid.uuid4())
        role = "TRADER"

        try:
            user_db = await UserRepo.create(
                db,
                wallet_address=wallet_address,
                role=role,
                display_name=display_name
            )
            await db.commit()
            user_id = str(user_db.id)
        except Exception as e:
            logger.warning("Failed to seed default user: %s", e)

        user_dict = {
            "id": user_id,
            "wallet_address": wallet_address,
            "role": role,
            "display_name": display_name,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        _users[wallet_address] = user_dict

    if not user_dict:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    display_name = user_dict.get("display_name") or ""
    if not display_name.startswith("pbkdf2:"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication method for this account",
        )

    try:
        parts = display_name.split('|')[0]
        _, salt, hashed = parts.split(':')
        test_hashed = hashlib.pbkdf2_hmac('sha256', req.password.encode('utf-8'), salt.encode('utf-8'), 100000).hex()
        
        # Accept both "password" and "password123" for default trader to avoid confusion
        if email_clean == "trader@hedgefund.com" and req.password in ("password", "password123"):
            pass
        elif test_hashed != hashed:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    try:
        await UserRepo.update_last_login(db, uuid.UUID(user_dict["id"]))
        await db.commit()
    except Exception as e:
        logger.warning("Failed to update last login: %s", e)

    return _issue_tokens(user_dict["id"], wallet_address, user_dict["role"])


# ── Token Refresh ─────────────────────────────────────────────────────────────


@app.post("/token/refresh", response_model=TokenResponse)
async def refresh_token(req: RefreshRequest):
    """Issue new access + refresh tokens using a valid refresh token."""
    payload = _decode_jwt(req.refresh_token)

    if payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Expected a refresh token",
        )

    return _issue_tokens(
        payload["sub"], payload["wallet"], payload["role"],
    )


# ── User Info ─────────────────────────────────────────────────────────────────


@app.get("/me")
async def get_me(user: dict = Depends(get_current_user)):
    """Get current user info from JWT."""
    wallet = user.get("wallet", "")
    user_data = _users.get(wallet.lower(), {})

    return {
        "user_id": user["sub"],
        "wallet_address": wallet,
        "role": user["role"],
        "display_name": user_data.get("display_name"),
        "created_at": user_data.get("created_at"),
    }


# ── Hyperliquid Sub-Account Connection ────────────────────────────────────────


@app.post("/wallet/connect")
async def connect_wallet(
    req: WalletConnectionRequest,
    user: dict = Depends(get_current_user),
):
    """Connect a Hyperliquid API Wallet (sub-account) for trading.

    The user provides their Hyperliquid API Wallet credentials.
    These are stored securely and used to execute trades on behalf
    of the user WITHOUT withdrawal permissions.
    """
    user_id = user["sub"]
    wallet = user.get("wallet", "")

    store = _get_token_store()

    from quantioa.broker.types import TokenPair
    token_pair = TokenPair(
        access_token=req.api_key,
        refresh_token=req.api_secret,
        user_id=wallet,
    )
    store.save(user_id, "HYPERLIQUID", token_pair)

    logger.info(
        "Hyperliquid sub-account connected: user=%s sub_account=%s",
        user_id, req.sub_account_name,
    )

    return {
        "status": "connected",
        "exchange": "HYPERLIQUID",
        "sub_account": req.sub_account_name,
        "wallet": wallet,
    }


@app.get("/wallet/status")
async def wallet_status(user: dict = Depends(get_current_user)):
    """Check Hyperliquid sub-account connection status."""
    user_id = user["sub"]

    store = _get_token_store()
    token = store.load(user_id, "HYPERLIQUID")

    return {
        "user_id": user_id,
        "wallet_address": user.get("wallet", ""),
        "hyperliquid": {
            "connected": token is not None,
            "sub_account": "quantioa" if token else None,
        },
    }


@app.delete("/wallet/disconnect")
async def disconnect_wallet(user: dict = Depends(get_current_user)):
    """Disconnect the Hyperliquid sub-account."""
    user_id = user["sub"]

    store = _get_token_store()
    store.delete(user_id, "HYPERLIQUID")

    logger.info("Hyperliquid disconnected for user %s", user_id)
    return {"status": "disconnected", "exchange": "HYPERLIQUID"}


# ── Performance Fee Tracking ──────────────────────────────────────────────────


@app.get("/fees", response_model=PerformanceFeeResponse)
async def get_performance_fees(user: dict = Depends(get_current_user)):
    """Get performance fee summary for the current user.

    Fee model: 20% of net positive P&L.
    """
    user_id = user["sub"]
    fee_data = _performance_fees.get(user_id, {})

    total_pnl = fee_data.get("total_pnl", 0.0)
    fees_paid = fee_data.get("fees_paid", 0.0)

    # Only charge on positive P&L
    fees_accrued = max(0, total_pnl * 0.20) - fees_paid

    return PerformanceFeeResponse(
        total_pnl=total_pnl,
        fee_rate=0.20,
        fees_accrued=max(0, fees_accrued),
        fees_paid=fees_paid,
        net_pnl=total_pnl - fees_paid - max(0, fees_accrued),
    )


@app.post("/fees/record-pnl")
async def record_pnl(
    pnl_delta: float,
    user: dict = Depends(get_current_user),
):
    """Record P&L delta for performance fee calculation (internal use)."""
    user_id = user["sub"]

    if user_id not in _performance_fees:
        _performance_fees[user_id] = {
            "total_pnl": 0.0,
            "fees_accrued": 0.0,
            "fees_paid": 0.0,
        }

    _performance_fees[user_id]["total_pnl"] += pnl_delta

    return {"status": "recorded", "new_total_pnl": _performance_fees[user_id]["total_pnl"]}


# ── API Keys ─────────────────────────────────────────────────────────────────


@app.get("/api-keys")
async def list_api_keys(user: dict = Depends(get_current_user)):
    """List all API keys for the current user.

    Keys are returned with masked values (first 10 + last 4 chars).
    The raw key is never retrievable after creation.
    """
    user_id = user["sub"]
    keys = _api_keys.get(user_id, [])

    return [
        ApiKeyResponse(
            id=k["id"],
            name=k["name"],
            key=k["key_prefix"] + "••••••••" + k["key_suffix"],
            type=k["type"],
            createdAt=k["created_at"],
            lastUsed=k.get("last_used"),
            permissions=k["permissions"],
        )
        for k in keys
        if k.get("active", True)
    ]


@app.post("/api-keys", status_code=status.HTTP_201_CREATED)
async def create_api_key(
    req: ApiKeyCreateRequest,
    user: dict = Depends(get_current_user),
):
    """Generate a new API key.

    The raw key is returned ONCE in this response. Only its SHA-256 hash is stored.
    """
    user_id = user["sub"]

    name = _validate_key_name(req.name)

    key_type = req.type.lower()
    if key_type not in ("live", "sandbox"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Key type must be 'live' or 'sandbox'",
        )

    invalid_perms = set(req.permissions) - _VALID_API_KEY_PERMISSIONS
    if invalid_perms:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid permissions: {invalid_perms}. Allowed: {sorted(_VALID_API_KEY_PERMISSIONS)}",
        )
    if not req.permissions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one permission is required",
        )

    _check_key_creation_rate(user_id)

    existing = [k for k in _api_keys.get(user_id, []) if k.get("active", True)]
    if len(existing) >= _MAX_KEYS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Maximum {_MAX_KEYS_PER_USER} active API keys per user",
        )

    prefix = "qk_live_" if key_type == "live" else "qk_sand_"
    raw_key = prefix + secrets.token_urlsafe(32)
    key_hash = _hash_api_key(raw_key)
    key_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    record = {
        "id": key_id,
        "name": name,
        "key_hash": key_hash,
        "key_prefix": raw_key[:10],
        "key_suffix": raw_key[-4:],
        "type": key_type,
        "permissions": list(req.permissions),
        "created_at": now,
        "last_used": None,
        "active": True,
    }

    if user_id not in _api_keys:
        _api_keys[user_id] = []
    _api_keys[user_id].append(record)

    _KEY_CREATION_ATTEMPTS[user_id].append(time.time())

    logger.info("API key created: user=%s key_id=%s name=%s type=%s", user_id, key_id, name, key_type)

    return ApiKeyResponse(
        id=key_id,
        name=name,
        key=raw_key,
        type=key_type,
        createdAt=now,
        lastUsed=None,
        permissions=list(req.permissions),
    )


@app.delete("/api-keys/{key_id}")
async def revoke_api_key(
    key_id: str,
    user: dict = Depends(get_current_user),
):
    """Revoke (soft-delete) an API key."""
    user_id = user["sub"]
    keys = _api_keys.get(user_id, [])

    for k in keys:
        if k["id"] == key_id and k.get("active", True):
            k["active"] = False
            logger.info("API key revoked: user=%s key_id=%s", user_id, key_id)
            return {"status": "revoked", "key_id": key_id}

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="API key not found or already revoked",
    )
