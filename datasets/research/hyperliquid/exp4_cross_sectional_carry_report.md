```
==============================================================================
EXPERIMENT 4 — Cross-sectional funding carry (dollar-neutral, weekly)
==============================================================================
coins=12  weeks=177  span 2023-06-04 -> 2026-10-18

Per-coin funding sanity (hourly, annualized %):
    BTC: median= +10.95%  std=   26.14e-6  unique_frac=0.478
    ETH: median= +10.95%  std=   26.68e-6  unique_frac=0.501
    SOL: median= +10.95%  std=   43.32e-6  unique_frac=0.577
    XRP: median= +10.95%  std=   30.77e-6  unique_frac=0.507
   DOGE: median= +10.95%  std=   51.53e-6  unique_frac=0.552
    ADA: median= +10.95%  std=   31.54e-6  unique_frac=0.500
   AVAX: median= +10.95%  std=   42.72e-6  unique_frac=0.526
   LINK: median= +10.95%  std=   38.29e-6  unique_frac=0.397
    LTC: median= +10.95%  std=   29.12e-6  unique_frac=0.426
    BCH: median=  +9.21%  std=   36.21e-6  unique_frac=0.582
    ARB: median= +10.95%  std=   32.86e-6  unique_frac=0.508
     OP: median= +10.95%  std=   42.30e-6  unique_frac=0.498

cut=0.3333333333333333 per side | 3 bps/side | weeks=175
  Sharpe=-0.03  CAGR=-2.86%  MDD=-32.4%  mean/week=-0.0131%
  decomposition: funding=+24.5%  price=-22.8%  costs=-4.0%
  by year: 2023:-32.8% | 2024:+13.5% | 2025:+5.4% | 2026:+11.7%

cut=0.3333333333333333 per side | 9 bps/side | weeks=175
  Sharpe=-0.14  CAGR=-5.12%  MDD=-35.5%  mean/week=-0.0583%
  decomposition: funding=+24.5%  price=-22.8%  costs=-11.9%
  by year: 2023:-34.1% | 2024:+11.3% | 2025:+2.7% | 2026:+9.9%

cut=0.25 per side | 3 bps/side | weeks=175
  Sharpe=+0.02  CAGR=-2.24%  MDD=-32.6%  mean/week=+0.0116%
  decomposition: funding=+29.7%  price=-23.2%  costs=-4.4%
  by year: 2023:-20.1% | 2024:+16.7% | 2025:-7.6% | 2026:+13.0%

cut=0.25 per side | 9 bps/side | weeks=175
  Sharpe=-0.08  CAGR=-4.77%  MDD=-37.7%  mean/week=-0.0387%
  decomposition: funding=+29.7%  price=-23.2%  costs=-13.2%
  by year: 2023:-21.5% | 2024:+14.3% | 2025:-10.7% | 2026:+11.0%

SIDE SPLITS (1/3 cut, 3 bps/side):
  LONG low-funding side: mean/week=+0.6985%  Sharpe=+0.46  total=+122.2%
  SHORT high-funding side: mean/week=-0.7247%  Sharpe=-0.51  total=-126.8%
```
