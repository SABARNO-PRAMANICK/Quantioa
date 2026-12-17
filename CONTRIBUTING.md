# Contributing to Quantioa

Thank you for your interest in contributing to **Quantioa**! This guide covers local development, testing, and pull-request standards.

---

## Development Setup

### Prerequisites
- **Docker & Docker Compose** (recommended for running the full microservices stack)
- **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/) (for running backend unit tests locally)
- **Node.js 20+** (for local frontend development)

### 1. Clone & Configure
```bash
git clone <your-repo-url>
cd Quantioa

cp .env.example .env
cp .env.llm-router.example .env.llm-router.local
cp config/llm-router.example.yaml config/llm-router.yaml
```

> **Security Rule:** Never commit `.env`, `.env.llm-router.local`, `config/llm-router.yaml`, API keys, or runtime `datasets/` outputs. These paths are gitignored.

### 2. Running the Stack
```bash
# Start all services (Postgres, TimescaleDB, Redis, Kafka, backend services, frontend)
docker compose up -d --build

# Rebuild a single service after edits
docker compose up -d --build trading-engine frontend
```

---

## Running Tests

### Backend Unit Tests
```bash
# Using uv or the local .venv
.venv/bin/pytest tests/test_pathway_and_advisor.py tests/test_llm_router_manifest.py -v
```

### Frontend Lint & Build
```bash
cd frontend
npm ci
npm run lint
npm run build
```

---

## Project Structure

- `src/quantioa/engine/` — Core trading loop, `PathwayForecaster`, `AdvisorManager`, LangGraph supervisor, and signal generation
- `src/quantioa/services/` — FastAPI microservices (`trading`, `gateway`, `data`, `risk`, `ai`, `analytics`, `broker`, `llm_router`, `auth`, `sentiment`, `backtest`)
- `src/quantioa/risk/` — Two-Tier Vault (CPPI), inactivity gate, and rate governor
- `frontend/app/` — Next.js App Router pages (`/`, `/dashboard`, `/dashboard/paper-trading`, `/dashboard/demo`, etc.)
- `frontend/components/terminal/` — Draggable 12-column trading terminal widgets (`ChartWidget`, `AIReasoningWidget`, `ExecutionBookWidget`, `PositionsWidget`, `ControlBar`, etc.)
- `tests/` — Pytest unit and integration suites

---

## Pull Request Guidelines

1. **Branch from `main`** using a descriptive name (`feat/chart-indicators`, `fix/advisor-sizing`).
2. **Keep changes focused**: Avoid unrelated refactors or formatting churn.
3. **Add tests** for new backend logic (especially risk, execution, or forecasting modules).
4. **Verify locally**: Ensure `pytest` passes and the Next.js production build succeeds before opening a PR.
5. **Respect provider ToS**: Do not add hardcoded credentials or multi-account quota-bypass configurations.
