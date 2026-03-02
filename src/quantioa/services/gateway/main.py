"""
API Gateway — routes requests to internal microservices.

Handles:
- Request routing to downstream services via httpx proxy
- Rate limiting (per-user, per-tier)
- CORS configuration
- Request/response logging
- Health checks
"""

from __future__ import annotations

import os
import logging

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Quantioa API Gateway",
    description="AI-Powered Real-Time Trading System",
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# ─── CORS ──────────────────────────────────────────────────────────────────────

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:5173"],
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

# ─── Shared httpx client ──────────────────────────────────────────────────────

_http_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(timeout=30.0)
    return _http_client


@app.on_event("shutdown")
async def _shutdown_client():
    global _http_client
    if _http_client is not None:
        await _http_client.aclose()
        _http_client = None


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


# ─── Gateway Proxy ─────────────────────────────────────────────────────────────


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

    # Build headers, skip hop-by-hop headers
    forward_headers = {}
    skip_headers = {"host", "connection", "keep-alive", "transfer-encoding"}
    for key, value in request.headers.items():
        if key.lower() not in skip_headers:
            forward_headers[key] = value

    client = _get_client()

    try:
        resp = await client.request(
            method=request.method,
            url=target_url,
            content=body,
            headers=forward_headers,
        )

        # Build response, forwarding status code and body
        return Response(
            content=resp.content,
            status_code=resp.status_code,
            headers=dict(resp.headers),
            media_type=resp.headers.get("content-type"),
        )
    except httpx.ConnectError:
        logger.error("Cannot connect to %s service at %s", service, base_url)
        return JSONResponse(
            status_code=503,
            content={"error": f"Service '{service}' is unavailable. Is it running?"},
        )
    except httpx.TimeoutException:
        logger.error("Timeout connecting to %s service at %s", service, base_url)
        return JSONResponse(
            status_code=504,
            content={"error": f"Service '{service}' timed out"},
        )


@app.api_route("/api/v1/{service}/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_all(service: str, path: str, request: Request):
    """Route all HTTP methods to the appropriate microservice."""
    return await _proxy(request, service, path)
