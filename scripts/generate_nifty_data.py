"""
Generate synthetic NIFTY50 historical data for backtesting.

Uses Geometric Brownian Motion calibrated to real NIFTY50 parameters:
- Annualized return: ~12%
- Annualized volatility: ~18%
- Trading days: 252 per year

Output: data/nifty50/NIFTY50_2024.csv
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd


def generate_nifty50_data(
    start_price: float = 21_000.0,
    days: int = 252,
    start_date: str = "2024-01-02",
    annual_return: float = 0.12,
    annual_volatility: float = 0.18,
    seed: int = 42,
) -> pd.DataFrame:
    """Generate realistic NIFTY50 OHLCV data using calibrated GBM.

    Parameters match historical NIFTY50 statistics:
    - Mean annual return: ~12%
    - Annual volatility: ~18%
    - Intraday range: ~1-2% of price
    """
    rng = np.random.default_rng(seed)

    # Daily parameters
    dt = 1 / 252
    mu = annual_return
    sigma = annual_volatility

    # Generate log returns using GBM
    daily_returns = (mu - 0.5 * sigma**2) * dt + sigma * np.sqrt(dt) * rng.standard_normal(days)

    # Build close prices
    close_prices = start_price * np.exp(np.cumsum(daily_returns))
    close_prices = np.insert(close_prices, 0, start_price)[:days]

    # Generate OHLC from close
    dates = pd.bdate_range(start=start_date, periods=days)

    records = []
    for i, (date, close) in enumerate(zip(dates, close_prices)):
        # Intraday volatility: ~60% of daily vol
        intraday_vol = abs(daily_returns[i] if i < len(daily_returns) else 0.01) * 0.6

        high = close * (1 + abs(rng.normal(0, intraday_vol)) + 0.002)
        low = close * (1 - abs(rng.normal(0, intraday_vol)) - 0.002)

        # Open is close-like with small gap
        open_price = close * (1 + rng.normal(0, 0.003))

        # Ensure OHLC consistency
        high = max(high, open_price, close)
        low = min(low, open_price, close)

        # Volume: ~200M shares/day with some randomness
        base_volume = 200_000_000
        volume = int(base_volume * (1 + rng.normal(0, 0.3)))
        volume = max(volume, 50_000_000)

        records.append({
            "timestamp": date,
            "open": round(open_price, 2),
            "high": round(high, 2),
            "low": round(low, 2),
            "close": round(close, 2),
            "volume": volume,
        })

    df = pd.DataFrame(records)
    return df


def main():
    # Generate data
    df = generate_nifty50_data()

    # Save
    out_dir = Path("data/nifty50")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "NIFTY50_2024.csv"
    df.to_csv(out_path, index=False)

    # Print summary
    print(f"Generated {len(df)} trading days of NIFTY50 data")
    print(f"Date range: {df['timestamp'].iloc[0]} → {df['timestamp'].iloc[-1]}")
    print(f"Price range: {df['close'].min():.2f} → {df['close'].max():.2f}")
    print(f"Saved to: {out_path}")

    # Calculate statistics
    returns = np.diff(np.log(df["close"].values))
    print(f"\nStatistics:")
    print(f"  Annualized return: {np.mean(returns) * 252:.1%}")
    print(f"  Annualized vol:    {np.std(returns) * np.sqrt(252):.1%}")
    print(f"  Sharpe ratio:      {np.mean(returns) / np.std(returns) * np.sqrt(252):.2f}")


if __name__ == "__main__":
    main()
