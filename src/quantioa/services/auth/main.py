"""
Auth Service — Authentication, JWT tokens, OAuth2 broker integration.

Handles:
- User registration and login (bcrypt password hashing)
- JWT access/refresh token management
- Upstox OAuth2 callback (code → token → store)
- Zerodha OAuth2 callback (request_token → access_token → store)
- Token refresh and validation
- JWT-protected dependency injection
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

import bcrypt
import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr
from sqlalchemy.ext.asyncio import AsyncSession

from quantioa.broker.token_store import TokenStore
from quantioa.config import settings
from quantioa.db.engine import get_db
from quantioa.db.crud import UserRepo, BrokerAccountRepo
from quantioa.api.security import get_current_user

logger = logging.getLogger(__name__)

app = FastAPI(title="Quantioa Auth Service", version="0.1.0")

# ── CORS ──────────────────────────────────────────────────────────────────────
# Production: set CORS_ORIGINS="https://app.quantioa.com"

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
    logger.info("Auth service started, JWT configured (algo=%s)", settings.jwt_algorithm)


# ── Rate Limiting (login brute-force protection) ──────────────────────────────

_LOGIN_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_MAX_LOGIN_ATTEMPTS = 5
_LOGIN_WINDOW_SECONDS = 900  # 15 minutes


def _check_rate_limit(email: str) -> None:
    """Block login if too many failed attempts in the window."""
    now = time.time()
    # Prune old entries
    _LOGIN_ATTEMPTS[email] = [
        t for t in _LOGIN_ATTEMPTS[email]
        if now - t < _LOGIN_WINDOW_SECONDS
    ]
    if len(_LOGIN_ATTEMPTS[email]) >= _MAX_LOGIN_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Try again in 15 minutes.",
        )


def _record_failed_attempt(email: str) -> None:
    _LOGIN_ATTEMPTS[email].append(time.time())


def _clear_attempts(email: str) -> None:
    _LOGIN_ATTEMPTS.pop(email, None)


# ── Redirect Validation ──────────────────────────────────────────────────────

_ALLOWED_REDIRECT_PREFIXES = ("/dashboard",)


def _validate_redirect_path(return_to: str) -> str:
    """Validate and sanitize the redirect path to prevent open redirect attacks.

    Only allows paths starting with /dashboard. Strips any protocol://host prefix.
    """
    # Strip leading/trailing whitespace
    return_to = return_to.strip()

    # Block any absolute URLs (protocol://...) or protocol-relative (//...)
    if "://" in return_to or return_to.startswith("//"):
        logger.warning("Blocked suspicious redirect: %s", return_to[:100])
        return "/dashboard/settings"

    # Must start with an allowed prefix
    if not any(return_to.startswith(prefix) for prefix in _ALLOWED_REDIRECT_PREFIXES):
        return "/dashboard/settings"

    return return_to

# ── In-memory fallback store (used when PostgreSQL is unavailable) ────────────
# Format: {email: {id, email, password_hash, role, full_name, created_at}}
_users: dict[str, dict[str, Any]] = {}
_token_store: TokenStore | None = None
_session_factory = None  # Lazily resolved


def _get_db_session():
    """Return a DB session factory, or None if unavailable.

    Caches the factory after first successful import to avoid
    re-importing on every request.
    """
    global _session_factory
    if _session_factory is not None:
        return _session_factory
    try:
        from quantioa.db.engine import get_session_factory
        _session_factory = get_session_factory()
        return _session_factory
    except Exception:
        return None


def _get_token_store() -> TokenStore:
    """Lazily initialize the TokenStore (avoids startup Redis errors in tests)."""
    global _token_store
    if _token_store is None:
        _token_store = TokenStore()
    return _token_store


# ── Request/Response Models ───────────────────────────────────────────────────


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str  # min 8 chars enforced below
    first_name: str
    last_name: str
    experience: str | None = None


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int  # seconds


class RefreshRequest(BaseModel):
    refresh_token: str


class BrokerCredentialsRequest(BaseModel):
    api_key: str
    api_secret: str
    redirect_uri: str


class UserResponse(BaseModel):
    id: str
    email: str
    role: str
    created_at: str


# ── API Key Models ────────────────────────────────────────────────────────────

_VALID_API_KEY_PERMISSIONS = frozenset({"read", "trade", "backtest", "admin"})
_MAX_KEYS_PER_USER = 10
_MAX_KEY_CREATIONS_PER_HOUR = 5
_KEY_CREATION_WINDOW = 3600  # 1 hour
_KEY_CREATION_ATTEMPTS: dict[str, list[float]] = defaultdict(list)

# In-memory API key storage: user_id → list of key records
# Each record: {id, name, key_hash, key_prefix, key_suffix, type, permissions, created_at, last_used, active}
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
    type: str = "sandbox"  # "live" or "sandbox"
    permissions: list[str] = ["read"]


class ApiKeyResponse(BaseModel):
    id: str
    name: str
    key: str  # masked for list, full for create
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


def _issue_tokens(user_id: str, email: str, role: str) -> TokenResponse:
    """Issue JWT access + refresh tokens for a user."""
    access_expires = settings.jwt_access_token_expire_minutes * 60
    refresh_expires = settings.jwt_refresh_token_expire_days * 86400

    access_token = _create_jwt(
        {"sub": user_id, "email": email, "role": role, "type": "access"},
        access_expires,
    )
    refresh_token = _create_jwt(
        {"sub": user_id, "email": email, "role": role, "type": "refresh"},
        refresh_expires,
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=access_expires,
    )




# ── Health ────────────────────────────────────────────────────────────────────


@app.get("/health")
async def health():
    return {"status": "healthy", "service": "auth-service"}


# ── Registration ──────────────────────────────────────────────────────────────


@app.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(req: RegisterRequest):
    """Register a new user with email + password.

    Passwords are hashed with bcrypt before storage.
    Tries PostgreSQL first; falls back to in-memory if DB is unavailable.
    """
    if len(req.password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters",
        )

    password_hash = bcrypt.hashpw(
        req.password.encode("utf-8"),
        bcrypt.gensalt(),
    ).decode("utf-8")

    full_name = f"{req.first_name} {req.last_name}".strip()

    # Try database first
    factory = _get_db_session()
    if factory is not None:
        try:
            async with factory() as db:
                existing_user = await UserRepo.get_by_email(db, req.email)
                if existing_user:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Email already registered",
                    )
                user = await UserRepo.create(
                    db,
                    email=req.email,
                    password_hash=password_hash,
                    full_name=full_name,
                )
                await db.commit()
                logger.info("User registered (DB): %s (id=%s)", req.email, user.id)
                return UserResponse(
                    id=str(user.id),
                    email=user.email,
                    role=user.role,
                    created_at=user.created_at.isoformat(),
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("DB connection failed, falling back to in-memory: %s", e)

    # Fallback: in-memory
    if req.email in _users:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    user_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    _users[req.email] = {
        "id": user_id,
        "email": req.email,
        "password_hash": password_hash,
        "role": "FREE_TRADER",
        "full_name": full_name,
        "created_at": now,
    }

    logger.info("User registered (in-memory): %s (id=%s)", req.email, user_id)

    return UserResponse(
        id=user_id,
        email=req.email,
        role="FREE_TRADER",
        created_at=now,
    )


# ── Login ─────────────────────────────────────────────────────────────────────


@app.post("/login", response_model=TokenResponse)
async def login(req: LoginRequest):
    """Authenticate with email + password, receive JWT tokens.

    Rate-limited: max 5 attempts per email per 15-minute window.
    Tries PostgreSQL first; falls back to in-memory if DB is unavailable.
    """
    _check_rate_limit(req.email)

    # Try database first
    factory = _get_db_session()
    if factory is not None:
        try:
            async with factory() as db:
                user = await UserRepo.get_by_email(db, req.email)
                if user is None:
                    _record_failed_attempt(req.email)
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Invalid email or password",
                    )
                if not bcrypt.checkpw(
                    req.password.encode("utf-8"),
                    user.password_hash.encode("utf-8"),
                ):
                    _record_failed_attempt(req.email)
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Invalid email or password",
                    )
                _clear_attempts(req.email)
                await UserRepo.update_last_login(db, user.id)
                await db.commit()
                logger.info("User logged in (DB): %s", req.email)
                return _issue_tokens(str(user.id), user.email, user.role)
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("DB connection failed, falling back to in-memory: %s", e)

    # Fallback: in-memory
    user_dict = _users.get(req.email)
    if user_dict is None:
        _record_failed_attempt(req.email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not bcrypt.checkpw(
        req.password.encode("utf-8"),
        user_dict["password_hash"].encode("utf-8"),
    ):
        _record_failed_attempt(req.email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    _clear_attempts(req.email)
    logger.info("User logged in (in-memory): %s", req.email)

    return _issue_tokens(user_dict["id"], user_dict["email"], user_dict["role"])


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

    return _issue_tokens(payload["sub"], payload["email"], payload["role"])


# ── Token Introspection ──────────────────────────────────────────────────────


@app.get("/me")
async def get_me(user: dict = Depends(get_current_user)):
    """Get current user info from JWT."""
    full_name = None

    # Try DB lookup
    factory = _get_db_session()
    if factory is not None:
        try:
            async with factory() as db:
                user_db = await UserRepo.get_by_id(db, uuid.UUID(user["sub"]))
                if user_db:
                    full_name = user_db.full_name
        except Exception:
            pass

    # Fallback to in-memory
    if full_name is None:
        for u in _users.values():
            if u["id"] == user["sub"]:
                full_name = u.get("full_name")
                break

    return {
        "user_id": user["sub"],
        "email": user["email"],
        "role": user["role"],
        "full_name": full_name,
    }


# ── Upstox OAuth2 ────────────────────────────────────────────────────────────


@app.post("/broker/{broker_type}/credentials")
async def save_broker_credentials(
    broker_type: str,
    req: BrokerCredentialsRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save user-supplied broker API credentials."""
    broker_upper = broker_type.upper()
    if broker_upper not in ("UPSTOX", "ZERODHA"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown broker type: {broker_type}",
        )
    
    await BrokerAccountRepo.upsert(
        db,
        user_id=uuid.UUID(user["sub"]),
        broker_type=broker_upper,
        api_key=req.api_key,
        api_secret=req.api_secret,
        redirect_uri=req.redirect_uri,
    )
    await db.commit()
    logger.info("Credentials saved for user=%s broker=%s", user["sub"], broker_upper)
    return {"status": "success"}


