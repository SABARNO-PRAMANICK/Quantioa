# Quantioa — AI-Powered Trading Platform

The Quantioa platform (Database, Redis, Kafka, Backend Microservices, and Frontend) is fully containerized with Docker.

---

## Quick Start

```bash
cd /media/sabarno/HDD-EXT4/old/Quantioa

# Option A: Full launch with pre-flight security checks
sudo ./scripts/demo_start.sh

# Option B: Manual launch
sudo docker compose up -d
```

## Accessing the Services

| Service             | URL                                      |
|---------------------|------------------------------------------|
| Frontend Dashboard  | [http://localhost:3000](http://localhost:3000) |
| API Gateway / Docs  | [http://localhost:8000/docs](http://localhost:8000/docs) |
| Auth Service        | [http://localhost:8001](http://localhost:8001) |

---

## Running Backtests

### 1. Synthetic E2E Backtest (No Broker Required)

Generates 500 synthetic GBM (Geometric Brownian Motion) candles and runs the full pipeline — indicators, signals, risk gates, execution via `PaperTradingAdapter`, and institutional metrics.

```bash
# From host (requires local Python env with uv)
cd /media/sabarno/HDD-EXT4/old/Quantioa
uv run python scripts/e2e_backtest.py
```

**Output:** JSON scorecard with Sharpe, Sortino, Calmar, Max Drawdown, Win Rate, Profit Factor.

---

### 2. NIFTY50 Historical Backtest (Requires Upstox Data)

A 1-week, 3-minute interval backtest using real Upstox historical data. Two steps:

**Step 1 — Fetch historical data from Upstox:**

```bash
# Set your Upstox access token (get one via the dashboard Broker Connection page)
export UPSTOX_ACCESS_TOKEN="your_jwt_here"

# Fetch 1 week of 3-minute NIFTY50 candles
uv run python scripts/fetch_upstox_history.py \
  --instrument "NSE_EQ|INE848E01016" \
  --start 2024-01-01 \
  --end 2024-01-07 \
  --interval 3
```

This saves a CSV file to `data/upstox/`.

**Step 2 — Run the backtest:**

```bash
uv run python scripts/nifty50_backtest.py
```

**Output:** Terminal scorecard with Net Return, Win Rate, Profit Factor, Max Drawdown, Sharpe Ratio.

---

### 3. Live Streaming Backtest (Frontend UI)

Run the backtest visually through the browser with real-time equity curves and an AI reasoning console.

1. Ensure all services are running: `sudo docker compose up -d`
2. Open [http://localhost:3000](http://localhost:3000)
3. Register / Login
4. Navigate to **Live AI Demo** in the sidebar
5. Click **▶ Start Live AI Simulation**

The simulation streams Server-Sent Events (SSE) from the backtest service to the frontend, rendering:
- Real-time equity curve
- LangGraph AI Portfolio Manager console logs
- Live trade executions and KPI metrics

---

## Helpful Daily Commands

**View logs for a specific service:**
```bash
sudo docker compose logs -f <service_name>
```

**Restart a service after making minor code changes:**
```bash
sudo docker compose restart <service_name>
```

**Rebuild a service after updating dependencies or Dockerfiles:**
```bash
sudo docker compose up -d --build <service_name>
```

**Rebuild just the frontend (after JS/CSS changes):**
```bash
sudo docker compose up -d --build frontend
```

---

## Troubleshooting

### Kafka fails to start (`InconsistentClusterIdException`)

This happens when Kafka's volume has a stale cluster ID from a previous Zookeeper session. Purge both volumes:

```bash
sudo docker compose down
sudo docker volume rm quantioa_kafka_data quantioa_zookeeper_data
sudo docker compose up -d
```

### Next.js Frontend Crash (`TurbopackInternalError: Permission denied (os error 13)`)

When attempting to run `npm run dev` directly on an externally mounted HDD or restricted file system, Turbopack fails to write `.next` cache files due to permission errors.
**Resolution:** Always use Docker to run the frontend, which operates as root inside the container and bypasses host permission restrictions:
```bash
sudo docker compose up -d --build frontend
```

### Python Virtual Environment (`ModuleNotFoundError: No module named 'quantioa'`)

If `uv run` fails indicating that the virtual environment path has moved (e.g., after migrating the repository to a new drive) or struggles to find modules, do not attempt to run the backtest services locally.
**Resolution:** Let Docker handle dependencies through the unified Compose network:
```bash
sudo docker compose up -d --build backtest-service api-gateway
```

### Database migrations (after purging postgres volume)

```bash
source .venv/bin/activate
export POSTGRES_URL="postgresql+asyncpg://quantioa:quantioa_dev_pass@localhost:5433/quantioa"
alembic upgrade head
```
