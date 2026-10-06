#!/bin/bash
# =============================================================================
# Quantioa — Demo Start Script
# =============================================================================
# One-command launcher with pre-flight security checks.
# Usage: ./scripts/demo_start.sh
set -euo pipefail

echo "🔒 Quantioa Demo — Pre-flight Security Checks"
echo "================================================"

# ─── Check .env exists ─────────────────────────────────────────────────────
if [ ! -f ".env" ]; then
    echo "❌ FATAL: .env file not found. Copy .env.production and fill in values."
    exit 1
fi

# ─── Reject weak JWT secret ───────────────────────────────────────────────
JWT_SECRET=$(sed -n 's/^JWT_SECRET_KEY=//p' .env 2>/dev/null || echo "")
if [ -z "$JWT_SECRET" ] || [ "$JWT_SECRET" = "dev_secret_change_in_production" ]; then
    echo "❌ FATAL: JWT_SECRET_KEY is unset or still the dev default."
    echo "  Generate a secure key:"
    echo "    openssl rand -base64 64"
    exit 1
fi

JWT_LEN=${#JWT_SECRET}
if [ "$JWT_LEN" -lt 32 ]; then
    echo "⚠️  WARNING: JWT_SECRET_KEY is only $JWT_LEN chars. Minimum 32 recommended."
fi

# ─── Check Postgres password isn't default ─────────────────────────────────
PG_PASS=$(sed -n 's/^POSTGRES_PASSWORD=//p' .env 2>/dev/null || echo "")
if [ "$PG_PASS" = "quantioa_dev_pass" ]; then
    echo "⚠️  WARNING: POSTGRES_PASSWORD is still the dev default. Change for production."
fi

# ─── Check .env isn't committed ────────────────────────────────────────────
if git ls-files --cached .env 2>/dev/null | grep -q ".env"; then
    echo "⚠️  WARNING: .env is tracked by git. Run: git rm --cached .env"
fi

echo "✅ Pre-flight checks passed"
echo ""

# ─── Build and start ──────────────────────────────────────────────────────
echo "🐳 Building and starting all services..."
docker compose up -d --build

echo ""
echo "⏳ Waiting for services to be healthy..."
sleep 5

# ─── Health checks ────────────────────────────────────────────────────────
echo ""
echo "📊 Service Status:"
docker compose ps --format "table {{.Name}}\t{{.Status}}"

echo ""
echo "✅ All services started!"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  📊 Dashboard:    http://localhost:3000"
echo "  📖 API Docs:     http://localhost:8000/docs"
echo "  🔗 API Gateway:  http://localhost:8000"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
