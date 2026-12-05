```
==============================================================================
VARIANT A — Hyperliquid HOURLY funding (2023-06+) + Binance prices
==============================================================================

[BTC] 29,452 obs  2023-06-01 -> 2026-10-16  funding ann%: median=+10.95 mean=+14.37

[ETH] 29,452 obs  2023-06-01 -> 2026-10-16  funding ann%: median=+10.95 mean=+14.58

[SOL] 29,452 obs  2023-06-01 -> 2026-10-16  funding ann%: median=+10.95 mean=+12.45

------------------------------------------------------------------------------
SCOPE: POOLED   n=88,356
  unconditional mean 24h return      : +0.1064%  (n=76,692)
  bottom-decile mean 24h return      : +0.0805%  (n=8,008)
  bottom-decile median annual funding: -9.69%  (sanity: should be clearly negative)
  middle (40-60) mean 24h return     : +0.0865%  (n=20,514)
  top-decile mean 24h return         : +0.4977%  (n=5,747)
  bottom vs middle difference        : -0.0060%
  Welch t-test (bottom vs middle)    : t=-0.12  p=9.02e-01
  %positive in bottom decile         : 52.3%  (binom p=3.38e-05)
  HAC(24) r24 ~ D_bottom + r24_prior : coef_D=-0.0562%  t=-0.44  p=6.59e-01   (prior-24h coef=-2.68%, t=-1.53)
  phase split (3 thirds) bottom mean : +0.3067% / -0.0015% / +0.0101%
  events -> episodes (>=24h apart)   : 8008 events -> 143 independent episodes
  episode-starts mean 24h return     : -0.2895%  (%positive=53.1%)
  episode mean excl. top-5 days      : -0.6200%
  gross edge/event                   : +0.0805%   net @ 9 bps RT: -0.0095%

------------------------------------------------------------------------------
SCOPE: BTC   n=29,452
  unconditional mean 24h return      : +0.1037%  (n=25,564)
  bottom-decile mean 24h return      : +0.3552%  (n=2,632)
  bottom-decile median annual funding: -4.93%  (sanity: should be clearly negative)
  middle (40-60) mean 24h return     : +0.0906%  (n=8,129)
  top-decile mean 24h return         : +0.3753%  (n=1,985)
  bottom vs middle difference        : +0.2646%
  Welch t-test (bottom vs middle)    : t=+4.90  p=1.02e-06
  %positive in bottom decile         : 55.0%  (binom p=2.89e-07)
  HAC(24) r24 ~ D_bottom + r24_prior : coef_D=+0.2882%  t=+2.02  p=4.31e-02   (prior-24h coef=-3.84%, t=-1.32)
  phase split (3 thirds) bottom mean : +0.6662% / +0.2388% / +0.3133%
  events -> episodes (>=24h apart)   : 2632 events -> 132 independent episodes
  episode-starts mean 24h return     : +0.3605%  (%positive=62.9%)
  episode mean excl. top-5 days      : +0.0761%
  gross edge/event                   : +0.3552%   net @ 9 bps RT: +0.2652%

------------------------------------------------------------------------------
SCOPE: ETH   n=29,452
  unconditional mean 24h return      : +0.0771%  (n=25,564)
  bottom-decile mean 24h return      : -0.0984%  (n=2,605)
  bottom-decile median annual funding: -9.17%  (sanity: should be clearly negative)
  middle (40-60) mean 24h return     : +0.0491%  (n=6,963)
  top-decile mean 24h return         : +0.5907%  (n=1,773)
  bottom vs middle difference        : -0.1475%
  Welch t-test (bottom vs middle)    : t=-1.71  p=8.82e-02
  %positive in bottom decile         : 52.4%  (binom p=1.51e-02)
  HAC(24) r24 ~ D_bottom + r24_prior : coef_D=-0.2084%  t=-1.00  p=3.17e-01   (prior-24h coef=-0.85%, t=-0.30)
  phase split (3 thirds) bottom mean : +0.0079% / -0.3079% / +0.0324%
  events -> episodes (>=24h apart)   : 2605 events -> 151 independent episodes
  episode-starts mean 24h return     : +0.3057%  (%positive=55.0%)
  episode mean excl. top-5 days      : -0.0521%
  gross edge/event                   : -0.0984%   net @ 9 bps RT: -0.1884%

------------------------------------------------------------------------------
SCOPE: SOL   n=29,452
  unconditional mean 24h return      : +0.1383%  (n=25,564)
  bottom-decile mean 24h return      : -0.0122%  (n=2,771)
  bottom-decile median annual funding: -17.77%  (sanity: should be clearly negative)
  middle (40-60) mean 24h return     : +0.1284%  (n=5,422)
  top-decile mean 24h return         : +0.5370%  (n=1,989)
  bottom vs middle difference        : -0.1406%
  Welch t-test (bottom vs middle)    : t=-1.30  p=1.93e-01
  %positive in bottom decile         : 49.7%  (binom p=7.61e-01)
  HAC(24) r24 ~ D_bottom + r24_prior : coef_D=-0.2346%  t=-0.84  p=4.04e-01   (prior-24h coef=-3.84%, t=-1.39)
  phase split (3 thirds) bottom mean : +0.3859% / +0.0507% / -0.3651%
  events -> episodes (>=24h apart)   : 2771 events -> 134 independent episodes
  episode-starts mean 24h return     : -0.4700%  (%positive=47.8%)
  episode mean excl. top-5 days      : -0.8321%
  gross edge/event                   : -0.0122%   net @ 9 bps RT: -0.1022%
==============================================================================
VARIANT B — Binance 8h funding (2023-01+) + Binance prices [paper-aligned]
==============================================================================

[BTC] 7,780 obs  2019-09-10 -> 2026-10-16  funding ann%: median=+10.32 mean=+11.48

[ETH] 7,546 obs  2019-11-27 -> 2026-10-16  funding ann%: median=+10.95 mean=+13.70

[SOL] 6,745 obs  2020-09-14 -> 2026-10-16  funding ann%: median=+9.11 mean=+0.23

------------------------------------------------------------------------------
SCOPE: POOLED   n=22,071
  unconditional mean 24h return      : +0.1847%  (n=20,613)
  bottom-decile mean 24h return      : +0.2094%  (n=2,466)
  bottom-decile median annual funding: -5.35%  (sanity: should be clearly negative)
  middle (40-60) mean 24h return     : +0.2650%  (n=4,247)
  top-decile mean 24h return         : +0.4529%  (n=1,703)
  bottom vs middle difference        : -0.0557%
  Welch t-test (bottom vs middle)    : t=-0.45  p=6.56e-01
  %positive in bottom decile         : 51.0%  (binom p=3.44e-01)
  HAC(24) r24 ~ D_bottom + r24_prior : coef_D=+0.0253%  t=+0.18  p=8.56e-01   (prior-24h coef=-0.03%, t=-0.05)
  phase split (3 thirds) bottom mean : +0.4352% / +0.2888% / -0.1001%
  events -> episodes (>=24h apart)   : 2466 events -> 273 independent episodes
  episode-starts mean 24h return     : -0.2257%  (%positive=50.5%)
  episode mean excl. top-5 days      : -0.4374%
  gross edge/event                   : +0.2094%   net @ 10 bps RT: +0.1094%

------------------------------------------------------------------------------
SCOPE: BTC   n=7,780
  unconditional mean 24h return      : +0.1360%  (n=7,294)
  bottom-decile mean 24h return      : +0.5848%  (n=849)
  bottom-decile median annual funding: -3.76%  (sanity: should be clearly negative)
  middle (40-60) mean 24h return     : +0.1320%  (n=1,851)
  top-decile mean 24h return         : +0.1437%  (n=609)
  bottom vs middle difference        : +0.4529%
  Welch t-test (bottom vs middle)    : t=+3.20  p=1.42e-03
  %positive in bottom decile         : 53.6%  (binom p=3.94e-02)
  HAC(24) r24 ~ D_bottom + r24_prior : coef_D=+0.5167%  t=+2.96  p=3.07e-03   (prior-24h coef=+0.19%, t=+0.22)
  phase split (3 thirds) bottom mean : +1.1207% / +0.3857% / +0.2344%
  events -> episodes (>=24h apart)   : 849 events -> 208 independent episodes
  episode-starts mean 24h return     : +0.0027%  (%positive=50.0%)
  episode mean excl. top-5 days      : -0.1874%
  gross edge/event                   : +0.5848%   net @ 10 bps RT: +0.4848%

------------------------------------------------------------------------------
SCOPE: ETH   n=7,546
  unconditional mean 24h return      : +0.1834%  (n=7,060)
  bottom-decile mean 24h return      : +0.1867%  (n=821)
  bottom-decile median annual funding: -2.88%  (sanity: should be clearly negative)
  middle (40-60) mean 24h return     : +0.2924%  (n=1,369)
  top-decile mean 24h return         : +0.4672%  (n=648)
  bottom vs middle difference        : -0.1056%
  Welch t-test (bottom vs middle)    : t=-0.58  p=5.65e-01
  %positive in bottom decile         : 52.6%  (binom p=1.43e-01)
  HAC(24) r24 ~ D_bottom + r24_prior : coef_D=-0.0034%  t=-0.02  p=9.86e-01   (prior-24h coef=-0.09%, t=-0.10)
  phase split (3 thirds) bottom mean : +0.1043% / +0.4203% / +0.0496%
  events -> episodes (>=24h apart)   : 821 events -> 222 independent episodes
  episode-starts mean 24h return     : +0.0049%  (%positive=54.1%)
  episode mean excl. top-5 days      : -0.2669%
  gross edge/event                   : +0.1867%   net @ 10 bps RT: +0.0867%

------------------------------------------------------------------------------
SCOPE: SOL   n=6,745
  unconditional mean 24h return      : +0.2428%  (n=6,259)
  bottom-decile mean 24h return      : -0.1678%  (n=796)
  bottom-decile median annual funding: -13.62%  (sanity: should be clearly negative)
  middle (40-60) mean 24h return     : +0.4684%  (n=1,027)
  top-decile mean 24h return         : +0.8543%  (n=446)
  bottom vs middle difference        : -0.6362%
  Welch t-test (bottom vs middle)    : t=-2.01  p=4.50e-02
  %positive in bottom decile         : 46.5%  (binom p=5.12e-02)
  HAC(24) r24 ~ D_bottom + r24_prior : coef_D=-0.5000%  t=-1.54  p=1.24e-01   (prior-24h coef=-0.25%, t=-0.25)
  phase split (3 thirds) bottom mean : -0.6259% / +0.6209% / -0.4589%
  events -> episodes (>=24h apart)   : 796 events -> 208 independent episodes
  episode-starts mean 24h return     : -0.1488%  (%positive=47.1%)
  episode mean excl. top-5 days      : -0.5561%
  gross edge/event                   : -0.1678%   net @ 10 bps RT: -0.2678%
```
