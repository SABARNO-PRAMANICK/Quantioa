# Evidence-Based Edges for Crypto Perp Trading on Free Data
### Scope: BTC/ETH/SOL perpetuals on Hyperliquid, Python, free data, preferred cadence 1h-2h, small capital
Compiled from primary sources (arXiv, journals, BIS, exchange docs, published-backtest repos). Every number below is traceable to a citation in the Sources section.

---

## 0. Bottom line up front

**The three highest-expected-value, lowest-cost things this system can build, in order:**

1. **Extreme-negative funding → long, ~24h hold** (a *conditioning* signal, not a carry harvest). Best documented, cheapest to implement, fits 1h cadence exactly.
2. **Vol-targeted slow trend/breakout on 1h-4h bars, BTC/ETH/SOL only, maker execution.** The evidence is soft on beating buy-and-hold risk-adjusted; it is strong on *halving drawdowns*. Treat as risk management, not alpha.
3. **Cross-sectional funding carry across ~8-12 liquid Hyperliquid perps, dollar-neutral, weekly.** Real but thin (net OOS Sharpe ~0.4), and the only carry formulation that survives realistic costs.

**Explicitly do not build:** a liquidation-cascade *predictor*; a time-of-day / day-of-week clock strategy; a carry/long-spot-short-perp *level* harvest as a return driver; a Fear & Greed signal.

