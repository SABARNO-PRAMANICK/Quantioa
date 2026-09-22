"""
API Security — JWT authentication dependency for FastAPI routes.

Supports wallet-based JWT tokens from SIWE authentication.
"""

import jwt
from typing import Any
from fastapi import Header, HTTPException, status
from quantioa.config import settings


def decode_jwt(token: str) -> dict[str, Any]:
    """Decode and validate a JWT. Raises HTTPException on failure."""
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
    except jwt.InvalidTokenError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid token: {e}",
        )


async def get_current_user(
    authorization: str = Header(..., description="Bearer <JWT>"),
) -> dict[str, Any]:
    """FastAPI dependency — extract and validate JWT from Authorization header.

    Returns a dict with:
    - sub: user UUID
    - wallet: wallet address (0x...)
    - role: user role (TRADER, ADMIN)
    - type: token type (access)

    Usage in other services::

        @app.get("/protected")
        async def protected(user = Depends(get_current_user)):
            return {"user_id": user["sub"], "wallet": user["wallet"]}
    """
    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header must start with 'Bearer'",
        )

    token = authorization[7:]
    payload = decode_jwt(token)

    if payload.get("type") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Expected an access token, got refresh token",
        )

    return payload