@app.get("/oauth/upstox/authorize")
async def upstox_authorize(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    return_to: str = Query("/dashboard/settings"),
):
    """Generate Upstox OAuth2 authorization URL.

    The user must be logged in (JWT required) so we can associate
    the broker tokens with their account.
    """
    from quantioa.broker.upstox_auth import UpstoxOAuth2
    import base64
    import json

    user_id = uuid.UUID(user["sub"])
    acct = await BrokerAccountRepo.get_by_user_and_broker(db, user_id, "UPSTOX")
    
    if not acct or not acct.api_key or not acct.redirect_uri:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upstox API credentials not configured. Please save credentials first.",
        )

    auth = UpstoxOAuth2(
        client_id=acct.api_key,
        client_secret=acct.api_secret,
        redirect_uri=acct.redirect_uri
    )
    state_dict = {"sub": user["sub"], "return_to": return_to}
    state_b64 = base64.urlsafe_b64encode(json.dumps(state_dict).encode("utf-8")).decode("utf-8")
    
    # Use user_id as state for CSRF protection + user association
    url = auth.get_authorization_url(state=state_b64)

    return {"authorization_url": url, "state": state_b64}


@app.get("/oauth/upstox/callback")
async def upstox_callback(
    code: str = Query(..., description="Authorization code from Upstox"),
    state: str = Query("", description="User ID passed as state parameter"),
    db: AsyncSession = Depends(get_db),
):
    """Handle Upstox OAuth2 callback.

    Exchanges the authorization code for tokens and persists them
    via TokenStore (Redis + file backup).
    """
    from quantioa.broker.upstox_auth import UpstoxOAuth2, UpstoxAuthError
    import base64
    import json

    # Decode state
    state_data = {"sub": "default", "return_to": "/dashboard/settings"}
    if state:
        try:
            # Try JSON + base64 first
            # Add padding if missing
            padded_state = state + '=' * (-len(state) % 4)
            decoded_bytes = base64.urlsafe_b64decode(padded_state.encode("utf-8"))
            parsed = json.loads(decoded_bytes.decode("utf-8"))
            if isinstance(parsed, dict):
                state_data["sub"] = parsed.get("sub", state_data["sub"])
                state_data["return_to"] = parsed.get("return_to", state_data["return_to"])
        except Exception:
            # Fallback to plain user ID for backwards compatibility
            state_data["sub"] = state
            
    # Fetch credentials from DB to initialize Auth
    try:
        user_uuid = uuid.UUID(state_data["sub"]) if state_data["sub"] != "default" else None
    except ValueError:
        user_uuid = None

    client_id = None
    client_secret = None
    redirect_uri = None

    if user_uuid:
        acct = await BrokerAccountRepo.get_by_user_and_broker(db, user_uuid, "UPSTOX")
        if acct:
            client_id = acct.api_key
            client_secret = acct.api_secret
            redirect_uri = acct.redirect_uri

    auth = UpstoxOAuth2(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri
    )
    try:
        token_pair = await auth.exchange_code(code)

        # Use the sub or fall back to the Upstox user_id
        user_id = state_data["sub"] if state_data["sub"] != "default" else (token_pair.user_id or "default")

        store = _get_token_store()
        store.save(user_id, "UPSTOX", token_pair)

        # Persist to PostgreSQL for durability
        try:
            from quantioa.db.engine import get_session_factory
            factory = get_session_factory()
            async with factory() as db:
                expires_dt = None
                if token_pair.expires_at and token_pair.expires_at > 0:
                    expires_dt = datetime.fromtimestamp(token_pair.expires_at, tz=timezone.utc)
                await BrokerAccountRepo.upsert(
                    db,
                    user_id=uuid.UUID(user_id),
                    broker_type="UPSTOX",
                    broker_user_id=token_pair.user_id or "",
                    api_key=client_id or "",
                    api_secret=client_secret or "",
                    redirect_uri=redirect_uri or "",
                    access_token=token_pair.access_token,
                    refresh_token=token_pair.refresh_token or "",
                    token_expires_at=expires_dt,
                    exchanges=token_pair.exchanges or [],
                )
                await db.commit()
                logger.info("Upstox tokens persisted to PostgreSQL for user=%s", user_id)
        except Exception as db_err:
            logger.warning("Could not persist Upstox tokens to DB (non-fatal): %s", db_err, exc_info=True)

        logger.info(
            "Upstox OAuth complete: user=%s, upstox_user=%s, exchanges=%s",
            user_id,
            token_pair.user_id,
            token_pair.exchanges,
        )

        return RedirectResponse(
            url=f"{settings.frontend_url}{_validate_redirect_path(state_data['return_to'])}?broker=upstox&status=success",
            status_code=307
        )

    except UpstoxAuthError as e:
        logger.error("Upstox OAuth failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Upstox authentication failed: {e}",
        )
    finally:
        await auth.close()


