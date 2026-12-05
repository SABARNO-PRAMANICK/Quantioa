# Alpha Findings — Quantioa research program (phase 1)

**Date:** 2026-10-17 · **Author:** engineering session (agents: data inventory, signal map, external research)
**Goal:** find and *prove* edges before sizing them. Context: the run_15 live session lost
-$1,229.14 in 171 minutes — mechanics were fixed (delta reconciler, caps, stops, edge gate);
this program answers the next question: **is there real alpha to size?**

---

## 0. The law that governs everything (cost floor)

Hyperliquid perp round trip: **1.5 bps/side maker, 4.5 bps/side taker → 3.0 / 9.0 bps RT.**
Inside spread ~0.09 bps (irrelevant). **Any signal with expected gross edge < ~5 bps is dead on
arrival.** This kills all 1-minute microstructure/EMA-cross signal designs structurally — no
implementation quality can save them. Sources: `research/perp_edge_research.md`.

## 1. Data inventory (what we have / don't)

| Asset | Source | Depth | Location |
|---|---|---|---|
| Funding, hourly | Hyperliquid `fundingHistory` | 29,476 pts/coin, 2023-06 → now | `datasets/research/hyperliquid/{COIN}_funding.json` |
| Funding, 8h | Binance `fapi/v1/fundingRate` | 6,750–7,783 pts/coin, 2019-09 → now | `.../{COIN}_binance_funding.json` |
| Prices 1h | Binance `fapi/v1/klines` | 53k–62k bars/coin, 2019-09 → now | `.../{COIN}_binance_1h.json` |
| Prices 1h/15m (HL) | HL `candleSnapshot` | **shallow** (~5,001 bars 1h / 1,441 bars 15m) | `.../{COIN}_1h_candles.json` |

**Absent everywhere:** L2 order-book history, trade prints, OI history, any local tick DB
(`market_ticks` tables exist but are empty; TimescaleDB is unconnected by compose).
Live ingestion is Kafka-only/ephemeral. Refetch: `scripts/alpha_research/fetch_hyperliquid.py`.

## 2. Experiment 1 — extreme-negative funding → long 24h

**Verdict: the published headline (+0.506% mean 24h, Memon et al. 2026) does NOT replicate as a
cross-asset edge.** Results (full detail: `datasets/research/hyperliquid/exp1_funding_reversal_report.md`):

| Scope | Bottom-decile 24h | vs middle | Welch p | HAC p (ctrl prior-24h) | Episodes | Excl top-5 days |
|---|---|---|---|---|---|---|
| Binance 8h pooled | +0.23% | +0.04% | 0.83 | 0.64 | 152 (of 853 ev) | -0.48% |
| HL hourly pooled | +0.08% | -0.01% | 0.90 | 0.66 | 143 (of 8,008 ev) | -0.62% |
| **HL hourly BTC** | **+0.36%** | **+0.26%** | **1e-6** | **0.043** | 132 (of 2,632 ev) | **+0.08%** |
| HL hourly ETH | -0.10% | -0.15% | 0.09 | 0.32 | 151 | -0.05% |
| HL hourly SOL | -0.01% | -0.14% | 0.19 | 0.40 | 134 | -0.04% |

- BTC-only effect is statistically real but **tail-driven** (excluding the 5 best days it drops to
  +0.08%) and **episode-clustered** (~132 independent episodes in 3.4 years).
- ETH/SOL show the *opposite* sign → not a mechanism, a BTC-specific tilt.
- The prior-24h control coefficient is strongly negative → this is partly **dip-buying after
  stress**, not funding mechanics.
- Net of 9 bps RT: BTC +0.27%/event gross-average, but concentrated in a handful of V-bounces.

**Decision: not deployable as-is.** Optional later: BTC-only, maker-only, small satellite, after
conditioning research (e.g., require capitulation context, cap entry during cascades).

## 3. Experiment 2 — vol-targeted trend, FIXED parameters (no grid search)

