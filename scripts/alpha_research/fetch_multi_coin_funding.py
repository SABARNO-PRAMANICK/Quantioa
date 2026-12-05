"""Fetch multi-coin Hyperliquid history for the cross-sectional funding-carry study.

Fetches hourly funding + 8h candles for 12 HL perps into
datasets/research/hyperliquid/multi/ (8h resolution gives ~4.5y depth in one call).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

API = "https://api.hyperliquid.xyz/info"
COINS = ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK", "LTC", "BCH", "ARB", "OP"]
OUT = Path("datasets/research/hyperliquid/multi")
HL_START_MS = int(time.mktime(time.strptime("2023-06-01", "%Y-%m-%d"))) * 1000


def _post(client: httpx.Client, payload: dict, retries: int = 5) -> object:
    delay = 2.0
    for attempt in range(retries):
        try:
            r = client.post(API, json=payload, timeout=25.0)
            if r.status_code == 429:
                time.sleep(min(float(r.headers.get("Retry-After") or delay * 3), 30.0))
                delay *= 1.6
                continue
            r.raise_for_status()
            return r.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code < 500:
                raise
            time.sleep(delay); delay *= 1.6
        except Exception:
            time.sleep(delay); delay *= 1.6
    raise RuntimeError(f"giving up: {payload.get('type')}")


def funding(client: httpx.Client, coin: str, start_ms: int, end_ms: int) -> list[dict]:
    rows, cursor, calls = [], start_ms, 0
    while cursor < end_ms and calls < 400:
        raw = _post(client, {"type": "fundingHistory", "coin": coin,
                             "startTime": cursor, "endTime": end_ms})
        calls += 1
        if not isinstance(raw, list) or not raw:
            break
        for k in raw:
            rows.append({"t": int(k["time"]), "rate": float(k["fundingRate"])})
        last_t = int(raw[-1]["time"])
        if last_t <= cursor:
            break
        cursor = last_t + 1
        if last_t >= end_ms - 2 * 3_600_000:
            break
        time.sleep(0.55)
    dedup = {r["t"]: r for r in rows}
    return [dedup[t] for t in sorted(dedup)]


def candles_8h(client: httpx.Client, coin: str, start_ms: int, end_ms: int) -> list[dict]:
    raw = _post(client, {"type": "candleSnapshot",
                         "req": {"coin": coin, "interval": "8h",
                                 "startTime": start_ms, "endTime": end_ms}})
    rows = []
    if isinstance(raw, list):
        for k in raw:
            if isinstance(k, dict) and "t" in k:
                rows.append({"t": int(k["t"]), "c": float(k["c"])})
    return rows


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    now_ms = int(time.time() * 1000)
    manifest = {"fetched_at": time.time(), "coins": {}}
    with httpx.Client(headers={"User-Agent": "quantioa-alpha-research/0.1"}) as client:
        for coin in COINS:
            print(f"== {coin} ==", flush=True)
            f = funding(client, coin, HL_START_MS, now_ms)
            c = candles_8h(client, coin, HL_START_MS, now_ms)
            print(f"   funding={len(f):,}  8h_candles={len(c):,}", flush=True)
            (OUT / f"{coin}_funding.json").write_text(json.dumps(f))
            (OUT / f"{coin}_8h.json").write_text(json.dumps(c))
            manifest["coins"][coin] = {"funding": len(f), "candles_8h": len(c)}
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest["coins"], indent=2))


if __name__ == "__main__":
    main()
