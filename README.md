# Quantioa — Open-Source Quantitative Research & Decision-Making Desk

**Quantioa** is built to help traders and researchers with **quantitative market research, microstructure analysis, and structured trade decision-making**.

![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Microservices-009688?style=flat-square&logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-16-000000?style=flat-square&logo=nextdotjs&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black)
![Lightweight Charts](https://img.shields.io/badge/TradingView-Lightweight%20Charts-2962FF?style=flat-square)
![Spline 3D](https://img.shields.io/badge/Spline-3D%20WebGL-FF3E88?style=flat-square)
![LangGraph](https://img.shields.io/badge/LangGraph-Multi--Agent%20AI-7C3AED?style=flat-square)
![Apache Kafka](https://img.shields.io/badge/Apache%20Kafka-Streaming-231F20?style=flat-square&logo=apachekafka&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![TimescaleDB](https://img.shields.io/badge/TimescaleDB-Time--Series-FDB515?style=flat-square)
![Redis](https://img.shields.io/badge/Redis-Pub%2FSub%20%26%20Cache-DC382D?style=flat-square&logo=redis&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose%20(17%20Services)-2496ED?style=flat-square&logo=docker&logoColor=white)
![Hyperliquid](https://img.shields.io/badge/Hyperliquid-L1%20Perpetuals-10B981?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)

> [!WARNING]
> **Current Execution Scope & Disclaimer (Not Financial Advice):**  
> The automated live-capital execution variant of Quantioa is **not yet complete** and does **not** currently connect to real-time execution brokers for live money trading. Today, the platform operates exclusively in **Live Paper Trading** mode (using real Hyperliquid L1 market data with simulated paper fills). Because the **AI Advisor** and paper trading workflows model concrete trade setups, stop-losses, and take-profit targets for your portfolio, treat all signals as research and educational decision support — **not financial advice**.

> [!IMPORTANT]  
> **The Core Value Proposition**  
> Quantioa is not a traditional black-box algorithmic bot. It is a **Multi-Agent AI & Microstructure Research Engine** built on LangGraph. Before proposing any setup, it combines real-time L2 order book imbalance (OBI), cumulative volume delta (CVD), absorption divergence, aggressive sweep detection, empirical 10-candle pathway forecasting, macroeconomic sentiment, and a 4-stage quantitative risk state machine.

---

## Live Trading Cockpit & UI Snapshots

### 1. Landing Page - (`localhost:3000`)
Interactive Spline 3D WebGL with platform overview and authentication entry (`/login`, `/register`).

![Quantioa Homepage](docs/images/screenshot-2026-12-17-185036.png)

### 2. Quant Trade Desk — Overview, Top 10 Markets & 10-Candle Forecasts
Dashboard overview showing live Paper Equity, Session P&L, CPPI Safe Vault floor, Engine & Advisor state, Top 10 Hyperliquid perpetuals by 24h volume, and 10-candle pathway forecast cards for BTC, ETH, and SOL.

![Quant Trade Desk Overview & Forecasts](docs/images/screenshot-2026-12-17-184432.png)

### 3. Live Trading Terminal — 10-Candle Pathways, Trade/No-Trade Zones & Order Flow HUD
Draggable 12-column terminal (`/dashboard/paper-trading`) powered by `lightweight-charts` with ~150 ms SSE price updates, 15–45 volume-adaptive 10-candle pathways (`>= 2.2R`), Trade / No-Trade / SL / TP overlays, OBI / CVD / Sweep HUD pills, 2-column Quote panel, and Open Positions with live `Trail / BE` status. Includes a top-right **`3D ON / 3D OFF`** toggle to switch between the Spline 3D background and a low-GPU magenta-red glass backdrop.

![Live Trading Terminal Chart](docs/images/screenshot-2026-12-17-184000.png)

### 4. Technical Indicators & Real-Time Volume Delta Sub-Pane
Synchronized RSI(14), MACD, and per-candle net **Volume Delta** (`buy_vol - sell_vol`) histogram sub-pane alongside live Session Telemetry.

![Volume Delta & Indicators](docs/images/screenshot-2026-12-17-184036.png)

### 5. Order Flow (`10s` Window), L2 Execution Book, AI Advisor & CPPI Vault
Real-time Hyperliquid L2 bid/ask depth with spread (`bps`), the `10s WINDOW` Order Flow widget (L2 OBI gauge, 5m Taker Buy/Sell split, CVD slopes, 1m delta spark-bars, and `<1s >3x` aggressive sweep alerts), AI Advisor confirm-before-trade controls (`YES — EXECUTE / NO — DISMISS`), and CPPI Vault / Quarter-Kelly risk telemetry.

![Order Flow, L2 Book & AI Advisor](docs/images/screenshot-2026-12-17-184120.png)

### 6. Multi-Asset Markets (BTC, ETH, SOL, PAXG Gold), Heatmap, News & Macro Sentiment
Live Hyperliquid perpetuals table (including tokenized gold `PAXG/USDC:USDC`), 24h market heatmap, watchlist, geopolitical news feed, and multi-source Macro & Sentiment Engine.

![Markets, Heatmap, News & Macro](docs/images/screenshot-2026-12-17-184148.png)

### 7. Historical Scenario Demo — AI Portfolio Manager Backtest
Interactive historical stress-test visualizer (e.g., *FTX Collapse & Cascade, Nov 2022*) with real-time equity curve, shielded CPPI vault floor, LangGraph PM console, and trade feed.

![Historical Scenario Backtest](docs/images/screenshot-2026-12-17-184212.png)

### 8. Broker Connections (UI Preview)
Hyperliquid Mainnet & Testnet wallet management view (currently scoped to UI/research preview; live-capital order routing is not yet enabled).

![Hyperliquid Broker Connections](docs/images/screenshot-2026-12-17-184237.png)

---

## Executive Performance Summary

Quantioa originally targeted Indian equities (NIFTY50), but **NIFTY50 market-hours constraints, tick granularity, and data/broker limitations were not sufficient** for 24/7 microstructure and multi-agent research — prompting a full architectural pivot to **24/7 Crypto Perpetuals on Hyperliquid L1**.

### Crypto Perpetuals Benchmarks (Hyperliquid L1)
Validated on 1-minute Hyperliquid L1 BTC/USDC perpetual data across two extreme crypto regimes:

- **FTX Liquidity Crisis & Contagion Cascade (Nov 2–11, 2022 · 14,400 1m ticks):**
  - **Net Return on Capital:** `+2.716%` (`$102,716.00` final equity vs. `-25.40%` BTC benchmark — **`+28.1%` relative alpha**)
  - **Max Portfolio Drawdown:** `2.948%` | **Win Rate:** `60.0%` (`6W / 4L`, 10 trades) | **Profit Factor:** `2.18x`
  - **Annualized Sharpe (Extrapolated):** `4.32` (Trade-Based: `0.23`) | **Calmar Ratio:** `33.63`
  - **Shielded Vault Floor:** `$87,409.00` (`+$2,409.00` swept to protected vault)
- **BTC Spot ETF Approval Bull Rally (Oct 1, 2023 – Jan 12, 2024 · 149,000 1m ticks):**
  - **Net Return on Capital:** `+19.24%` (`$119,240.00` final equity; peak `$128,488.63` / `+28.49%`; `+18.75%` net live capital after fees & funding)
  - **Max Portfolio Drawdown:** `7.843%` | **Win Rate:** `52.78%` (`19W / 17L`, 36 trades) | **Profit Factor:** `1.92x` | **Payoff Ratio:** `1.72x`
  - **Annualized Sharpe (Extrapolated):** `5.12`
  - **Shielded Vault Floor:** `$102,691.00` (`+$17,691.00` permanently swept to protected vault)

### Legacy NIFTY50 Equities Benchmarks (Pre-Pivot Data)
Prior to the crypto pivot, the core risk & AI reasoning engine was stress-tested across four disparate NIFTY50 market regimes (August 2025 Bull Rally, US-Iran War Crash, June 2022 Bear Market, and Nov 2024 US Elections):

- **Best Annualized Pace (Compounded):** +63.0% (Aug 2025 Bull Run)
- **Worst Annualized Pace (Compounded):** +4.4% (Mar 2026 Crash — Defensive posture)
- **Average Annualized Pace:** ~24.4%
- **Average Drawdown Across Macro Shocks:** 0.289%
- **Best Annualized Sharpe Ratio:** ∞ _(0.00% drawdown and monotonic equity curve during the August 2025 bull run). (ps. take this with a grain of salt, read the TestResults to understand the figures.)
- **Worst Win Rate with Positive Yield:** 39.0% _(During the 11% market crash in March 2026, the system restricted capital and executed surgical short setups for a net positive yield)._

---

## Installation & Quick Start

### Prerequisites
- **Docker** & **Docker Compose** (v2+)
- **8 GB+ RAM** allocated to Docker (minimum 6 GB — the full 17-container stack including Kafka, Zookeeper, TimescaleDB, PostgreSQL, Redis, LLM Router, and Next.js uses ~2.8 GiB idle and peaks higher under load)
- At least one LLM provider API key (e.g., Google Gemini and/or OpenRouter)

### 1. Clone & Configure Environment

```bash
git clone <your-repo-url>
cd Quantioa

# Core environment variables (DB passwords, JWT secret, broker settings)
cp .env.example .env

# LLM Router secrets (gitignored — never commit this file)
cp .env.llm-router.example .env.llm-router.local

# Multi-provider LLM routing manifest (gitignored)
cp config/llm-router.example.yaml config/llm-router.yaml
```

Edit `.env.llm-router.local` and add your API key(s):
```env
GEMINI_API_KEY=your_gemini_key_here
OPENROUTER_API_KEY=your_openrouter_key_here
```

### 2. Bootstrapping the Full Cluster

Launches PostgreSQL, TimescaleDB, Kafka, Zookeeper, Redis, all Python FastAPI microservices, and the Next.js terminal:

```bash
docker compose up -d --build
```

Verify all services are healthy:
```bash
docker compose ps
```

### 3. Open the Live Trading Terminal

1. Open **[http://localhost:3000](http://localhost:3000)** in your browser.
2. Register an account at `/register` (or log in at `/login`).
3. Open **Live Paper Trading** (`/dashboard/paper-trading`) to explore the 10-candle prediction chart, live Order Flow widget, and AI Advisor confirmation workflow.
4. *(Optional)* Run `docker compose logs -f trading-engine` to inspect live ticks, orderflow events, forecasts, and exits.
5. **Live Paper Trading vs. Historical Backtests:** Historical scenario backtests (above) and the **24/7 Live Paper Trading Engine** are separate pipelines. We are actively building out the live paper-trading engine with real-time Hyperliquid L1 order flow (L2 OBI, CVD, absorption divergence, sweeps), 10-candle `>= 2.2R` forecasts, fee-cleared breakeven locks, Chandelier trailing stops, and per-currency volatility-adjusted leverage.

---

## Technical Operations & Troubleshooting

**Helpful Daily Commands:**
- `docker compose logs -f <service_name>` — View live service logs
- `docker compose restart <service_name>` — Restart a service after config changes
- `docker compose up -d --build <service_name>` — Rebuild and restart a container

### Common Issues

**1. Kafka fails to start (`InconsistentClusterIdException`)**  
If Kafka's persisted volume retains a stale cluster ID from a previous Zookeeper session (common on fresh restarts or interrupted setups), reset the Kafka/Zookeeper volumes:

```bash
docker compose down
docker volume rm quantioa_kafka_data quantioa_zookeeper_data
docker compose up -d
```

**2. Python / `aiokafka` / `ModuleNotFoundError` on Host**  
All microservices and `aiokafka` dependencies are pre-installed inside the Docker images. If you run tests locally outside Docker, use the project virtualenv (`.venv/bin/pytest`). For running the full stack, let Docker manage all service dependencies via `docker compose up -d --build`.

**3. Next.js Frontend Build/Cache Permission Errors (`os error 13`)**  
Running `npm run dev` directly on external drives can trigger Turbopack permission errors. Always run the frontend via Docker:

```bash
docker compose up -d --build frontend
```

**4. Managing AI Keys (The LLM Router)**  
Quantioa uses a centralized LLM Router (`http://localhost:8009`) to manage API keys and 429 rate limits dynamically:
1. Add your secret to `.env.llm-router.local`.
2. Reference the env var in `config/llm-router.yaml` under `api_key_env`.
3. Hot-reload without downtime:
   ```bash
   curl -X POST -H "Authorization: Bearer dev-router-token" http://localhost:8009/reload
   ```

---

## Contributing & License

- Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.
- Licensed under the [MIT License](LICENSE).