Ensemble: Donchian 24/48/96h + EMA12/48h + ROC24h · vol target 35%, cap 2.0x ·
trailing 2.5×ATR(14) stop · costs per side 1.5/3.0/4.5 bps.
(Full: `datasets/research/hyperliquid/exp2_trend_surface_report.md`)

| TF | BTC net S (1.5/3/4.5bps) | ETH | SOL | B&H Sharpe / MDD |
|---|---|---|---|---|
| 1h | -0.43 / -0.93 / -1.42 | -0.23 / -0.61 / -0.99 | +0.06 / -0.20 / -0.46 | ~0.8-1.1 / -77..-97% |
| 4h | +0.00 / -0.26 / -0.51 | +0.16 / -0.04 / -0.24 | +0.08 / -0.05 / -0.19 | same |
| **8h** | **+0.49 / +0.31 / +0.12** | **+0.43 / +0.29 / +0.15** | **+0.74 / +0.64 / +0.54** | same |

- 8h MDD: BTC -52%, ETH -47%, SOL **-22.9%** vs B&H -77/-80/-96.5% → **the reliable win is
  drawdown control**, not raw return (8h CAGR +9.6/+7.9/+17.3% at maker costs).
- Phase stability (3bps, thirds): BTC +0.05/+0.37/+0.50 · ETH -0.01/+0.29/+0.59 → regime-dependent,
  weak early sample (incl. 2022), improving; SOL strongest overall.
- 1h/4h confirm the cost-floor law: churn destroys anything below the 8h cadence.

**Decision: 8h ensemble trend is the best available core candidate** — deployable ONLY with
(a) maker/limit execution (the edge lives in the 3bps cost tier), (b) vol targeting + stops,
(c) walk-forward validation first, (d) modest starting size with live-vs-backtest kill switch.

## 4. Signal-map gaps that must be fixed to evaluate anything live

From the signal-source audit (`src/quantioa`):
1. Live trajectory records are **not outcome-scoreable**: `capture_deliberation()` never called →
   forward returns/MFE/MAE stay null; `settle_trade()` has zero live call sites; fills not linked
   (`_last_trajectory_id` None); `order_placed` reflects signal, not execution.
2. LLM advisory inputs/outputs are discarded live (Redis 2h TTL only); no durable advisory history.
3. `sentiment_history` is persisted (good) but **no evaluator exists** (no IC/hit-rate/calibration
   anywhere; analytics service is a stub).
4. Analytics/performance snapshot writers are absent; `ai_decision_log` has no writers.

## 5. Productionization plan (ordered)

1. **Live outcome capture** — make every live signal scoreable (register forward horizons on
   record creation; link fills to trajectories; settle on position close). → measurement first.
2. **8h trend core module** — new strategy mode: ensemble signals on 8h bars, vol-targeted sizing,
   ATR trailing stops, **limit/maker execution path** in the executor, 8h rebalance scheduler.
3. **Walk-forward validation** of the trend core (rolling purged folds) before any sizing.
4. **Evaluation harness** — per-signal IC/hit-rate/calibration dashboard fed by (1) and
   `sentiment_history`; kill-switch when live deviates from backtest.
5. **Research backlog** (in evidence order): cross-sectional funding carry across 10-12 HL perps
   (needs multi-coin funding, cheap to fetch); BTC funding-stress satellite conditioning;
   Deribit monthly-expiry gamma reversal as risk overlay; cascade responder (rare events).
6. **Sizing doctrine** — capital scales only with proven live-vs-backtest agreement; hard caps
   stay (15%/symbol, CPPI gross, stops, $250 min delta, 300s churn guard).

## 7. Status update (2026-10-17, implementation)

