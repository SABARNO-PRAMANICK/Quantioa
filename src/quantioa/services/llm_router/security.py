"""
Internal token authentication for the LLM Router.

Validates LLM_ROUTER_INTERNAL_TOKEN on all /internal/ and admin endpoints.
"""

from __future__ import annotations

import os
import logging
from typing import Annotated

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

logger = logging.getLogger(__name__)

_bearer_scheme = HTTPBearer(auto_error=False)


def _get_internal_token() -> str:
    """Get the internal token from environment."""
    return os.environ.get("LLM_ROUTER_INTERNAL_TOKEN", "")


async def verify_internal_token(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Security(_bearer_scheme),
    ] = None,
) -> str:
    """Verify the internal Bearer token.

    Raises 401 if token is missing or invalid.
    Returns the token on success.
    """
    expected = _get_internal_token()

    # If no token is configured, allow all (dev mode)
    if not expected:
        return ""

    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing internal authorization token",
        )

    if credentials.credentials != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid internal authorization token",
        )

    return credentials.credentials
