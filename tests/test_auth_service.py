"""
Tests for the Auth Service — SIWE nonces, JWT, wallet connections, API keys.
"""

from __future__ import annotations

import time
import jwt
import pytest
import hashlib
from fastapi.testclient import TestClient

from quantioa.config import settings
from quantioa.services.auth.main import (
    _users,
    _api_keys,
    _nonces,
    _NONCE_ATTEMPTS,
    _KEY_CREATION_ATTEMPTS,
    _performance_fees,
    _create_jwt,
    _decode_jwt,
    _issue_tokens,
    _check_rate_limit,
    _record_attempt,
    app,
)

# Override JWT secret for tests
settings.jwt_secret_key = "test-secret-key-for-unit-tests"

client = TestClient(app)


# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def clear_all_stores():
    """Clear all global in-memory stores and rate-limiting registries."""
    _users.clear()
    _api_keys.clear()
    _nonces.clear()
    _NONCE_ATTEMPTS.clear()
    _KEY_CREATION_ATTEMPTS.clear()
    _performance_fees.clear()
    yield
    _users.clear()
    _api_keys.clear()
    _nonces.clear()
    _NONCE_ATTEMPTS.clear()
    _KEY_CREATION_ATTEMPTS.clear()
    _performance_fees.clear()


def _register_and_login(wallet_address: str = "0x1234567890123456789012345678901234567890"):
    """Helper: register wallet in mock store and issue tokens."""
    wallet_lower = wallet_address.lower()
    user_id = "user-123"
    _users[wallet_lower] = {
        "id": user_id,
        "wallet_address": wallet_lower,
        "role": "TRADER",
        "display_name": "Test User",
        "created_at": "2026-06-16T11:00:00Z",
        "last_login_at": "2026-06-16T11:00:00Z",
    }
    _performance_fees[user_id] = {
        "total_pnl": 0.0,
        "fees_accrued": 0.0,
        "fees_paid": 0.0,
    }
    tokens = _issue_tokens(user_id, wallet_lower, "TRADER")
    return {
        "access_token": tokens.access_token,
        "refresh_token": tokens.refresh_token,
        "expires_in": tokens.expires_in,
    }


# ── Health ────────────────────────────────────────────────────────────────────


def test_health():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "healthy"
    assert resp.json()["service"] == "auth-service"
    assert resp.json()["auth_mode"] == "SIWE"


# ── SIWE Nonce ────────────────────────────────────────────────────────────────


def test_get_nonce():
    resp = client.get("/siwe/nonce")
    assert resp.status_code == 200
    data = resp.json()
    assert "nonce" in data
    assert len(data["nonce"]) > 10
    assert data["expires_in"] == 300
    assert data["nonce"] in _nonces


# ── JWT Tokens ────────────────────────────────────────────────────────────────


def test_jwt_encode_decode():
    token = _create_jwt({"sub": "user-123", "wallet": "0x123", "role": "TRADER", "type": "access"}, expires_in_seconds=3600)
    payload = _decode_jwt(token)
    assert payload["sub"] == "user-123"
    assert payload["wallet"] == "0x123"
    assert payload["type"] == "access"
    assert "exp" in payload
    assert "iat" in payload
    assert "jti" in payload


def test_jwt_expired_token():
    token = _create_jwt({"sub": "user-123", "type": "access"}, expires_in_seconds=-1)
    with pytest.raises(Exception) as exc_info:
        _decode_jwt(token)
    assert exc_info.value.status_code == 401


def test_jwt_invalid_token():
    with pytest.raises(Exception) as exc_info:
        _decode_jwt("not.a.valid.jwt")
    assert exc_info.value.status_code == 401


def test_issue_tokens_returns_both():
    tokens = _issue_tokens("user-123", "0x123", "TRADER")
    assert tokens.access_token
    assert tokens.refresh_token
    assert tokens.expires_in > 0
    # Verify tokens are actually valid JWTs
    access_payload = jwt.decode(tokens.access_token, settings.jwt_secret_key, algorithms=["HS256"])
    assert access_payload["sub"] == "user-123"
    assert access_payload["type"] == "access"
    refresh_payload = jwt.decode(tokens.refresh_token, settings.jwt_secret_key, algorithms=["HS256"])
    assert refresh_payload["type"] == "refresh"


# ── Token Refresh ─────────────────────────────────────────────────────────────