**The single most important cost fact for this system:** on Hyperliquid, BTC inside quoted spread is **0.088 bps** and inside depth is **~$1.8M** ([Lim 2026](https://journals.lincoln.ac.nz/index.php/JFDA/article/download/1395/965/3881)). Spread is therefore irrelevant; **explicit fees dominate everything**. Hyperliquid perp fees are **0.015% maker / 0.045% taker** ([Hyperliquid fees](https://feeedge.com/exchanges/hyperliquid)). Round trip = **3 bps maker-maker, 9 bps taker-taker**. Any signal whose gross edge per trade is <5 bps is dead before you start — that single inequality kills most 1-minute and 15-minute crypto microstructure edges.

---

## 1. Funding-rate / cash-and-carry on perpetuals

### 1.1 The headline Sharpe is real but is a decayed artifact

| Source | Universe / window | Result |
|---|---|---|
| [Christin, Routledge, Soska, Zetlin-Jones 2023 (CMU)](https://gerbil.life/papers/CarryTrade.v1.0.pdf) | Binance BTC/ETH + 16 coins, 2020-08-11 → 2023-06-23, 8h funding | Long-spot/short-perp carry **Sharpe 8.76** (BTC USDT-margined), **4.93** (coin-margined), **7.33** (ETH USDT). Median funding = **0.010%/8h ≈ 11%/yr**. Mean basis ≈ 0. |
| same | Sub-periods | **Epoch 1** (Aug'20-Apr'21) Sharpe 17.0 → **Epoch 5** (May'22-Jun'23) Sharpe **1.31**. High-leverage era (to 2021-07-23) BTC 14.3 / ETH 13.1; post-leverage-cut BTC 7.05 / ETH 5.92. |
| [BIS WP 1087 (Schmeling, Schrimpf, Todorov 2023)](https://www.bis.org/publications/working-paper-1087-crypto-carry) | BTC/ETH perps + dated futures, cross-venue | Carry averages **>10% p.a.**, up to **60% p.a.**; driven by retail trend-chasing leverage demand + scarcity of arb capital. **High carry predicts future price crashes.** |
| [Vine 2026, "Crypto Carry: The Funding-Rate Cross-Section"](https://bryanvine.github.io/alpha-research/paper2.html) | 30 Binance USD-M perps, 112,853 funding obs, 2023-01 → 2026-05 | Level harvest: **+5.6%/yr net full-sample, decaying to NEGATIVE by 2026** (median annualized funding: +7.3% '23 → +13.4% '24 → +2.8% '25 → +0.6% '26). The "Sharpe 8.5" is a **smooth-signal artifact** — funding's near-zero variance inflates mean/SD while omitting the basis/liquidation/de-peg tail. |
| [santzmr, funding-rate-arbitrage (published repo)](https://github.com/santzmr/funding-rate-arbitrage) | BTCUSDT Binance, 3,912 obs, 2023-01 → 2026-07 | Funding is stationary (ADF −5.13), AR(1) φ=0.81, **half-life 1.11 days**. Funding **does NOT predict forward returns** (8h t=−0.78; 1d t=−0.23; 7d t=0.36). Delta-neutral strategy: **−1.52% total over 3.5 yrs** at taker fees (33 trades, 21.2% win rate); **+5.20% with zero fees**; best maker-fee cell **+3.57%**. |

### 1.2 The one carry formulation that survives costs

[Vine 2026](https://bryanvine.github.io/alpha-research/paper2.html): **cross-sectional** carry — dollar-neutral, long the bottom funding tercile / short the top tercile of *perps*, weekly rebalance, 6 bp/side:

- In-sample net Sharpe **0.71** (gross 0.90)
- **Purged walk-forward OOS Sharpe 0.39**
- Deflated Sharpe 0.63; **PBO 0.81** (configs are statistically indistinguishable — expect 0.4, not 1.5)
- **All 36 configs positive** (0.58–1.5); robust to dropping any single coin
- **Max drawdown −35%**; survived the Oct-2025 cascade flat (+1.7%) because it is dollar-neutral
- Funding *level* barely predicts price: pooled rank-IC of trailing funding vs forward 7d return = **−0.005 (t=−0.89, n=1,240)** — the edge is harvested funding spread + crowded-long mean reversion, not a price forecast

### 1.3 Minimum viable implementation

**Data (all free, no key):**

Hyperliquid — `POST https://api.hyperliquid.xyz/info`:
```
{"type":"fundingHistory","coin":"BTC","startTime":<ms>,"endTime":<ms>}
  -> [{coin, fundingRate, premium, time}, ...]

{"type":"metaAndAssetCtxs"}
  -> universe meta + per-coin {funding, premium, openInterest, markPx,
     oraclePx, midPx, dayNtlVlm, prevDayPx}

{"type":"predictedFundings"}
  -> cross-venue funding (HlPerp / BinPerp / BybitPerp) + nextFundingTime
```
Binance public (no key):
- `GET /fapi/v1/fundingRate?symbol=BTCUSDT&limit=1000` (paginate on `startTime`)
- `GET /fapi/v1/premiumIndex` and `GET /fapi/v1/premiumIndexKlines` (the actual premium index — do **not** reconstruct from close-to-close basis; that mismatch is a documented bug in the santzmr repo)
- `GET /fapi/v1/klines` (perp), `GET /api/v3/klines` (spot)
- `https://data.binance.vision/` bulk archive for 1m klines and historical metrics dumps

**Critical Hyperliquid mechanic** ([Hyperliquid funding docs](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/funding)): the published rate is an **8-hour rate, but funding is paid HOURLY at 1/8 of that rate**. Premium is sampled every 5 seconds and averaged over the hour; interest component defaults to 0.01%/8h; capped at 4%/hour. This means (a) HL funding is a much smoother, finer-grained stream than Binance's 8h step function — good for signals, bad for per-notional yield comparisons; (b) **Binance percentile thresholds do NOT transfer directly** to HL rates.

**Minimum loop:** one call per coin per hour → append to a local parquet of `(ts, coin, fundingRate, premium, oraclePx, markPx, openInterest, dayNtlVlm)`. That one table serves items 1, 2 and 3 of this report.

### 1.4 Failure modes / decay
- The level carries ~11%/yr only because 0.01% is the exchange's *default interest component*; it has compressed to ~0.6% median annualized.
- Funding-only backtests omit the real risk: basis blow-outs, forced liquidation of the "delta-neutral" book, stablecoin de-pegs. The [Oct-2025 cascade liquidated delta-neutral books industry-wide](https://bryanvine.github.io/alpha-research/paper2.html).
- Exchange counterparty risk: the CMU paper computes that a **30-40%/yr exchange bankruptcy probability** would knock an 8.76 Sharpe down to ~0.3. On Hyperliquid this is a *smart-contract/ADL* risk, not a custody risk, but it is not zero.
- **Execution is the whole game**: taker fees turn a thin positive into a loss; maker fees flip it positive. Same conclusion from two independent sources.

---

## 2. Liquidation cascades and post-liquidation mean reversion

### 2.1 There is NO reliable cascade predictor — this is settled

[Garcia Seuma 2026, arXiv:2607.27070](https://arxiv.org/abs/2607.27070) studied **7 major BTC liquidation cascades (2022–2025)**, including the record $19B event of 2025-10-10, using 1-minute klines from `data.binance.vision` and 5-minute OI/positioning/taker-flow metrics, sweeping **39 analysis configurations per variable per event**:

- **No variable is event-invariant.** The state variable carrying the signature moves with the crash type.
- **Rolling variance rises before nearly every variable in every event** — and also in ordinary regimes. It is **non-discriminating**. (Directly kills "vol is rising → cascade coming".)
- Price lag-1 autocorrelation carries the signature in **5 of 7** events (0.67–0.85 of configs) and is absent in exactly the **two sudden-news tariff shocks** (Feb-2025: 0.03; Oct-2025: 0.10). Candidate two-type structure: endogenous-buildup vs exogenous-shock.
- The **only** placebo-tested regularity: **taker buy/sell ratio variance *compresses*** before all 6 cascades with data (median τ −0.13 to −0.44), 300-onset placebo Fisher-combined **p≈5×10⁻⁶**, sign test p≈0.014. But 2 of 6 events individually overlap the null — a **population-level precursor, not a per-event alarm**.
- **Data constraint:** Binance's intraday `liquidationSnapshot` dumps are **discontinued** — free intraday liquidation microdata is not available at that resolution. You observe *consequences* (OI, aggressor flow), not liquidations.

### 2.2 What IS tradable: the post-cascade regression

[Lim 2026, JFDA 1(2)](https://journals.lincoln.ac.nz/index.php/JFDA/article/download/1395/965/3881) — Hyperliquid's own public L2 archive, BTC/ETH/SOL/XRP/DOGE, 531,305 minute observations across a 92-day window centred on 2025-10-10:

**Pre-event baselines (worth memorising):**

| Asset | Median spread (bps) | Median inside depth (USD) |
|---|---|---|
| BTC | 0.088 | 1,825,661 |
| ETH | 0.238 | 1,400,559 |
| SOL | 0.467 | 444,653 |

**Cascade anatomy (all hours UTC, 2025-10-10):** hours 00–14 = normal (spread 0.37–0.40 bps). Hour 15 first elevation. **Hour 21 peak: median spread 9.376 bps, p95 87.476 bps, max 241.819 bps, median realised vol 150.62 bps (30× normal).** Hour 22: 1.709 bps. Hour 23: 1.080 bps. **The entire dislocation lived inside ~3 hours.**

**Recovery is two-regime:**
- *Spread* recovers fast: by day 23, BTC 1.07×, DOGE 1.06×, ETH 1.13×, XRP 1.14×, SOL 1.19× of pre-event baseline.
- *Depth* never recovers: BTC 0.93×→0.77×, ETH 0.88×→0.79×, DOGE 0.97×→0.83× over three weeks; at 30 days BTC/ETH depth is **−38% / −42%**.

**Operational consequence:** a tight quoted spread post-cascade *lies* about liquidity. If you trade cascade-regime signals, size to **inside depth**, not to spread, and use limit orders only. A market order at hour 21 pays 87+ bps.

### 2.3 Edge size and decay for the reversal trade

The most rigorous short-horizon measurement is [Kitron & Wengrowicz 2026, arXiv:2608.21888](https://arxiv.org/html/2608.21888v1) — 183 Binance pairs vs 187 US stocks, identical walk-forward protocol:

- Crypto 15-min directional reversal is **pervasive**: 90% of 183 crypto pairs FDR-significant vs **2.7%** of 187 US stocks. Class-mean OOS AUC gap **+0.031** (95% CI +0.027,+0.035); +0.022 on non-flat rescorings; **+0.011** with both artifact adjustments applied simultaneously.
- BTC AUC 0.533, ETH 0.538, XRP 0.536, SOL 0.529 (independent-venue refetch).
- **The signal is in signs, not magnitudes**: lag-1 *return* autocorrelation is ≈0 on majors, but the **sign-flip rate rises monotonically from 50.2% → 53.0%** across deciles of the preceding move's size |r_{t−1}|.
- **It concentrates after taker-flow-driven moves**: flow-driven vs flow-opposed flip-rate difference **+0.021** (CI 0.015, 0.026); OOS AUC 0.540 after flow-driven vs 0.519 after flow-opposed. Net book depth consumed conditions **nothing**.
- **Horizon decay is fast**: crypto mean AUC 0.536 (15m) → 0.521 (1h) → **0.496 (4h)**. Gone by 4 hours.
- **It does not survive cost**: gross edge peaks near **1.3 bps/trade** against the cheapest 5 bps spot round-trip. Median pair earns 0.46 bps at τ=0.02. At 5-minute bars it gets *worse* (0.15 bps) because frequency shrinks each opportunity faster than it shrinks cost. **Not one of 183 pairs clears even the 5 bps maker band.**
- Six-month post-sample holdout attenuates the gap from +0.031 to **+0.020**; ~77% of the attenuation is genuine decay on a fixed universe.

**Verdict for your system:** at 1h-2h cadence the reversal has *faded* on majors (AUC ~0.52 at 1h, ~0.50 at 4h), and the raw edge is below your fee floor. The exception is **conditional**: after an unusually large, flow-driven move (i.e. a cascade), the same mechanism produces a much larger displacement. That — not a standing reversal strategy — is where to look.

**Adjacent calendar effect with real evidence:** [Weiss, Gaudiosi et al. 2026, Finance Research Letters 107](https://www.sciencedirect.com/science/article/pii/S1544612326008688) document a **statistically and economically significant intraday BTC return reversal around Deribit option expiration**, concentrated on days with elevated at-the-money open interest and high cumulative dealer gamma exposure, implying **~USD 50M/yr of wealth transfer**. Expiry is monthly (last Friday, 08:00 UTC). Deribit's public API is free and provides the option chain needed to compute gamma exposure.

### 2.4 Minimum viable implementation (the *responder*, not the predictor)
Trigger candidates computable from free data:
- 1-min/1h return < −3σ (rolling 30d σ), **and**
- taker-buy/sell ratio variance compression over trailing 24h (the one placebo-tested precursor), **and**
- OI drop > 10% within 2h (from `metaAndAssetCtxs` polling or Binance `openInterestHist`), **and**
- funding percentile ≤ 5th

Then: **post only limit bids** at −1σ/−2σ/−3σ ladder into the dislocation, sized to current inside depth (poll `l2Book`), exit on mean reversion to VWAP-of-the-cascade or after N hours. Do **not** try to short the cascade.

**Free OI history:** [XOOMAR open-interest API](https://xoomar.com/markets/api/open-interest) — `GET /api/markets/open-interest/{slug}?period=1h|1d&from=&to=`, Binance hourly since 2021, last 6 months free without a key, also returns global long/short ratio and top-trader ratio. Alternatively Binance `GET /futures/data/openInterestHist`.

**Failure modes:** the effect decays fast (hours, not days); sample size for true cascades is ~1-3 events/year, so you will have essentially **no statistical power** on your own out-of-sample record; your fills will be at the worst possible moment relative to adverse selection unless you use maker-only posts and accept non-fill risk.

---

## 3. Time-series momentum / trend following on 1h-4h bars

### 3.1 The strongest published crypto TSMOM evidence

[Bui & Nguyen 2026, arXiv:2602.11708 "AdaptiveTrend"](https://arxiv.org/html/2602.11708v1) — 150+ Binance Futures perpetual contracts, 6h OHLCV, IS 2021 / **OOS 2022–2024**, cost model: 4 bps taker + size-dependent slippage + rolling 8h funding:

| Strategy | Ann. Ret | Ann. Vol | **Sharpe** | MDD |
|---|---|---|---|---|
| AdaptiveTrend 70/30 | 40.5% | 16.8% | **2.41** | −12.7% |
| AdaptiveTrend 50/50 | 34.2% | 15.1% | 2.12 | −14.3% |
| Vol-Scaled TSMOM | 22.8% | 10.0% | 1.83 | −16.1% |
| TSMOM-1M | 18.4% | 21.3% | 0.65 | −34.8% |
| TSMOM-3M | 15.1% | 19.7% | 0.54 | −38.2% |
| EW buy-and-hold top-20 | 8.3% | 52.1% | 0.07 | −72.4% |
| BTC buy-and-hold | 12.6% | 48.7% | 0.17 | −64.1% |

**Timeframe comparison — the key table for you (net of 4 bps):**

| TF | Sharpe | MDD | Trades/month | Turnover |
|---|---|---|---|---|
| H1 | 1.54 | −21.3% | 847 | 412% |
| **H4** | **2.08** | −15.6% | 213 | 186% |
| **H6** | **2.41** | −12.7% | 142 | 134% |
| H8 | 2.18 | −14.1% | 108 | 112% |
| H12 | 1.91 | −16.8% | 76 | 87% |
| D1 | 1.63 | −19.4% | 41 | 52% |

This is an **interior optimum**: H1 and H4 lose to turnover/costs; H8+ miss short-lived crypto momentum. The H6 optimum "aligns naturally with the 4-times-daily funding cycle."

**Cost sensitivity:** 0 bps → Sharpe 2.87; **4 bps → 2.41**; 8 bps → 2.01; **12 bps → 1.62**. Stays above 2.0 up to 8 bps.

**Documented parameter plateaus:** ATR multiplier **α ∈ [2.0, 3.5]** and long-allocation **λ ∈ [0.60, 0.80]** both show a broad plateau, optimum α≈2.5. Ablation: dynamic trailing stop adds **+0.73 Sharpe** and −9.7pp MDD; removing monthly parameter optimisation drops Sharpe 2.41 → **1.34**; removing the rolling-Sharpe selection filter → 1.92; removing the market-cap filter → 2.05.
Regime-conditional: bull SR 3.42, sideways 1.87, **bear −0.31**.
Capacity: ~$50M long leg; **~$5-10M short leg** before slippage >10 bps.

> ⚠️ **Read this sceptically.** The monthly re-optimisation grid-searches (θ, α, L) per asset on the *preceding month* and then *selects* assets by whether the optimised Sharpe cleared 1.3 (long) / 1.7 (short). That is a selection-heavy design on a 2022-2024 sample that was strongly trending. The ablation itself confesses that fixed parameters give Sharpe 1.34 — i.e. **more than half the headline result comes from the adaptive layer**, which is exactly the layer most prone to overfitting. Do not copy the monthly grid search.

### 3.2 The honest, deflated-Sharpe counterweight

[pooriag/crypto-strategy-backtest](https://github.com/pooriag/crypto-strategy-backtest) — walk-forward, BTC+ETH equal-weight, daily bars, **2018-01 → 2026-05**, 10 bps fee + 5 bps slippage on every unit of turnover, stationary block bootstrap + **deflated Sharpe** (Bailey & López de Prado):

| Strategy | CAGR | Sharpe | MDD | p vs B&H | Sharpe @2× costs |
|---|---|---|---|---|---|
| Buy & hold | 29.3% | 0.72 | −81.4% | – | 0.72 |
| Momentum | 22.1% | 0.65 | −72.8% | 0.65 | 0.52 |
| Momentum + vol target | 25.5% | **0.91** | −50.7% | 0.24 | **0.46** |
| MA crossover | 27.1% | 0.76 | −55.9% | 0.47 | **0.74** |
| MA crossover + vol target | 17.3% | 0.69 | **−42.9%** | 0.57 | 0.66 |

Findings, verbatim in spirit:
1. **None of the rules beats buy-and-hold on risk-adjusted return with any confidence** — best paired-bootstrap p = 0.24; every 95% CI for the Sharpe difference straddles zero. "Eight years of daily crypto data is not enough to tell a Sharpe of 0.9 from 0.7."
2. What the rules **do reliably** is **cut drawdowns**: −81% → −56% (MA) or −43% (MA+vol target).
3. **The best-looking result is the most fragile**: momentum+vol-target (top Sharpe 0.91) **halves to 0.46** with 2× costs or one extra day of execution delay. The plain MA crossover barely moves (0.74→0.79).
4. **"Optimal" parameters are unstable**: walk-forward picked BTC momentum lookbacks anywhere from **14 to 270 days** across half-year folds.

### 3.3 Supporting cross-sectional evidence
[Liu, Tsyvinski & Wu 2022, *Journal of Finance* 77(2)](https://economics.yale.edu/sites/default/files/2022-10/LiuTsyvinskiWu2019%20COMMON%20RISK%20FACTORS.pdf): crypto momentum is one of the three factors that capture cross-sectional crypto returns. Quintile spreads: **1-week 2.7%, 2-week 3.3%, 3-week 4.1%, 4-week 2.5%** per week. (Cross-sectional, small-coin heavy — not directly portable to BTC/ETH/SOL.)
[Risk-managed momentum in crypto](https://www.sciencedirect.com/science/article/pii/S1544612325011377): Barroso–Santa-Clara risk management lifts average weekly returns 3.18% → 3.47% and annualized Sharpe; survives costs, subsamples and horizon combinations.

### 3.4 Minimum viable implementation
- Signals: breakout (Donchian L ∈ {24,48,96}h) **and** EMA(12/48) crossover **and** ROC sign; ATR(24) trailing stop with α ∈ [2.0,3.5].
- **Aggregate, don't select.** Equal-weight the signals; vol-target the *portfolio* to 30-40% annualized (not each leg).
- **Fix parameters ex ante.** Do not re-optimise monthly. Pick α=2.5 and a single lookback from the middle of the plateau.
- Universe: BTC/ETH/SOL only (capacity is not an issue at small capital, and it removes the survivorship problem entirely).
- Execution: **maker-only posts** on Hyperliquid (1.5 bps/side) — this alone is worth ~0.3-0.6 Sharpe on a 1-2h cadence vs taker.

### 3.5 Failure modes / decay
- Long-biased crypto beta: any long-biased trend system is 80%+ correlated with just holding crypto.
- Parameter instability is *documented*, not hypothetical (14→270 day lookback drift).
- Regime-conditional: AdaptiveTrend reports bear-market Sharpe **−0.31**.
- The cost plateau: the whole thing dies above ~10-12 bps/side. Never trade this at taker fees on a 1h cadence.

---

## 4. Volatility regime / breakout systems

### 4.1 Documented parameter plateaus
The only well-specified plateau in the crypto literature is from [AdaptiveTrend](https://arxiv.org/html/2602.11708v1): ATR multiplier **α ∈ [2.0, 3.5]** and long-allocation **λ ∈ [0.60, 0.80]** — a broad, flat optimum with the peak at α=2.5. Timeframe plateau: **H4–H8** (Sharpe 2.08–2.41), with H1 and D1 both clearly worse (1.54, 1.63).

### 4.2 Volatility targeting
- [SSRN 5090097, "Adaptive Risk Allocation in Crypto Markets"](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=5090097): volatility scaling "increases Sharpe ratios and generates abnormal returns in certain strategies, particularly…" — positive but heterogeneous across strategies.
- [pooriag repo](https://github.com/pooriag/crypto-strategy-backtest): vol targeting cut MDD from −73% to −51% and had the top Sharpe (0.91) — **but the gain was the single most cost-/delay-fragile result in the study**.
- [Moreira & Muir vol-managed portfolios](https://quantdecoded.com/en/volatility-targeting-scaling-risk-for-better-returns) is the theoretical anchor; it is a *risk* improvement first and a *return* improvement second.

**Honest read:** vol targeting in crypto is a robust **drawdown** tool and a **fragile return** tool. Use it for sizing, not as an alpha claim.

### 4.3 Breakout specifics and pitfalls
- A widely-cited practitioner config is the **20-period Donchian breakout on 4H** — consistent with the H4-H6 optimum, but I found **no primary walk-forward evidence** for it; treat it as folklore that happens to sit in a plausible part of the parameter space.
- Generic volatility-breakout rules are near-worthless on traditional assets: [quantifiedtrader.com](https://quantifiedtrader.com/backtest/strategies/volatility-breakout/) reports **average Sharpe 0.09** across 20 symbols. The edge, if any, is regime-conditional, not in the rule.
- **The documented pitfalls:**
  1. **Whipsaw in low-vol chop** — the 2023 consolidation phase is the classic failure window; AdaptiveTrend's sideways-regime Sharpe is 1.87 but its win rate drops to 47.8%.
  2. **Breakouts cluster at the same time as cascades**, so the stop you set is the stop that gets run. Use ATR-scaled stops, never fixed-percent.
  3. **Trading the *short* leg of a breakout is asymmetric** — AdaptiveTrend needs a *higher* Sharpe threshold for shorts (1.7 vs 1.3) precisely because of the structural bullish drift.
  4. **OI-confirmed breakouts vs price-only**: a breakout accompanied by rising OI (new positions) is different from one on falling OI (position closing). This is testable with free data (`metaAndAssetCtxs` every 5 min) and I found **no published crypto study** doing it — which is either an opportunity or a sign it doesn't work.

---

## 5. Intraday / session effects — what is real vs folklore

**Verdict: mostly folklore. Be aggressively sceptical.**

### 5.1 What the data says
| Claim | Evidence | Verdict |
|---|---|---|
| Time-of-day effects in BTC returns | [Baur et al. 2019, *Finance Research Letters* 31:78-92](https://ideas.repec.org/a/eee/finlet/v31y2019icp78-92.html) — 15M+ observations, 7 exchanges: "time-specific anomalies in returns **but no persistent effects across time**." | **Folklore.** |
| Day-of-week effects | [FRL 2026, S1544612326011621](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6776934): using hourly data on 4 active + 8 less active coins — "these patterns are **not persistent daily phenomena**"; the apparent DoW effect is *driven by* (i.e. an artifact of) the intraday composition of daily bars. | **Folklore.** |
| Session liquidity variation | [Lim 2026](https://journals.lincoln.ac.nz/index.php/JFDA/article/download/1395/965/3881): on Hyperliquid, median quoted spreads vary by only **7% across UTC hours** and **6% across days of the week**. "The flatness is itself an institutional feature of continuous global trading without cohort handovers." | **No liquidity session edge exists on this venue.** |
| Intraday momentum (first half-hour → last half-hour) | [Shen et al. 2022, *Financial Review*](https://onlinelibrary.wiley.com/doi/abs/10.1111/fire.12290): first half-hour **positively predicts** last half-hour BTC return; strongest in the highest-volume/most-volatile sessions. [Wen, Bouri, Xu, Zhao 2022, *NA J Econ & Finance* 62](https://www.sciencedirect.com/science/article/pii/S1062940822000833): BTC shows **both intraday momentum AND reversal**; patterns change with large intraday jumps, **FOMC announcements**, and liquidity levels. | **Real but conditional, and it's a 30-minute bookend effect — not a 1h-2h cadence edge.** Note Shen uses *volume* as the "trading time" proxy, so it is not a fixed clock. |
| Funding-hour drift | I found **no rigorous public evidence** that price systematically drifts into or out of the 8h funding stamp. The financial press frames funding timing as an execution-*cost* / rebalancing issue, not a return anomaly. The one funding-clock result with real statistics is the extreme-negative-funding → 24h return effect (item 1/2 — see below), which is about *funding level*, not *funding time*. | **Unproven. Do not trade the clock.** |
| Deribit option expiry reversal | [Weiss, Gaudiosi et al. 2026, FRL 107](https://www.sciencedirect.com/science/article/pii/S1544612326008688): statistically and economically significant intraday BTC reversal around Deribit expiry, concentrated on days with high ATM open interest and high cumulative gamma exposure; **~USD 50M/yr** wealth transfer. | **Real calendar effect with primary evidence.** Monthly, ~12 events/yr. Deribit's public API is free. |
| FOMC / CPI announcement windows | implied by [Wen et al. 2022](https://www.sciencedirect.com/science/article/pii/S1062940822000833) (patterns change on FOMC release days); [AdaptiveTrend](https://arxiv.org/html/2602.11708v1) notes the H6 interval "avoids mid-funding-period noise" | **Conditional, event-driven — testable with a free economic calendar, but low event count.** |

### 5.2 What to actually do
1. **Delete any time-of-day filter from the signal layer.** On a 24/7 venue with 7% cross-hour spread variation there is nothing to harvest.
2. If you want a calendar edge, the two with real evidence are (a) **Deribit monthly options expiry** (gamma-driven, needs option OI data — free from Deribit's public API) and (b) **macro announcement windows** (FOMC/CPI). Both are low-frequency and should be *risk overlays* (widen stops, reduce size) before they are *entry signals*.
3. **Use session/flatness evidence for cost planning, not for alpha.** The "spreads are flat 24/7" fact means your execution schedule can be arbitrary — a genuine operational advantage, and it means you should **schedule rebalances at low-OI-change hours** (e.g. 03:00-05:00 UTC) rather than around US open, purely to reduce adverse selection.

---

## 6. LLM / sentiment-driven signals

### 6.1 The headline equity result

[Kirtac & Germano 2024/2025, arXiv:2412.19245, "Sentiment trading with large language models"](https://arxiv.org/html/2412.19245v1) — 965,375 US financial news articles from Refinitiv, 2010-01-01 → 2023-06-30:

| Model | Directional accuracy (3-day) | L-S Sharpe (net 10 bps) | Mean daily ret | MDD |
|---|---|---|---|---|
| **OPT (GPT-3-based, 2.7B)** | **0.744** | **3.05** | 0.55% | −18.6% |
| BERT (345M) | 0.725 | 2.11 | 0.45% | −22.0% |
| FinBERT | 0.722 | 2.07 | 0.39% | −23.8% |
| Loughran-McDonald dictionary | 0.501 | 1.23 | 0.22% | −38.3% |
| VW market portfolio (reference) | – | 1.45 | 0.35% | −31.9% |

Regression of next-day return on LLM score: OPT coefficient **0.274 (t=5.37)**, **within-R² = 0.021**. Aug-2021 → Jul-2023 long-short OPT returned **+355%** vs ~1% for market portfolios.

### 6.2 Why you should discount this heavily
1. **Label leakage by construction.** The sentiment labels are defined as the *sign of the aggregated 3-day forward excess return* of the same stock. The model is trained to predict the thing the strategy trades on. "74.4% accuracy" is therefore not an information coefficient — it is an in-sample fit to the evaluation target, reported on a 20% random split (not a time split).
2. **The realistic IC is far smaller.** `within-R² = 0.021` implies a much lower practical IC once the leakage is removed; equity news-sentiment ICs after proper time-split evaluation generally sit at ~0.01-0.05 at daily horizons.
3. **Paid data.** Refinitiv news is licensed. Your free RSS/newswire feed is a different, much noisier, lower-coverage, higher-latency sample.
4. **Short headline window.** The +355% figure spans only 24 months of a bull market.
5. **Universe mismatch.** 6,214 US firms, value-weighted — idio news has a *cross-section* to rank against. BTC/ETH/SOL do not.

### 6.3 Crypto-specific LLM sentiment: no cost-surviving result exists in public
- [MDPI 2024, "LLMs and NLP Models in Cryptocurrency Sentiment Analysis: A Comparative Classification Study"](https://www.mdpi.com/2504-2289/8/6/63) — classification accuracy only; **no published net-of-cost Sharpe.**
- [Springer 2026, "News sentiment analysis using ChatGPT for Bitcoin price dynamics"](https://link.springer.com/article/10.1186/s40537-026-01392-x) — ChatGPT-derived sentiment indicators enter regressions that "affect Bitcoin returns and volatility." In-sample explanatory power, **not a tradable strategy, not net of costs.**
- [Springer 2026, GPT-4 for crypto news sentiment detection](https://link.springer.com/chapter/10.1007/978-3-032-10202-7_32) — classification benchmark.
- I found **no** published crypto-LLM-sentiment strategy with a cost-surviving out-of-sample Sharpe.

### 6.4 Survival at 1-4h horizons — the arithmetic
Coin-specific headlines for BTC/ETH/SOL are dominated by **macro** news (FOMC, CPI, ETF flows, exchange events), which hits *all three simultaneously* and is priced within seconds. Your free RSS pipeline will be **minutes to hours** behind a machine-readable feed. At a 1h-2h cadence, with a 3 bps maker round trip, you need an expectancy above roughly **+5-8 bps per event** to clear noise. News-sentiment ICs of 0.01-0.05 at hourly horizons translate to roughly **1-10 bps** of conditional expected return for a typical headline — i.e. **borderline to below your cost floor**, before accounting for the fact that the biggest moves are already gone.

### 6.5 Fear & Greed: a specific trap
- **API is genuinely free and no-key:** `GET https://api.alternative.me/fng/?limit=0&format=json` returns the full daily history with `value`, `value_classification`, `timestamp`. ([docs](https://alternative.me/crypto/api/))
- **But it is daily-published and mechanically endogenous.** The index blends market volatility, momentum/volume, dominance, search trends and social activity ([ScienceDirect, "Do bitcoin returns move sentiment?"](https://www.sciencedirect.com/science/article/pii/S305070062600006X) explicitly flags that "some components are directly tied to price"). Several of its inputs are functions of the return you're trying to predict.
- The academic literature is mixed and mostly in-sample; ARDL/ECM studies that find significance at monthly horizons ([Huang & Xu](https://pdfs.semanticscholar.org/f27a/b4c54e6969e5a3868cfa1282d5e879332e59.pdf)) do not imply an hourly tradable edge.
- **It cannot be updated more than once/day, so it is structurally incapable of driving a 1h-2h system.** Use it at most as a slow-veto/regime label, and expect nothing.

---

## 7. SHORTLIST — top 3 edges for THIS system

Ordered by (evidence strength ÷ implementation cost), for BTC/ETH/SOL perps, Hyperliquid, free data, Python, 1h-2h cadence, small capital.

---

### 🥇 #1 — Extreme-negative-funding long (24h horizon)

**One-line thesis.** When funding on a major perp prints in the bottom decile of its own trailing 180-day distribution, the next 24 hours have a positive mean return of ~+50 bps. This is the single best-documented, cheapest-to-implement, cadence-compatible edge in this report.

**Evidence strength — strongest of the three.**
[Memon, Anklesaria-Dalal & Mishra 2026](https://www.aijmr.com/papers/2026/4/1493.pdf), Binance BTCUSDT, Sep-2019 → Aug-2026, 7,580 raw funding observations → 7,255 after a 300-observation / 180-day warm-up, classified by **ex-ante mid-rank percentile** within the preceding 180 days, aligned to 15-minute spot bars:

| Horizon | N | Mean ret | Median | % positive | t p | Wilcoxon p | Binomial p |
|---|---|---|---|---|---|---|---|
| Extreme-negative 15m | 867 | −0.014% | 0.008% | 51.33% | 0.364 | 0.588 | 0.455 |
| Extreme-negative 1h | 867 | +0.019% | −0.009% | 49.02% | 0.460 | 0.673 | 0.587 |
| Extreme-negative 4h | 867 | +0.054% | −0.014% | 49.02% | 0.249 | 0.545 | 0.587 |
| Extreme-negative 8h | 867 | +0.133% | +0.048% | 52.25% | 0.072 | 0.036 (fails FDR) | 0.197 |
| **Extreme-negative 24h** | **867** | **+0.506%** | **+0.219%** | **55.13%** | **2.3e-5** | **1.03e-4** | **0.0028** |
| Extreme-positive 24h | 649 | +0.094% | −0.008% | 49.77% | 0.463 | 0.597 | 0.937 |

All three tests **survive FDR adjustment** (adj. p ≈ 0.00023 / 0.00103 / 0.0278). Categorical HAC regression vs the middle state, controlling for the preceding 4h return: **β = +0.491 pp (HAC p = 0.00155)**; the positive tail is +0.079 pp and insignificant (p=0.647). **Robust in all three non-overlapping (every-third-settlement) phases:** +0.516% (p=0.0114), +0.406% (p=0.0379), +0.604% (p=0.0066). The effect is concentrated in the **negative** tail — positive funding shows no comparable pattern. Authors' own caveat: no costs, leverage, liquidation or slippage modelled; "informational," not "a profitable trading strategy."

**Data requirements / exact endpoints.**
- HL: `POST https://api.hyperliquid.xyz/info` `{"type":"fundingHistory","coin":"BTC","startTime":...,"endTime":...}` (paginate backwards; history from HL launch) and `{"type":"metaAndAssetCtxs"}` for live funding/OI/mark/oracle.
- Binance: `GET /fapi/v1/fundingRate?symbol=BTCUSDT&startTime=&limit=1000` for the longer 8h history (back to 2019).
- **Critical:** HL pays funding **hourly at 1/8 of the 8h rate** ([HL docs](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/funding)) — so build the percentile on a **rolling 180-day (≈4,320 hourly) window of hourly HL rates**, not on Binance 8h rates. Verify empirically whether the decile-10 threshold on hourly rates corresponds to the same economic state as decile-10 on 8h rates.

**Minimum viable implementation.**
1. Hourly job: fetch fundingHistory for BTC/ETH/SOL, append to parquet, recompute 180-day mid-rank percentile per coin.
2. Trigger: percentile ≤ 0.10 and fundingRate < 0. **Enter long perp** — flat position size, no leverage beyond 1-2x, **maker limit order at or near mid** (1.5 bps).
3. Hold ~24h (or exit on percentile recovering above 0.5, whichever first).
4. Exits: taker only when the trigger condition resolves; expect ~9 bps on exit. Total round trip ≈ 10.5 bps against a +50 bps mean → gross expectancy ≈ **+40 bps per event**, but see power caveat below.
5. Position size: cap at a fraction of inside depth — BTC $1.8M, ETH $1.4M, SOL $445K at the inside ([Lim 2026](https://journals.lincoln.ac.nz/index.php/JFDA/article/download/1395/965/3881)). At small capital this is a non-issue; use SOL only if size < $50K.

**First experiments (in order).**
1. **Replication on HL's own tape.** Rebuild the 180-day rolling percentile from HL hourly fundingHistory for BTC/ETH/SOL and compute the 15m/1h/4h/8h/24h forward return distribution for the bottom decile. Does the effect exist on a *different venue with a different funding mechanism*? If it does not, stop.
2. **Confounder control.** Regress the 24h forward return on the extreme-negative dummy *and* the preceding 24h and 4h returns. The paper controls only the 4h. If the 24h control absorbs it, you have a plain dip-buy, not a funding effect.
3. **Event-count audit.** Count triggers per year and per regime. If ~10 of 867 events occurred in Oct-2025 and they carry most of the mean, the "edge" is 2-3 episodes. Compute the mean excluding the top 5 and 10 event-days.
4. **Three-coin panel.** Pool BTC/ETH/SOL triggers; compute mean, hit-rate, and a bootstrap CI. This is the number you would actually deploy on.
5. **Cost stress.** Recompute expectancy at 3 bps (maker/maker) and 9 bps (taker/taker) round trip.

**Failure modes / decay.**
- **Low-tier journal.** AIJMR is not a top-tier outlet. Treat +0.506% as an **upper bound** and expect something like +0.15-0.30%.
- **Effective sample size is small.** n=867 looks big, but the events cluster into stress regimes; with mean pairwise correlation of crypto returns ~0.40 ([arXiv:2608.21888](https://arxiv.org/html/2608.21888v1) measured N_eff ≈ 2.5 across 183 pairs), expect **1-3 effectively independent episodes**.
- **You are on the wrong side of a squeeze.** Extreme-negative funding means the crowd is short — you will be early, sometimes by days.
- **Mechanism change.** HL's funding cap is 4%/hour and its premium is sampled every 5s — the distribution is genuinely different from Binance's, so percentile thresholds do not transfer.
- **Crowding.** This is a discrete, easily-detected signal that anyone with the paper can compute.

---

### 🥈 #2 — Vol-targeted slow trend/breakout on 1h-4h bars, BTC/ETH/SOL, maker execution

**One-line thesis.** A structural, cost-plateaued trend system that will not beat buy-and-hold on risk-adjusted return with statistical confidence, but reliably **halves drawdown** — which is the binding constraint for a small account.

**Evidence strength — supported but weaker than it looks.**
- [AdaptiveTrend (arXiv:2602.11708)](https://arxiv.org/html/2602.11708v1): H4 Sharpe **2.08**, H6 **2.41**, vs H1 **1.54** and D1 **1.63** — a genuine interior optimum. ATR plateau α∈[2.0,3.5]. Survives 8 bps costs (Sharpe 2.01).
- [pooriag repo, 8+ yrs, deflated Sharpe](https://github.com/pooriag/crypto-strategy-backtest): **no rule beats B&H with confidence (best p=0.24)**, but MA crossover cut MDD from −81.4% to −55.9% and was **the most cost-robust** (Sharpe 0.76 → 0.74 at 2× costs).
- [Liu/Tsyvinski/Wu 2022 (JF)](https://economics.yale.edu/sites/default/files/2022-10/LiuTsyvinskiWu2019%20COMMON%20RISK%20FACTORS.pdf): crypto momentum is a priced factor at 1-3 week horizons (2.7-4.1% weekly quintile spreads).

**Data requirements.** Free, already in hand: HL `candleSnapshot` / Binance `GET /fapi/v1/klines` for 1h OHLCV; `metaAndAssetCtxs` for OI and funding (to subtract carry on the short leg).

**Minimum viable implementation.**
1. Signals (all computable on 1h bars, no optimisation): Donchian breakout over L∈{24,48,96}h; EMA(12/48) crossover; ROC sign over 24h. **Equal-weight the three** — do not select.
2. ATR(24) trailing stop with **α = 2.5** (middle of the documented plateau; do not tune).
3. **Portfolio** vol target 30-40% annualized, using an EWMA vol estimate on 1h returns, with a no-trade band to suppress whipsaw re-sizing.
4. Universe: BTC/ETH/SOL. Run at **1h cadence** for signal computation, **4h** for rebalance decisions (fewer trades, lower cost, sits in the plateau).
5. Execution: **maker-only limit posts.** This is the single highest-leverage implementation decision — it takes you from 9 bps to 3 bps round trip, which on the AdaptiveTrend cost curve is worth roughly +0.3-0.5 Sharpe.

**First experiments.**
1. **Reproduce the timeframe surface, not the headline.** Run H1/H2/H4/H8/D1 on BTC/ETH/SOL perps, 2023-01 → 2026-xx, fixed parameters (α=2.5, one lookback), 30% vol target, at 3 bps round trip. **Plot the whole surface.** If the H4-H8 plateau isn't there on 3 assets, the H6 result was a 150-coin cross-sectional artifact.
2. **Cost ladder.** Rerun at 3 / 6 / 9 / 12 bps round trip. Find your breakeven.
3. **Parameter stability audit.** Sweep the lookback 12→336 bars and α 1.0→5.0; count how many cells beat buy-and-hold. If <50% do, you're inside the noise.
4. **The counterfactual that matters.** Report MDD for the strategy vs buy-and-hold. That is the deliverable.

**Failure modes / decay.**
- **Long-biased crypto beta.** Genuinely the largest risk: a trend system long BTC/ETH/SOL is mostly a levered long position.
- **Parameter instability is documented, not hypothetical** (14→270-day lookback drift in walk-forward).
- **The AdaptiveTrend headline is untrustworthy.** More than half of its 2.41 Sharpe comes from a monthly grid-search re-optimisation layer (fixed params: 1.34). **Do not copy the adaptive layer.**
- **Regime dependence:** AdaptiveTrend's bear-market Sharpe is −0.31.
- **Cost cliff:** dies above ~12 bps/side.

---

### 🥉 #3 — Cross-sectional funding carry, ~8-12 liquid HL perps, dollar-neutral, weekly

**One-line thesis.** Long the lowest-funding / short the highest-funding perps, dollar-neutral. The only carry formulation I found that survives realistic costs out-of-sample — but it is thin.

**Evidence strength — real, modest, honestly reported.**
[Vine 2026](https://bryanvine.github.io/alpha-research/paper2.html), 30 Binance USD-M perps, 112,853 funding events, 2023-01 → 2026-05, 6 bps/side, purged + embargoed walk-forward:

| | 2023 | 2024 | 2025 | Full IS | **Walk-fwd OOS** |
|---|---|---|---|---|---|
| Net Sharpe | −0.57 | 0.45 | 1.17 | **0.71** | **0.39** |

Deflated Sharpe 0.63 (best config 0.96). All 36 configs positive (0.58–1.5). Robust to dropping any single coin (0.54–0.99). **PBO 0.81** — the honest expectation is **~0.4, not 1.5**. Max drawdown **−35%**. Survived the Oct-2025 cascade at **+1.7%** because dollar-neutral. The edge is **not** the funding level (which decayed to +0.6% annualized); it is relative-value funding dispersion + mild crowded-long mean reversion. Funding barely forecasts price: rank-IC −0.005 (t=−0.89).

**Data requirements.** One `fundingHistory` call per coin per hour, plus OHLCV. ~12 calls/day total. `predictedFundings` gives a cross-venue sanity check.

**Minimum viable implementation.**
1. Universe: 8-12 liquid HL perps (BTC, ETH, SOL + XRP, DOGE, AVAX, LINK, and 4-5 more by `dayNtlVlm`). **Not 3** — a 3-name cross-section has no dispersion.
2. Weekly (or 3-day) rebalance: rank by trailing 7-day sum of hourly funding; long bottom tercile, short top tercile; **dollar-neutral, gross exposure 1.0**.
3. Charge 6 bps/side on realized turnover.
4. Vol-target the factor to ~10% annualized to make the −35% MDD survivable.

**First experiments.**
1. **Reproduce on HL's hourly grid.** HL's finer, smoother funding may make the cross-sectional signal *cleaner* than Binance's 8h step function — or it may mean the dispersion is arbitraged faster. This is a genuine open question and the cheapest experiment in the report.
2. **Degenerate-signal check first.** Flag any coin whose funding has zero variance over a window (the paper's own MATIC→POL trap). Also handle funding-cadence differences.
3. **Decompose the PnL.** Split into (a) harvested funding spread and (b) price spread. If it's all (b), you have a short-term reversal factor, not a carry factor.
4. **Shrink the universe to BTC/ETH/SOL** and re-measure. If the edge vanishes, it came from small-coin dispersion you can't access — that's an important negative result.
5. **Cost sweep 0-15 bps/side** to find the breakeven.

**Failure modes / decay.**
- **−35% drawdown**; short-leg squeeze risk on the high-funding names is exactly the tail that killed delta-neutral books in Oct-2025.
- **PBO 0.81** — you cannot pick a good configuration. Use the middle of the parameter space and expect ~0.4.
- **Only ~3 years of data, single venue, imperfect survivorship** (30-coin universe is today's liquid names).
- **Slow**: 1-2 rebalances/week. It is a diversifier, not a return driver. It will not use your 1h infrastructure.

---

### Honourable mentions (build later, if at all)

**4. Deribit monthly options-expiry gamma reversal.** [FRL 107](https://www.sciencedirect.com/science/article/pii/S1544612326008688) documents a statistically and economically significant intraday reversal concentrated on high-ATM-OI / high-dealer-gamma days, worth **~$50M/yr**. Deribit's public API supplies the option chain free. **~12 events/year** and a multi-hour intraday window — a genuine cadence mismatch with a 1h-2h system, and low capacity. Build as a *risk overlay* (reduce size / widen stops into the last-Friday 08:00 UTC expiry) before you build it as a trade.

**5. Cascade *responder* (not predictor).** Given [Garcia Seuma 2026](https://arxiv.org/abs/2607.27070) settles that no reliable cascade predictor exists, the tradable residue is: on a >3σ 1h move with OI down >10% and funding ≤5th percentile, **post limit bids** in a −1σ/−2σ/−3σ ladder sized to *current inside depth* (not to normal depth — see the [Lim 2026](https://journals.lincoln.ac.nz/index.php/JFDA/article/download/1395/965/3881) depth-contraction finding), exit on reversion to the cascade VWAP. Overlaps heavily with #1. **Power problem:** 1-3 real cascades/year means you cannot statistically validate this on your own record.

**6. Trailing-stock / 183-pair sign reversal.** [arXiv:2608.21888](https://arxiv.org/html/2608.21888v1) is the most rigorous measurement of crypto short-horizon reversal in existence — and its own conclusion is that it does **not** clear 5 bps. At 1h, crypto AUC is ~0.521; at 4h, ~0.496. **Do not build.**

---

## 8. Cross-cutting implementation notes

**Cost model to encode (Hyperliquid):**
```
maker_fee_bps   = 1.5
taker_fee_bps   = 4.5
round_trip_maker = 3.0
round_trip_taker = 9.0
slippage: BTC/ETH ~0.0 bps at the inside (spread 0.088-0.238 bps);
          SOL ~0.3 bps; use depth-aware impact for size > $100K.
```
Known-good free endpoints worth a small Python client:
| Purpose | Endpoint |
|---|---|
| HL funding history | `POST https://api.hyperliquid.xyz/info` `{"type":"fundingHistory","coin":"BTC","startTime":ms,"endTime":ms}` |
| HL live mark/OI/funding/premium | `{"type":"metaAndAssetCtxs"}` |
| HL cross-venue funding | `{"type":"predictedFundings"}` |
| HL candles | `{"type":"candleSnapshot","req":{"coin":"BTC","interval":"1h","startTime":ms}}` |
| HL L2 book | `{"type":"l2Book","coin":"BTC"}` (WS `l2Book` for live) |
| Binance funding | `GET /fapi/v1/fundingRate`, `GET /fapi/v1/premiumIndex`, `GET /fapi/v1/premiumIndexKlines` |
| Binance OI hist | `GET /futures/data/openInterestHist` (or XOOMAR free API, hourly since 2021) |
| Binance bulk 1m klines | `https://data.binance.vision/` |
| Fear & Greed (deprioritise) | `GET https://api.alternative.me/fng/?limit=0&format=json` |
| HL public L2 archive | `s3://hyperliquid-archive` (requester-pays; ~$10 egress for 92 days × 5 assets) |

**Discipline recommendations, given the evidence above:**
1. **Deflated Sharpe + PBO before any deployment.** Two of the three shortlist sources ([Vine](https://bryanvine.github.io/alpha-research/paper2.html), [pooriag](https://github.com/pooriag/crypto-strategy-backtest)) use Bailey/López de Prado explicitly and both report that the headline number shrinks by roughly half. Assume yours will too.
2. **Null models must pass.** Sign-randomised surrogates, shuffled labels, and the degenerate-signal check ([arXiv:2608.21888](https://arxiv.org/html/2608.21888v1) ran 0/370 significant on shuffled labels and 0/14 on sign-randomised surrogates).
3. **Fixed parameters beat tuned parameters** at this sample size — every source that reported both found the tuned version was the fragile one.
4. **Test at 2× costs and +1 bar of execution delay.** Both are cheap and both killed the best-looking result in [pooriag](https://github.com/pooriag/crypto-strategy-backtest).
5. **Maker-only** for anything above ~50 trades/month.

---

## Sources

- [The Crypto Carry Trade — Christin, Routledge, Soska, Zetlin-Jones (CMU, 2023)](https://gerbil.life/papers/CarryTrade.v1.0.pdf)
- [Crypto carry — BIS Working Paper 1087 (Schmeling, Schrimpf, Todorov, 2023)](https://www.bis.org/publications/working-paper-1087-crypto-carry)
- [Crypto Carry: The Funding-Rate Cross-Section — Bryan Vine (2026)](https://bryanvine.github.io/alpha-research/paper2.html)
- [funding-rate-arbitrage — santzmr (published backtest repo)](https://github.com/santzmr/funding-rate-arbitrage)
- [Where does the criticality live? Early-warning signals are event-heterogeneous across seven crypto-perpetual liquidation cascades — Garcia Seuma, arXiv:2607.27070](https://arxiv.org/abs/2607.27070)
- [Two-Regime Liquidity Recovery After a Perpetual Futures Liquidation Cascade: Evidence from Hyperliquid and the October-10th-2025 Event — Lim, JFDA 1(2), 2026](https://journals.lincoln.ac.nz/index.php/JFDA/article/download/1395/965/3881)
- [Short-horizon mean reversion in cryptocurrency markets: a matched cross-market measurement — Kitron & Wengrowicz, arXiv:2608.21888](https://arxiv.org/html/2608.21888v1)
- [Systematic Trend-Following with Adaptive Portfolio Construction — Bui & Nguyen, arXiv:2602.11708](https://arxiv.org/html/2602.11708v1)
- [crypto-strategy-backtest — pooriag (walk-forward, deflated Sharpe, BTC/ETH daily)](https://github.com/pooriag/crypto-strategy-backtest)
- [Extreme Perpetual Futures Funding and Subsequent Bitcoin Returns: Intraday Evidence from Binance — Memon, Anklesaria-Dalal & Mishra, AIJMR 4(4), 2026](https://www.aijmr.com/papers/2026/4/1493.pdf)
- [Sentiment trading with large language models — Kirtac & Germano, arXiv:2412.19245](https://arxiv.org/html/2412.19245v1)
- [Bitcoin option expiration, gamma exposure, and intraday price reversals — Weiss, Gaudiosi et al., Finance Research Letters 107 (2026)](https://www.sciencedirect.com/science/article/pii/S1544612326008688)
- [Intraday return predictability in the cryptocurrency markets: Momentum, reversal, or both — Wen, Bouri, Xu, Zhao, NA J. Econ. & Finance 62 (2022)](https://www.sciencedirect.com/science/article/pii/S1062940822000833)
- [Bitcoin intraday time series momentum — Shen et al., Financial Review (2022)](https://onlinelibrary.wiley.com/doi/abs/10.1111/fire.12290)
- [Bitcoin time-of-day, day-of-week and month-of-year effects in returns and trading volume — Baur et al., Finance Research Letters 31 (2019)](https://ideas.repec.org/a/eee/finlet/v31y2019icp78-92.html)
- [Are day-of-the-week effects in cryptocurrencies real? Intraday evidence — SSRN 6776934 (2026)](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6776934)
- [Common Risk Factors in Cryptocurrency — Liu, Tsyvinski & Wu, Journal of Finance 77(2), 2022](https://economics.yale.edu/sites/default/files/2022-10/LiuTsyvinskiWu2019%20COMMON%20RISK%20FACTORS.pdf)
- [Cryptocurrency market risk-managed momentum strategies — Finance Research Letters (2025)](https://www.sciencedirect.com/science/article/pii/S1544612325011377)
- [Adaptive Risk Allocation in Crypto Markets: Evaluating Volatility Scaling — SSRN 5090097](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=5090097)
- [Do bitcoin returns move sentiment? Evidence from the crypto Fear & Greed Index](https://www.sciencedirect.com/science/article/pii/S305070062600006X)
- [Hyperliquid funding — official docs (hourly payment of 1/8 of the 8h rate)](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/funding)
- [Hyperliquid info endpoint — perpetuals (fundingHistory, metaAndAssetCtxs, predictedFundings)](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/perpetuals)
- [Hyperliquid fees: 0.015% maker / 0.045% taker](https://feeedge.com/exchanges/hyperliquid)
- [fundingHistory — QuickNode Hyperliquid endpoint reference](https://www.quicknode.com/docs/hyperliquid/info-endpoints/fundingHistory)
- [XOOMAR free open-interest API (Binance hourly since 2021)](https://xoomar.com/markets/api/open-interest)
- [LLMs and NLP Models in Cryptocurrency Sentiment Analysis — MDPI Big Data Cogn. Comput. 8(6):63](https://www.mdpi.com/2504-2289/8/6/63)
- [News sentiment analysis using ChatGPT for Bitcoin price dynamics — Springer (2026)](https://link.springer.com/article/10.1186/s40537-026-01392-x)
- [Alternative.me Fear & Greed API](https://alternative.me/crypto/api/)
- [Volatility Breakout backtest across 20 symbols — average Sharpe 0.09](https://quantifiedtrader.com/backtest/strategies/volatility-breakout/)