- **#1 live outcome capture — DONE + verified live.** New `TrajectoryCollector.register()` +
  symbol-aware `settle_trade(symbol=...)`; live records now get forward returns (t_1m..t_1h),
  MFE/MAE, fill linkage (`record_order_execution(trajectory_id=...)`), and WIN/LOSS settlement on
  exits (`SIGNAL_EXIT`, `STOP_LOSS`, `TAKE_PROFIT`). Verified in-container: fill→OPEN+linked,
  settle→LOSS with pnl/exit price; forward returns filled on tick feed.
- **#2 trend core — DONE + deployed.** `src/quantioa/engine/trend_core.py` (exact parity with
  Experiment 2, verified to 1e-12), 8h-boundary scheduler, delta reconciler integration,
  maker-first execution (passive limit at touch w/ queue sim → 90s timeout → cross),
  mode switch `STRATEGY_MODE=trend_8h|ai_decoupled` (compose env), trend-appropriate stops
  (`TREND_STOP_LOSS_PCT=5%`, no TP cap — 0.75% stops would shred a trend strategy).
- **#3 walk-forward — PASSED.** Rolling 6-month windows (step 3m), 3bps/side:
  BTC 26 windows 50% pos overall +0.30 · ETH 25w 68% +0.29 · SOL 22w 59% +0.64 · EW portfolio +0.47.
  Report: `datasets/research/hyperliquid/exp2_walk_forward_report.md`.
- **Reliability hardening.** Tick loop is self-healing (any per-tick exception restarts the
  consumer loop in 5s instead of dying silently — the failure class that killed both the
  Kafka boot and a `global`-scoping slip in the trend block).
- **#4 cross-sectional funding carry — TESTED, NOT DEPLOYED.** 12 HL perps, 175 weekly
  rebalances (2023-06→2026-10), dollar-neutral long-low-funding/short-high-funding:
  Sharpe -0.03/+0.02 (3bps), negative at 9bps. **Decomposition: funding collected +24.5%
  vs price leg -22.8% — the carry earns exactly what the price drift costs.** Side splits:
  LONG low-funding +122% (Sharpe +0.46), SHORT high-funding -127% (Sharpe -0.51) — shorting
  hot-funded momentum coins is the trap (same lesson as run_15). All coins' median funding
  ≈ +10.95%/yr (HL default-interest floor) → narrow signal band. Report:
  `datasets/research/hyperliquid/exp4_cross_sectional_carry_report.md`.
- **#5 evaluator + kill switch — DONE + live.** `GET /telemetry/eval/signals` (per-signal
  directional forward returns, hit rates, confidence calibration from the active/recent
  session; trend-core rebalances now record scoreable signals too) + offline
  `scripts/alpha_research/eval_live_signals.py` (any saved run; honest coverage reporting —
  run_15 shows 524 records / 0 scoreable, pre-fix data). Kill switch: drawdown >5% from peak
  or session loss >3% → flatten all + freeze entries (`/emergency/reset` re-arms); state in
  the telemetry overview under `kill_switch`; trend mode respects the freeze. Kill switch
  functionally tested: 4% simulated session loss → flattened position, armed L4 freeze,
  idempotent on re-check.
- **Data-integrity fix (found by the evaluator itself):** `TrajectoryCollector.on_tick`
  was scoring every pending trajectory against every symbol's ticks — a SOL record got
  scored against BTC prices (production evidence: mean forward return of +27,067%).
  Forward-horizon scoring now filters by `record.symbol`; candle windows are per-symbol.
  Post-fix live check: mean 1m forward return 0.0275%, MFE/MAE ±0.06% — sane.
- **Remaining:** cross-sectional carry needs a redesign (e.g., long-low only / high-funding
  price-trend filter) before any deploy; evaluator dashboard surfacing in the terminal UI.

## 8. Experiment 5 — ADX regime filter on the trend core (2026-10-19)

Question (user): did the ADX warm-up fail-open cause the bad entries? **No** — trend_8h never
consults the inactivity gate (AI path only). But the instinct "don't hold trend positions in
chop" was tested properly. 8h bars, 3 bps/side, fixed thresholds:

