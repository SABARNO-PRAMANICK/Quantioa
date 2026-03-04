"""
API Gateway — routes requests to internal microservices.

Handles:
- Request routing to downstream services via httpx proxy
- CORS configuration (env-configurable origins)
- Hop-by-hop header stripping (request + response)
- Request ID propagation for distributed tracing
- Graceful error handling (503/504) for unreachable services
- Health checks
"""

from __future__ import annotations

import os
import logging
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

logger = logging.getLogger(__name__)

# ─── Shared httpx client ──────────────────────────────────────────────────────

_http_client: httpx.AsyncClient | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage the httpx client lifecycle — create on startup, close on shutdown."""
    global _http_client
    _http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(
            connect=5.0,     # 5s to establish connection
            read=30.0,       # 30s to read response
            write=10.0,      # 10s to write request
            pool=5.0,        # 5s waiting for a connection from the pool
        ),
        limits=httpx.Limits(
            max_connections=100,
            max_keepalive_connections=20,
            keepalive_expiry=30,
        ),
        follow_redirects=False,
    )
    logger.info("Gateway httpx client initialized (pool=100, keepalive=20)")
    yield
    await _http_client.aclose()
    _http_client = None
    logger.info("Gateway httpx client closed")


app = FastAPI(
    title="Quantioa API Gateway",
    description="AI-Powered Real-Time Trading System",
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# ─── CORS ──────────────────────────────────────────────────────────────────────
# Production: set CORS_ORIGINS="https://app.quantioa.com,https://www.quantioa.com"
# Dev: defaults to localhost:3000

_cors_origins = os.getenv("CORS_ORIGINS", "http://localhost:3000,http://localhost:5173")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in _cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─── Service Registry ─────────────────────────────────────────────────────────
# In Docker, these resolve via container names.
# In local dev, override with environment variables.

SERVICE_URLS: dict[str, str] = {
    "auth": os.getenv("AUTH_SERVICE_URL", "http://localhost:8001"),
    "trading": os.getenv("TRADING_SERVICE_URL", "http://trading-engine:8000"),
    "data": os.getenv("DATA_SERVICE_URL", "http://data-service:8000"),
    "risk": os.getenv("RISK_SERVICE_URL", "http://risk-service:8000"),
    "ai": os.getenv("AI_SERVICE_URL", "http://ai-service:8000"),
    "analytics": os.getenv("ANALYTICS_SERVICE_URL", "http://analytics-service:8000"),
    "broker": os.getenv("BROKER_SERVICE_URL", "http://broker-service:8000"),
}


# ─── Health Check ──────────────────────────────────────────────────────────────


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "api-gateway"}


@app.get("/")
async def root():
    return {
        "name": "Quantioa API Gateway",
        "version": "0.1.0",
        "services": list(SERVICE_URLS.keys()),
    }


# ─── Kill Switch ───────────────────────────────────────────────────────────
# These endpoints MUST be declared before the catch-all proxy route below.

try:
    from quantioa.compliance.kill_switch import kill_switch as _kill_switch
    _kill_switch_available = True
except ImportError:
    _kill_switch_available = False
    logger.warning("Kill switch module not available — endpoints will return 503")


@app.get("/api/v1/trading/kill-switch/status")
async def kill_switch_status():
    """Return current kill switch state for dashboard display."""
    if not _kill_switch_available:
        return JSONResponse(
            status_code=503,
            content={"detail": "Kill switch module not loaded"},
        )
    return _kill_switch.status()


@app.post("/api/v1/trading/kill-switch")
async def toggle_kill_switch(request: Request):
    """Toggle the kill switch. Body: {action: 'halt'|'resume', reason?, user_id?}"""
    if not _kill_switch_available:
        return JSONResponse(
            status_code=503,
            content={"detail": "Kill switch module not loaded"},
        )

    body = await request.json()
    action = body.get("action")
    reason = body.get("reason", "Manual dashboard halt")
    user_id = body.get("user_id")

    if action == "halt":
        if user_id:
            _kill_switch.activate_user(user_id, reason=reason, activated_by="dashboard")
        else:
            _kill_switch.activate_global(reason=reason, activated_by="dashboard")
    elif action == "resume":
        if user_id:
            _kill_switch.deactivate_user(user_id)
        else:
            _kill_switch.deactivate_global()
    else:
        return JSONResponse(
            status_code=400,
            content={"detail": "action must be 'halt' or 'resume'"},
        )

    return _kill_switch.status()


# ─── Gateway Proxy ─────────────────────────────────────────────────────────────

# Headers that MUST NOT be forwarded between proxy hops (RFC 2616 §13.5.1)
_HOP_BY_HOP_REQUEST = frozenset({
    "host", "connection", "keep-alive", "transfer-encoding",
    "te", "trailer", "upgrade", "proxy-authorization", "proxy-authenticate",
})

_HOP_BY_HOP_RESPONSE = frozenset({
    "connection", "keep-alive", "transfer-encoding",
    "te", "trailer", "upgrade", "proxy-authenticate",
    "content-encoding", "content-length",
})


async def _proxy(request: Request, service: str, path: str) -> Response:
    """Forward any request to the appropriate downstream microservice."""
    if service not in SERVICE_URLS:
        return JSONResponse(
            status_code=404,
            content={"error": f"Unknown service: {service}"},
        )

    base_url = SERVICE_URLS[service]
    target_url = f"{base_url}/{path}"

    # Forward query params
    if request.url.query:
        target_url += f"?{request.url.query}"

    # Read the raw body
    body = await request.body()

    # Build headers — strip hop-by-hop, add request ID for tracing
    forward_headers = {}
    for key, value in request.headers.items():
        if key.lower() not in _HOP_BY_HOP_REQUEST:
            forward_headers[key] = value

    # Propagate or generate a request ID for distributed tracing
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    forward_headers["x-request-id"] = request_id

    try:
        resp = await _http_client.request(
            method=request.method,
            url=target_url,
            content=body,
            headers=forward_headers,
        )

        # Strip hop-by-hop headers from downstream response
        response_headers = {
            k: v for k, v in resp.headers.items()
            if k.lower() not in _HOP_BY_HOP_RESPONSE
        }
        response_headers["x-request-id"] = request_id

        return Response(
            content=resp.content,
            status_code=resp.status_code,
            headers=response_headers,
            media_type=resp.headers.get("content-type"),
        )
    except httpx.ConnectError:
        logger.error(
            "Cannot connect to %s at %s [request_id=%s]",
            service, base_url, request_id,
        )
        return JSONResponse(
            status_code=503,
            content={"error": f"Service '{service}' is unavailable"},
            headers={"x-request-id": request_id},
        )
    except httpx.TimeoutException:
        logger.error(
            "Timeout connecting to %s at %s [request_id=%s]",
            service, base_url, request_id,
        )
        return JSONResponse(
            status_code=504,
            content={"error": f"Service '{service}' timed out"},
            headers={"x-request-id": request_id},
        )


@app.api_route("/api/v1/{service}/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_all(service: str, path: str, request: Request):
    """Route all HTTP methods to the appropriate microservice."""
    return await _proxy(request, service, path)