# ── Zerodha OAuth2 ───────────────────────────────────────────────────────────


@app.get("/oauth/zerodha/authorize")
async def zerodha_authorize(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    return_to: str = Query("/dashboard/settings"),
):
    """Generate Zerodha login URL."""
    from quantioa.broker.zerodha_auth import ZerodhaOAuth2
    import base64
    import json

    user_id = uuid.UUID(user["sub"])
    acct = await BrokerAccountRepo.get_by_user_and_broker(db, user_id, "ZERODHA")

    if not acct or not acct.api_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Zerodha API credentials not configured. Please save credentials first.",
        )

    auth = ZerodhaOAuth2(
        api_key=acct.api_key,
        api_secret=acct.api_secret
    )
    url = auth.get_authorization_url()
    
    state_dict = {"sub": user["sub"], "return_to": return_to}
    state_b64 = base64.urlsafe_b64encode(json.dumps(state_dict).encode("utf-8")).decode("utf-8")

    return {"authorization_url": url, "state": state_b64}


@app.get("/oauth/zerodha/callback")
async def zerodha_callback(
    request_token: str = Query(..., description="Request token from Zerodha callback"),
    state: str = Query("", description="User ID"),
    db: AsyncSession = Depends(get_db),
):
    """Handle Zerodha OAuth2 callback.

    Exchanges the request_token for an access_token using
    SHA-256 checksum authentication.
    """
    from quantioa.broker.zerodha_auth import ZerodhaAuthError, ZerodhaOAuth2
    import base64
    import json

    # Decode state
    state_data = {"sub": "default", "return_to": "/dashboard/settings"}
    if state:
        try:
            padded_state = state + '=' * (-len(state) % 4)
            decoded_bytes = base64.urlsafe_b64decode(padded_state.encode("utf-8"))
            parsed = json.loads(decoded_bytes.decode("utf-8"))
            if isinstance(parsed, dict):
                state_data["sub"] = parsed.get("sub", state_data["sub"])
                state_data["return_to"] = parsed.get("return_to", state_data["return_to"])
        except Exception:
            state_data["sub"] = state

    # Fetch credentials from DB to initialize Auth
    try:
        user_uuid = uuid.UUID(state_data["sub"]) if state_data["sub"] != "default" else None
    except ValueError:
        user_uuid = None

    api_key = None
    api_secret = None

    if user_uuid:
        acct = await BrokerAccountRepo.get_by_user_and_broker(db, user_uuid, "ZERODHA")
        if acct:
            api_key = acct.api_key
            api_secret = acct.api_secret

    auth = ZerodhaOAuth2(
        api_key=api_key,
        api_secret=api_secret
    )
    try:
        token_pair = await auth.exchange_token(request_token)

        user_id = state_data["sub"] if state_data["sub"] != "default" else (token_pair.user_id or "default")

        store = _get_token_store()
        store.save(user_id, "ZERODHA", token_pair)

        # Persist to PostgreSQL for durability
        try:
            from quantioa.db.engine import get_session_factory
            factory = get_session_factory()
            async with factory() as db:
                expires_dt = None
                if token_pair.expires_at and token_pair.expires_at > 0:
                    expires_dt = datetime.fromtimestamp(token_pair.expires_at, tz=timezone.utc)
                await BrokerAccountRepo.upsert(
                    db,
                    user_id=uuid.UUID(user_id),
                    broker_type="ZERODHA",
                    broker_user_id=token_pair.user_id or "",
                    api_key=api_key or "",
                    api_secret=api_secret or "",
                    access_token=token_pair.access_token,
                    refresh_token=token_pair.refresh_token or "",
                    token_expires_at=expires_dt,
                    exchanges=token_pair.exchanges or [],
                )
                await db.commit()
                logger.info("Zerodha tokens persisted to PostgreSQL for user=%s", user_id)
        except Exception as db_err:
            logger.warning("Could not persist Zerodha tokens to DB (non-fatal): %s", db_err, exc_info=True)

        logger.info(
            "Zerodha OAuth complete: user=%s, zerodha_user=%s",
            user_id,
            token_pair.user_id,
        )

        return RedirectResponse(
            url=f"{settings.frontend_url}{_validate_redirect_path(state_data['return_to'])}?broker=zerodha&status=success",
            status_code=307
        )

    except ZerodhaAuthError as e:
        logger.error("Zerodha OAuth failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Zerodha authentication failed: {e}",
        )
    finally:
        await auth.close()


