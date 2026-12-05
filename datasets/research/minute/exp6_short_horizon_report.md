```
======================================================================================
EXPERIMENT 6 — Short-horizon (3-10 min) feasibility | 1m bars | 90 days
======================================================================================
costs: maker round trip 3 bps | taker round trip 9 bps

1) RETURN AUTOCORRELATION (1m log returns)
 coin    lag1m    lag3m    lag5m   lag10m   lag15m   lag30m   lag60m
  BTC   -0.024   +0.002   -0.007   -0.002   +0.008   -0.002   +0.010
  ETH   -0.006   +0.003   -0.009   -0.004   +0.004   +0.000   +0.011
  SOL   +0.005   -0.002   -0.013   -0.008   -0.001   +0.001   +0.006
   (negative = mean-reverting at that lag; |rho| < ~0.02 is economically tiny)

2) ABSOLUTE MOVE SIZE PER HORIZON (bps; median / p75 / p90) vs cost
 coin                   H=3m                    H=5m                   H=10m                   H=30m
  BTC        3.4/  6.9/ 11.9         4.4/  8.9/ 15.4         6.2/ 12.5/ 21.6        10.7/ 21.5/ 37.3
  ETH        4.6/  9.1/ 15.6         5.9/ 11.7/ 20.3         8.1/ 16.3/ 28.4        14.1/ 28.2/ 48.9
  SOL        6.0/ 11.7/ 19.7         7.9/ 14.9/ 25.5        10.8/ 20.9/ 35.8        18.5/ 36.3/ 62.3
   cost hurdle: maker 3 bps / taker 9 bps per round trip

3) BRACKETED 3/10-MIN ENTRIES (TP=SL=k*sigma, first touch; gross & net bps/trade)
 coin      mode   H    k       n   win%   gross net_maker net_taker trades/day
  BTC  momentum   3  1.0   25908  49.2%   -0.02     -3.02     -9.02        288
  BTC  momentum   3  2.0   25908  48.5%   -0.02     -3.02     -9.02        288
  BTC  momentum  10  1.0   25906  49.5%   -0.03     -3.03     -9.03        288
  BTC  momentum  10  2.0   25906  48.5%   -0.10     -3.10     -9.10        288
  BTC reversion   3  1.0   25908  49.6%   -0.00     -3.00     -9.00        288
  BTC reversion   3  2.0   25908  50.4%   +0.02     -2.98     -8.98        288
  BTC reversion  10  1.0   25906  50.3%   +0.02     -2.98     -8.98        288
  BTC reversion  10  2.0   25906  51.3%   +0.09     -2.91     -8.91        288
  ETH  momentum   3  1.0   25908  49.8%   +0.06     -2.94     -8.94        288
  ETH  momentum   3  2.0   25908  49.1%   +0.06     -2.94     -8.94        288
  ETH  momentum  10  1.0   25906  50.0%   +0.13     -2.87     -8.87        288
  ETH  momentum  10  2.0   25906  49.0%   +0.09     -2.91     -8.91        288
  ETH reversion   3  1.0   25908  49.4%   -0.10     -3.10     -9.10        288
  ETH reversion   3  2.0   25908  50.3%   -0.06     -3.06     -9.06        288
  ETH reversion  10  1.0   25906  49.8%   -0.14     -3.14     -9.14        288
  ETH reversion  10  2.0   25906  50.8%   -0.09     -3.09     -9.09        288
  SOL  momentum   3  1.0   25908  47.7%   -0.01     -3.01     -9.01        288
  SOL  momentum   3  2.0   25908  46.6%   -0.02     -3.02     -9.02        288
  SOL  momentum  10  1.0   25906  48.3%   -0.06     -3.06     -9.06        288
  SOL  momentum  10  2.0   25906  47.2%   -0.10     -3.10     -9.10        288
  SOL reversion   3  1.0   25908  47.6%   -0.04     -3.04     -9.04        288
  SOL reversion   3  2.0   25908  47.9%   +0.02     -2.98     -8.98        288
  SOL reversion  10  1.0   25906  49.2%   +0.05     -2.95     -8.95        288
  SOL reversion  10  2.0   25906  49.8%   +0.10     -2.90     -8.90        288

4) BOLLINGER BOX MEAN-REVERSION (60m, 2σ entry, exit mid-band or 10m)
  BTC: n=  3691 gross=  +0.44 bps  net_maker=  -2.56  net_taker=  -8.56  trades/day=41
  ETH: n=  3738 gross=  +0.28 bps  net_maker=  -2.72  net_taker=  -8.72  trades/day=42
  SOL: n=  3803 gross=  +0.55 bps  net_maker=  -2.45  net_taker=  -8.45  trades/day=42

5) PASSIVE BOX MARKET-MAKING (bid 30m-low / ask 30m-high, exit mid or 30m; OPTIMISTIC fills)
  BTC: n=  9546 gross=  -0.64 bps  net_maker=  -3.64  (taker crossing not modeled)  trades/day=106
  ETH: n=  9096 gross=  -0.61 bps  net_maker=  -3.61  (taker crossing not modeled)  trades/day=101
  SOL: n= 10097 gross=  +0.38 bps  net_maker=  -2.62  (taker crossing not modeled)  trades/day=112

VERDICT
- A 3-10 min strategy must clear the round-trip cost on EVERY trade; see the move-size
  distribution above versus the 3 / 9 bps hurdle. Bracketed results show the realised edge.
  Passive box MM is fill-optimistic (adverse selection not modelled) — treat as an upper bound.
```