def test_token_refresh():
    tokens = _register_and_login()
    resp = client.post("/token/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 200
    data = resp.json()
    assert data["access_token"] != tokens["access_token"]  # Should be new
    assert "refresh_token" in data


def test_token_refresh_with_access_token_fails():
    tokens = _register_and_login()
    resp = client.post("/token/refresh", json={"refresh_token": tokens["access_token"]})
    assert resp.status_code == 400
    assert "refresh token" in resp.json()["detail"]


# ── Protected Endpoints ──────────────────────────────────────────────────────


def test_me_endpoint():
    tokens = _register_and_login()
    resp = client.get("/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["wallet_address"] == "0x1234567890123456789012345678901234567890"
    assert data["role"] == "TRADER"


def test_me_without_token():
    resp = client.get("/me")
    assert resp.status_code == 422  # Missing header


def test_me_with_invalid_token():
    resp = client.get("/me", headers={"Authorization": "Bearer fake.jwt.token"})
    assert resp.status_code == 401


# ── Wallet Connections ────────────────────────────────────────────────────────


def test_wallet_connect_status_disconnect():
    tokens = _register_and_login()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    # Connect exchange
    resp = client.post(
        "/wallet/connect",
        json={"api_key": "somekey", "api_secret": "somesecret"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "connected"
    assert resp.json()["exchange"] == "HYPERLIQUID"

    # Status check
    status_resp = client.get("/wallet/status", headers=headers)
    assert status_resp.status_code == 200
    assert status_resp.json()["hyperliquid"]["connected"] is True

    # Disconnect
    disc_resp = client.delete("/wallet/disconnect", headers=headers)
    assert disc_resp.status_code == 200
    assert disc_resp.json()["status"] == "disconnected"

    # Status check after disconnect
    status_resp2 = client.get("/wallet/status", headers=headers)
    assert status_resp2.json()["hyperliquid"]["connected"] is False


# ── Rate Limiting ─────────────────────────────────────────────────────────────


def test_siwe_rate_limit():
    wallet = "0xlimit"
    # Make 10 failed SIWE login attempts
    for _ in range(10):
        _record_attempt(wallet)

    with pytest.raises(Exception) as exc_info:
        _check_rate_limit(wallet)
    assert exc_info.value.status_code == 429
    assert "Too many authentication attempts" in exc_info.value.detail


# ── CORS ──────────────────────────────────────────────────────────────────────


def test_cors_headers_present():
    resp = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"


# ── API Keys ─────────────────────────────────────────────────────────────────


def test_api_keys_list_empty():
    tokens = _register_and_login()
    resp = client.get("/api-keys", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert resp.status_code == 200
    assert resp.json() == []


def test_api_keys_create():
    tokens = _register_and_login()
    resp = client.post(
        "/api-keys",
        json={"name": "Test Key", "type": "sandbox", "permissions": ["read", "backtest"]},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "Test Key"
    assert data["type"] == "sandbox"
    assert data["key"].startswith("qk_sand_")
    assert len(data["key"]) > 20
    assert "read" in data["permissions"]
    assert "backtest" in data["permissions"]


def test_api_keys_list_after_create():
    tokens = _register_and_login()
    client.post(
        "/api-keys",
        json={"name": "My Key", "type": "live", "permissions": ["read"]},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    resp = client.get("/api-keys", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert resp.status_code == 200
    keys = resp.json()
    assert len(keys) == 1
    assert "••••••••" in keys[0]["key"]
    assert keys[0]["name"] == "My Key"


def test_api_keys_revoke():
    tokens = _register_and_login()
    create_resp = client.post(
        "/api-keys",
        json={"name": "Temp Key", "type": "sandbox", "permissions": ["read"]},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    key_id = create_resp.json()["id"]
    # Revoke
    resp = client.delete(f"/api-keys/{key_id}", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "revoked"
    # List should be empty after revoke
    list_resp = client.get("/api-keys", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert list_resp.json() == []


def test_api_keys_revoke_nonexistent():
    tokens = _register_and_login()
    resp = client.delete("/api-keys/fake-id", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert resp.status_code == 404


def test_api_keys_requires_auth():
    resp = client.get("/api-keys")
    assert resp.status_code == 422  # Missing Authorization header


def test_api_keys_invalid_name():
    tokens = _register_and_login()
    # Name with special characters
    resp = client.post(
        "/api-keys",
        json={"name": "<script>alert(1)</script>", "type": "sandbox", "permissions": ["read"]},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert resp.status_code == 400
    assert "letters, numbers" in resp.json()["detail"]


def test_api_keys_invalid_type():
    tokens = _register_and_login()
    resp = client.post(
        "/api-keys",
        json={"name": "Bad Type", "type": "evil", "permissions": ["read"]},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert resp.status_code == 400
    assert "must be 'live' or 'sandbox'" in resp.json()["detail"]


def test_api_keys_invalid_permissions():
    tokens = _register_and_login()
    resp = client.post(
        "/api-keys",
        json={"name": "Bad Perms", "type": "sandbox", "permissions": ["read", "drop_database"]},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert resp.status_code == 400
    assert "Invalid permissions" in resp.json()["detail"]


def test_api_keys_live_prefix():
    tokens = _register_and_login()
    resp = client.post(
        "/api-keys",
        json={"name": "Live Key", "type": "live", "permissions": ["trade"]},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert resp.status_code == 201
    assert resp.json()["key"].startswith("qk_live_")


def test_legacy_register_and_login():
    # 1. Register new user
    reg_data = {
        "email": "newtrader@hedgefund.com",
        "password": "strongpassword123",
        "first_name": "New",
        "last_name": "Trader",
        "experience": "pro"
    }
    resp = client.post("/register", json=reg_data)
    assert resp.status_code in (200, 201)
    data = resp.json()
    assert "access_token" in data
    assert "refresh_token" in data
    assert data["wallet_address"] == "0x" + hashlib.md5(b"newtrader@hedgefund.com").hexdigest().zfill(40)

    # 2. Login with registered user
    login_data = {
        "email": "newtrader@hedgefund.com",
        "password": "strongpassword123"
    }
    resp = client.post("/login", json=login_data)
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert "refresh_token" in data

    # 3. Test invalid password
    login_data["password"] = "wrongpassword"
    resp = client.post("/login", json=login_data)
    assert resp.status_code == 401
