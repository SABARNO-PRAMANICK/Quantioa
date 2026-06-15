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

import asyncio
import json
import os
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx
import jwt
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from quantioa.config import settings

logger = logging.getLogger(__name__)

# ─── Shared httpx client ──────────────────────────────────────────────────────

_http_client: httpx.AsyncClient | None = None

# ─── WebSocket state ──────────────────────────────────────────────────────────

_ws_clients: set[WebSocket] = set()
_ws_lock = asyncio.Lock()  # Protects _ws_clients from concurrent mutation
_latest_prices: dict[str, float] = {}  # symbol → latest price
_broadcast_task: asyncio.Task | None = None
_kafka_task: asyncio.Task | None = None

# Maximum connected WebSocket clients (prevent memory exhaustion)
_MAX_WS_CLIENTS = 500


async def _kafka_consumer_loop():
    """Background task: consume Kafka ticks into the latest-prices buffer.

    Reconnects with exponential backoff if Kafka is unreachable.
    """
    backoff = 1.0  # seconds, doubles on each failure (max 60s)

    while True:
        try:
            from aiokafka import AIOKafkaConsumer
            consumer = AIOKafkaConsumer(
                "market.ticks",
                bootstrap_servers=settings.kafka_bootstrap_servers,
                value_deserializer=lambda m: json.loads(m.decode()),
                auto_offset_reset="latest",
                group_id="gateway-ws-broadcast",
            )
            await consumer.start()
            logger.info("Gateway Kafka consumer started for WS broadcast")
            backoff = 1.0  # reset on success
            try:
                async for msg in consumer:
                    data = msg.value or {}
                    symbol = data.get("symbol", "")
                    ltp = data.get("ltp") or data.get("close", 0)
                    if symbol and ltp:
                        _latest_prices[symbol] = float(ltp)
            finally:
                await consumer.stop()
        except asyncio.CancelledError:
            logger.info("Gateway Kafka consumer cancelled")
            return
        except ImportError:
            logger.warning("aiokafka not installed — WS will send empty snapshots")
            return
        except Exception as e:
            logger.warning(
                "Gateway Kafka consumer failed (retrying in %.0fs): %s", backoff, e
            )
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)


