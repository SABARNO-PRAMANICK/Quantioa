```
==============================================================================
EXPERIMENT 2 — Vol-targeted slow trend, FIXED parameters, cost ladder
==============================================================================
Params: ensemble(Donchian 24/48/96h, EMA12/48h, ROC24h) | vol target 35% cap 2.0x
        trailing stop 2.5xATR(14) | costs per side 1.5/3.0/4.5 bps

------------------------------------------------------------------------------
TIMEFRAME 1h
   BTC n=62,297  B&H: Sharpe=+0.79 MDD=-77.2% | 1.5bps→S=-0.43 MDD=-72.7% CAGR=-11.6% | 3.0bps→S=-0.93 MDD=-86.0% CAGR=-21.1% | 4.5bps→S=-1.42 MDD=-93.0% CAGR=-29.6%
   ETH n=60,387  B&H: Sharpe=+0.91 MDD=-81.4% | 1.5bps→S=-0.23 MDD=-58.6% CAGR=-7.4% | 3.0bps→S=-0.61 MDD=-74.7% CAGR=-14.9% | 4.5bps→S=-0.99 MDD=-84.6% CAGR=-21.8%
   SOL n=53,379  B&H: Sharpe=+1.07 MDD=-96.8% | 1.5bps→S=+0.06 MDD=-44.7% CAGR=-1.5% | 3.0bps→S=-0.20 MDD=-54.8% CAGR=-7.5% | 4.5bps→S=-0.46 MDD=-65.6% CAGR=-13.1%

------------------------------------------------------------------------------
TIMEFRAME 4h
   BTC n=15,575  B&H: Sharpe=+0.79 MDD=-77.1% | 1.5bps→S=+0.00 MDD=-52.8% CAGR=-2.8% | 3.0bps→S=-0.26 MDD=-65.5% CAGR=-8.6% | 4.5bps→S=-0.51 MDD=-75.3% CAGR=-14.0%
   ETH n=15,098  B&H: Sharpe=+0.92 MDD=-81.2% | 1.5bps→S=+0.16 MDD=-43.5% CAGR=+1.0% | 3.0bps→S=-0.04 MDD=-55.6% CAGR=-3.6% | 4.5bps→S=-0.24 MDD=-65.1% CAGR=-8.0%
   SOL n=13,346  B&H: Sharpe=+1.06 MDD=-96.6% | 1.5bps→S=+0.08 MDD=-42.6% CAGR=-1.1% | 3.0bps→S=-0.05 MDD=-45.5% CAGR=-4.4% | 4.5bps→S=-0.19 MDD=-50.9% CAGR=-7.6%

------------------------------------------------------------------------------
TIMEFRAME 8h
   BTC n=7,788  B&H: Sharpe=+0.79 MDD=-77.0% | 1.5bps→S=+0.49 MDD=-52.4% CAGR=+9.6% | 3.0bps→S=+0.31 MDD=-54.5% CAGR=+4.7% | 4.5bps→S=+0.12 MDD=-56.5% CAGR=-0.1%
        phase stability (3bps): Sharpe +0.05 / +0.37 / +0.50
   ETH n=7,550  B&H: Sharpe=+0.92 MDD=-80.3% | 1.5bps→S=+0.43 MDD=-47.4% CAGR=+7.9% | 3.0bps→S=+0.29 MDD=-49.2% CAGR=+4.2% | 4.5bps→S=+0.15 MDD=-51.2% CAGR=+0.6%
        phase stability (3bps): Sharpe -0.01 / +0.29 / +0.59
   SOL n=6,674  B&H: Sharpe=+1.06 MDD=-96.5% | 1.5bps→S=+0.74 MDD=-22.9% CAGR=+17.3% | 3.0bps→S=+0.64 MDD=-23.9% CAGR=+14.3% | 4.5bps→S=+0.54 MDD=-28.0% CAGR=+11.4%
        phase stability (3bps): Sharpe +0.36 / +1.03 / +0.52

------------------------------------------------------------------------------
PORTFOLIO (equal-weight BTC+ETH+SOL, 4h)
  B&H equal-weight portfolio: Sharpe=+1.03 MDD=-85.9%
  strategy @ 1.5bps/side: mean-asset Sharpe=+0.08  mean CAGR=-1.0%  (worst-asset MDD=-52.8%)
  strategy @ 3.0bps/side: mean-asset Sharpe=-0.12  mean CAGR=-5.5%  (worst-asset MDD=-65.5%)
  strategy @ 4.5bps/side: mean-asset Sharpe=-0.31  mean CAGR=-9.8%  (worst-asset MDD=-75.3%)
```