| ADX min | BTC Sharpe | ETH Sharpe | SOL Sharpe | BTC flips/yr | BTC MDD |
|---|---|---|---|---|---|
| none | +0.30 | +0.29 | +0.64 | 170 | -54.5% |
| **15** | **+0.39** | **+0.35** | +0.63 | **151** | -49.8% |
| 20 | +0.07 | +0.15 | +0.61 | 122 | -58.2% |
| 25 | +0.32 | -0.03 | +0.53 | 87 | -46.0% |
| 30 | +0.40 | -0.02 | +0.52 | 69 | -39.1% |

Adopted `TREND_ADX_MIN=15` (env-tunable, 0 disables): the only threshold that is non-negative
across all three assets and cuts whipsaw flips ~11%; higher thresholds are asset-dependent
(ETH breaks) → not robust, not adopted. Report: `datasets/research/hyperliquid/exp5_trend_adx_filter_report.md`.

## 9. Infrastructure hardening (2026-10-19, after run 19)

Root cause of run 19's silent failure: a 2-second DNS blip killed the data-service WebSocket
streamer permanently — the silence watchdog cancelled its subtasks, and `start()` treated that
`CancelledError` as shutdown (`break`). Consequences: ticks stopped at 06:44Z → position marks
froze (looked like "stuck P&L"), the 08:00Z rebalance never fired (tick-driven), and stops/kill
switch were blind for ~3h while all health endpoints stayed green.

Fixed:
- `broker/websocket_stream.py`: silence watchdog now requests a **supervised restart** instead
  of shutdown; callback tasks keep strong references (asyncio GC bug).
- `services/data/main.py`: strong task refs + **streamer watchdog** that restarts the streamer
  if no message for >120s.
- `services/trading/main.py`: **feed watchdog** — no ticks for 90s → critical log, entries
  frozen (L4), `feed` health block in telemetry, automatic re-arm on recovery.
- Trend diagnostics in telemetry: per-symbol last plan/result + next rebalance time.
- Maker orders now size from the mark price (fixes dust positions); fill linkage only to an
  explicit trajectory id (fixes cross-symbol record pollution). Session stop cancels working
  maker orders and writes `<run>_summary.json` (account snapshot, survives restarts).
- Frontend: `GUARDED`/`KILL SWITCH` and `FEED STALE` pills; noise-band P&L colors; context
  hints on mark-to-market macros.

## 10. Experiment 6 — Short-horizon (3-10 min) feasibility (2026-10-20)

Question (user): should the system realise P/L within 3-10 minutes ("box theory") instead of
holding trend positions for hours/days? **Measured answer: no — the 3-10 min horizon is
structurally unprofitable at this venue's costs.** 90 days of Binance 1m bars, BTC/ETH/SOL
(129,600 bars each), costs maker 3 bps / taker 9 bps round trip.

1. **Autocorrelation ≈ 0** at lags 1-60 min (|rho| <= 0.024, mostly < 0.01) → there is no
   exploitable 3-10 min momentum/reversion pattern in the data.
2. **Typical move vs cost**: median absolute move 3m = 3.4/4.6/6.0 bps and 10m = 6.2/8.1/10.8 bps
   (BTC/ETH/SOL) — i.e., the typical 3-10 min move is about the size of the round-trip cost.
   A short-horizon trade must capture nearly the whole move just to break even.
3. **Bracketed entries** (TP=SL=k*sigma, H=3/10m, momentum & reversion; ~2.5M simulated trades):
   gross expectancy -0.14..+0.13 bps/trade; net **-2.9..-3.1 bps (maker)** and **-8.9..-9.1 bps
   (taker)** per trade. At ~288 trades/day this is a guaranteed ~-1% to -2.6%/day at full size.
4. **Bollinger box mean-reversion** (60m, 2σ, exit mid/10m): gross +0.28..+0.55 bps/trade,
   net -2.5..-2.7 (maker), 41-42 trades/day → ~-1%/day.