async def _broadcast_loop():
    """Broadcast enriched snapshots to all connected WebSocket clients every 500ms.

    Uses a lock to safely snapshot the client set before iterating,
    preventing RuntimeError from set mutation during iteration.
    """
    while True:
        try:
            await asyncio.sleep(0.25)

            async with _ws_lock:
                if not _ws_clients:
                    continue
                clients = list(_ws_clients)  # snapshot under lock

            snapshot = {
                "type": "dashboard_update",
                "timestamp": time.time(),
                "prices": dict(_latest_prices),
                "activeSymbols": len(_latest_prices),
            }
            payload = json.dumps(snapshot)

            disconnected = []
            for ws in clients:
                try:
                    await ws.send_text(payload)
                except Exception:
                    disconnected.append(ws)

            if disconnected:
                async with _ws_lock:
                    for ws in disconnected:
                        _ws_clients.discard(ws)

        except asyncio.CancelledError:
            logger.info("Gateway broadcast loop cancelled")
            return
        except Exception as e:
            logger.error("Broadcast loop error (continuing): %s", e, exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage the httpx client lifecycle — create on startup, close on shutdown."""
    global _http_client, _broadcast_task, _kafka_task
    _http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(
            connect=5.0,
            read=30.0,
            write=10.0,
            pool=5.0,
        ),
        limits=httpx.Limits(
            max_connections=100,
            max_keepalive_connections=20,
            keepalive_expiry=30,
        ),
        follow_redirects=False,
    )
    logger.info("Gateway httpx client initialized (pool=100, keepalive=20)")

    # Start WebSocket broadcast infrastructure
    _broadcast_task = asyncio.create_task(_broadcast_loop())
    _kafka_task = asyncio.create_task(_kafka_consumer_loop())
    logger.info("Gateway WebSocket broadcast & Kafka consumer tasks started")

    yield

    # Cleanup
    if _broadcast_task:
        _broadcast_task.cancel()
    if _kafka_task:
        _kafka_task.cancel()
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
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Accept"],
)


# ─── Security Headers Middleware ──────────────────────────────────────────────


from starlette.middleware.base import BaseHTTPMiddleware


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add security headers to all responses to mitigate common web attacks."""

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "0"  # Modern browsers: disabled, rely on CSP
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        # HSTS: only in production (requires HTTPS)
        if os.getenv("ENV", "development") == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response


app.add_middleware(SecurityHeadersMiddleware)

# ─── Service Registry ─────────────────────────────────────────────────────────
# In Docker, these resolve via container names.
# In local dev, override with environment variables.

SERVICE_URLS: dict[str, str] = {
    "auth": os.getenv("AUTH_SERVICE_URL", "http://auth-service:8000"),
    "trading": os.getenv("TRADING_SERVICE_URL", "http://trading-engine:8000"),
    "data": os.getenv("DATA_SERVICE_URL", "http://data-service:8000"),
    "risk": os.getenv("RISK_SERVICE_URL", "http://risk-service:8000"),
    "ai": os.getenv("AI_SERVICE_URL", "http://ai-service:8000"),
    "analytics": os.getenv("ANALYTICS_SERVICE_URL", "http://analytics-service:8000"),
    "broker": os.getenv("BROKER_SERVICE_URL", "http://broker-service:8000"),
    "backtest": os.getenv("BACKTEST_SERVICE_URL", "http://backtest-service:8000"),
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
    return _kill_switch.status() # type: ignore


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
            _kill_switch.activate_user(user_id, reason=reason, activated_by="dashboard") # type: ignore
        else:
            _kill_switch.activate_global(reason=reason, activated_by="dashboard") # type: ignore
    elif action == "resume":
        if user_id:
            _kill_switch.deactivate_user(user_id) # type: ignore
        else:
            _kill_switch.deactivate_global() # type: ignore
    else:
        return JSONResponse(
            status_code=400,
            content={"detail": "action must be 'halt' or 'resume'"},
        )

    return _kill_switch.status() # type: ignore


# ─── WebSocket Dashboard Endpoint ──────────────────────────────────────────────


@app.websocket("/ws/dashboard")
async def ws_dashboard(websocket: WebSocket):
    """Real-time dashboard feed.

    Authenticates via ?token=<JWT> query param, then pushes
    enriched market snapshots every 500ms from the internal
    Kafka consumer buffer.
    """
    token = websocket.query_params.get("token", "")
    if not token:
        await websocket.close(code=4001, reason="Missing token")
        return

    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
        user_id = payload.get("sub", "unknown")
    except (jwt.PyJWTError, Exception) as e:
        logger.warning("WebSocket auth failed: %s", e)
        await websocket.close(code=4003, reason="Invalid token")
        return

    # Enforce client cap to protect server memory
    async with _ws_lock:
        if len(_ws_clients) >= _MAX_WS_CLIENTS:
            await websocket.close(code=4029, reason="Too many connections")
            logger.warning("WebSocket rejected: client cap reached (%d)", _MAX_WS_CLIENTS)
            return

    await websocket.accept()

    async with _ws_lock:
        _ws_clients.add(websocket)
    logger.info("WebSocket client connected: user=%s (total=%d)", user_id, len(_ws_clients))

    try:
        # Keep the connection alive — client can also send messages
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.debug("WebSocket receive error for user=%s: %s", user_id, e)
    finally:
        async with _ws_lock:
            _ws_clients.discard(websocket)
        logger.info("WebSocket client disconnected: user=%s (total=%d)", user_id, len(_ws_clients))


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
        assert _http_client is not None
        req = _http_client.build_request(
            method=request.method,
            url=target_url,
            content=body,
            headers=forward_headers,
        )
        
        # Use send with stream=True to support Server-Sent Events and large downloads
        resp = await _http_client.send(req, stream=True)

        # Strip hop-by-hop headers from downstream response
        response_headers = {
            k: v for k, v in resp.headers.items()
            if k.lower() not in _HOP_BY_HOP_RESPONSE
        }
        response_headers["x-request-id"] = request_id

        async def stream_generator():
            async for chunk in resp.aiter_bytes():
                yield chunk

        from starlette.responses import StreamingResponse
        return StreamingResponse(
            stream_generator(),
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