# ── Broker Token Status ──────────────────────────────────────────────────────


@app.get("/broker/status")
async def broker_token_status(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Check which broker accounts are linked for the current user.
    
    Queries PostgreSQL for durable broker connection state.
    """
    user_id = user["sub"]
    accounts = await BrokerAccountRepo.list_by_user(db, user_id)

    result = {
        "user_id": user_id,
        "upstox": {"connected": False},
        "zerodha": {"connected": False},
    }

    for acct in accounts:
        key = acct.broker_type.lower()
        if key in result:
            is_expired = None
            if acct.token_expires_at:
                try:
                    is_expired = acct.token_expires_at < datetime.now(timezone.utc)
                except Exception:
                    is_expired = None
            result[key] = {
                "connected": acct.is_active and bool(acct.access_token),
                "broker_user_id": acct.broker_user_id or "",
                "exchanges": acct.exchanges or [],
                "connected_at": acct.connected_at.isoformat() if acct.connected_at else None,
                "expired": is_expired,
                "expires_at": acct.token_expires_at.isoformat() if acct.token_expires_at else None
            }

    return result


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

    # Validate name
    name = _validate_key_name(req.name)

    # Validate type
    key_type = req.type.lower()
    if key_type not in ("live", "sandbox"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Key type must be 'live' or 'sandbox'",
        )

    # Validate permissions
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

    # Check rate limit
    _check_key_creation_rate(user_id)

    # Check max keys
    existing = [k for k in _api_keys.get(user_id, []) if k.get("active", True)]
    if len(existing) >= _MAX_KEYS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Maximum {_MAX_KEYS_PER_USER} active API keys per user",
        )

    # Generate key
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

    # Record rate limit
    _KEY_CREATION_ATTEMPTS[user_id].append(time.time())

    logger.info("API key created: user=%s key_id=%s name=%s type=%s", user_id, key_id, name, key_type)

    return ApiKeyResponse(
        id=key_id,
        name=name,
        key=raw_key,  # Full key returned ONCE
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


@app.delete("/broker/{broker_type}/disconnect")
async def disconnect_broker(
    broker_type: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Disconnect a broker account for the current user.
    
    Sets is_active=False and clears tokens from both Postgres and TokenStore.
    """
    user_id = user["sub"]
    broker_upper = broker_type.upper()

    if broker_upper not in ("UPSTOX", "ZERODHA"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown broker type: {broker_type}",
        )

    await BrokerAccountRepo.disconnect(db, user_id, broker_upper)
    await db.commit()

    # Also clear from in-memory TokenStore
    try:
        store = _get_token_store()
        store.delete(user_id, broker_upper)
    except Exception:
        pass

    logger.info("Broker %s disconnected for user %s", broker_upper, user_id)
    return {"status": "disconnected", "broker": broker_upper}