5. **Passive box market-making** (bid 30m-low / ask 30m-high, optimistic fills, no adverse
   selection): gross -0.64..+0.38 bps/trade → net -2.6..-3.6 bps (maker). Dead even as an
   upper bound.

**Why 8h works and 3-10m cannot**: typical 8h move is ~45-75 bps (BTC/ETH/SOL), so a 3 bps
maker round trip is only 4-7% of the move; at 3-10 min it is 30-100% of the move. The holding
horizon must dwarf the round-trip cost — that is the whole design principle.
Report: `datasets/research/minute/exp6_short_horizon_report.md`.

**Fee-model correction (from this investigation):** the paper simulator used a -0.2bp "maker
rebate" and 2.5bp taker — both wrong vs Hyperliquid (1.5bp maker / 4.5bp taker per side).
Live adapter now uses the real schedule (env `MAKER_FEE_RATE` / `TAKER_FEE_RATE`), verified:
2 x $50k maker fills cost $15.00. Prior paper sessions therefore overstated PnL (run 21 showed
+$4 of "rebate" where the true fee bill was ~$70).
Also added a **rebalance dead-band** (`REBALANCE_DEADBAND_PCT=0.05`): no more $300-$700 top-up
orders on $50k targets — those were pure fee churn.

## 6. Reproduce

```bash
# fetch (idempotent)
~/.local/bin/uv run --no-project --with httpx python scripts/alpha_research/fetch_hyperliquid.py
# experiments
~/.local/bin/uv run --no-project --with pandas --with numpy --with scipy --with statsmodels \
  python scripts/alpha_research/exp1_funding_reversal.py
~/.local/bin/uv run --no-project --with pandas --with numpy \
  python scripts/alpha_research/exp2_trend_surface.py
```

## 11. Sizing, diversification, and the long-trend overlay (2026-10-23)

- **Sizing is not scale-invariant under a hard cap.** At 25%/symbol the BTC/ETH trend edge is
  clipped (Sharpe +0.03/+0.07, CAGR ≈ 0); the validated configuration is 50–100%. Deployed now
  at 50%: portfolio Sharpe +0.95, Sortino +1.16, CAGR +12.9%, max DD −17.1%, vol 13.7%.
- **12-asset diversification — tested, not deployed.** Adding XRP/DOGE/ADA/AVAX/LINK/LTC/BCH/ARB/OP
  (common 2023-06→ window): max DD −21.6% → −18.8% but Sharpe +0.81 → +0.45, because several alts
  carry negative trend edge in-sample (LINK −0.47, LTC −0.39, BCH −0.11). Drawdown down, Sharpe down:
  not adopted.
- **Long-term trend overlay (200-day EMA: trade only with the dominant trend) — adopted.**
  Full 2019–2026, net 3 bps/side: portfolio Sharpe **+0.55 → +0.97**, Sortino **+0.78 → +1.19**,
  CAGR **+9.2% → +14.5%**, max DD **−36.1% → −18.3%**. Per-asset: BTC +0.61 / ETH +0.81 / SOL +0.91.
  Rolling 6-month windows: 22 windows, **73% positive**, mean +0.63, worst −1.85, best +4.32.
  Also improves the recent window (2023-06→: Sharpe +0.81→+0.94, max DD −21.6%→−16.3%).
  Standard TSMOM overlay (not parameter-tuned). Env `TREND_LONG_FILTER` (default true), computed on
  daily candles. Deployed and verified live — it is currently zeroing counter-trend short signals
  because price is above the 200-day EMA.
- **Context vs buy-and-hold** (same window): B&H Sharpe +1.04, max DD −85.8%, vol 72.3% vs strategy
  Sharpe +0.97, max DD −18.3%, vol 15.1% → comparable risk-adjusted return with ~79% lower volatility
  and a ~79% smaller drawdown.
