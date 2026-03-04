import jwt
from typing import Any
from fastapi import Header, HTTPException, status, Depends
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

    Usage in other services::

        @app.get("/protected")
        async def protected(user = Depends(get_current_user)):
            return {"user_id": user["sub"]}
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
