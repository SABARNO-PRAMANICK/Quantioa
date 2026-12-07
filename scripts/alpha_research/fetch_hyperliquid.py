"""Fetch real history for alpha research: deep prices (Binance), deep funding (Binance 8h
+ Hyperliquid hourly), plus shallow HL candles for microstructure work.

Saves JSON to datasets/research/hyperliquid/ (price files) and datasets/research/:
  {COIN}_1h_candles.json        HL recent 1h (shallow)
  {COIN}_15m_candles.json       HL recent 15m (shallow)
  {COIN}_funding.json           HL hourly funding (deep, 2023-06+)
  {COIN}_binance_1h.json        Binance perp 1h closes (deep, 2023-01+)
  {COIN}_binance_funding.json   Binance perp 8h funding (deep)
  manifest.json
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx

HL_API = "https://api.hyperliquid.xyz/info"
BN_API = "https://fapi.binance.com"
COINS = ["BTC", "ETH", "SOL"]
OUT = Path(os.environ.get("HL_RESEARCH_DIR", "datasets/research/hyperliquid"))
HL_SLEEP = 0.7
BN_SLEEP = 0.35
START_MS = int(time.mktime(time.strptime("2019-09-01", "%Y-%m-%d"))) * 1000
HL_START_MS = int(time.mktime(time.strptime("2023-06-01", "%Y-%m-%d"))) * 1000


def _post(client: httpx.Client, url: str, payload: dict | None = None,
          params: dict | None = None, retries: int = 5) -> object:
    """POST (HL) or GET (Binance) with 429/5xx backoff."""
    delay = 2.0
    for attempt in range(retries):
        try:
            if payload is not None:
                r = client.post(url, json=payload, timeout=25.0)
            else:
                r = client.get(url, params=params, timeout=25.0)
            if r.status_code == 429:
                wait = float(r.headers.get("Retry-After") or delay * 3)
                time.sleep(min(wait, 30.0))
                delay *= 1.6
                continue
            r.raise_for_status()
            return r.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code < 500:
                raise
            time.sleep(delay)
            delay *= 1.6
        except Exception:
            time.sleep(delay)
            delay *= 1.6
    raise RuntimeError(f"giving up on {url}")


def hl_funding(client: httpx.Client, coin: str, start_ms: int, end_ms: int) -> list[dict]:
    rows, cursor, calls = [], start_ms, 0
    while cursor < end_ms and calls < 500:
        raw = _post(client, HL_API, {"type": "fundingHistory", "coin": coin,
                                     "startTime": cursor, "endTime": end_ms})
        calls += 1
        if not isinstance(raw, list) or not raw:
            break
        for k in raw:
            rows.append({"t": int(k["time"]), "rate": float(k["fundingRate"]),
                         "premium": float(k.get("premium") or 0.0)})
        last_t = int(raw[-1]["time"])
        if last_t <= cursor:
            break
        cursor = last_t + 1
        if last_t >= end_ms - 2 * 3_600_000:
            break
        time.sleep(HL_SLEEP)
    dedup = {r["t"]: r for r in rows}
    return [dedup[t] for t in sorted(dedup)]


def hl_candles(client: httpx.Client, coin: str, interval: str, start_ms: int, end_ms: int) -> list[dict]:
    raw = _post(client, HL_API, {"type": "candleSnapshot",
                                 "req": {"coin": coin, "interval": interval,
                                         "startTime": start_ms, "endTime": end_ms}})
    rows = []
    if isinstance(raw, list):
        for k in raw:
            if isinstance(k, dict) and "t" in k:
                rows.append({"t": int(k["t"]), "o": float(k["o"]), "h": float(k["h"]),
                             "l": float(k["l"]), "c": float(k["c"]), "v": float(k.get("v") or 0.0)})
    return rows


def bn_klines(client: httpx.Client, symbol: str, start_ms: int, end_ms: int) -> list[dict]:
    rows, cursor = [], start_ms
    while cursor < end_ms:
        raw = _post(client, f"{BN_API}/fapi/v1/klines", params={
            "symbol": symbol, "interval": "1h", "startTime": cursor,
            "endTime": end_ms, "limit": 1500,
        })
        if not isinstance(raw, list) or not raw:
            break
        for k in raw:
            rows.append({"t": int(k[0]), "o": float(k[1]), "h": float(k[2]),
                         "l": float(k[3]), "c": float(k[4]), "v": float(k[5])})
        last_t = int(raw[-1][0])
        if last_t <= cursor:
            break
        cursor = last_t + 3_600_000
        time.sleep(BN_SLEEP)
    dedup = {r["t"]: r for r in rows}
    return [dedup[t] for t in sorted(dedup)]


def bn_funding(client: httpx.Client, symbol: str, start_ms: int, end_ms: int) -> list[dict]:
    rows, cursor = [], start_ms
    while cursor < end_ms:
        raw = _post(client, f"{BN_API}/fapi/v1/fundingRate", params={
            "symbol": symbol, "startTime": cursor, "endTime": end_ms, "limit": 1000,
        })
        if not isinstance(raw, list) or not raw:
            break
        for k in raw:
            rows.append({"t": int(k["fundingTime"]), "rate": float(k["fundingRate"])})
        last_t = int(raw[-1]["fundingTime"])
        if last_t <= cursor:
            break
        cursor = last_t + 1
        time.sleep(BN_SLEEP)
    dedup = {r["t"]: r for r in rows}
    return [dedup[t] for t in sorted(dedup)]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    now_ms = int(time.time() * 1000)
    manifest: dict = {"fetched_at": time.time(), "assets": {}}
    with httpx.Client(headers={"User-Agent": "quantioa-alpha-research/0.1"}) as client:
        for coin in COINS:
            sym = f"{coin}USDT"
            print(f"== {coin} ==", flush=True)
            funding = hl_funding(client, coin, HL_START_MS, now_ms)
            print(f"  HL funding : {len(funding):,}", flush=True)
            candles_1h = hl_candles(client, coin, "1h", int(time.mktime(time.strptime("2026-01-01", "%Y-%m-%d"))) * 1000, now_ms)
            print(f"  HL 1h      : {len(candles_1h):,}", flush=True)
            bn_k = bn_klines(client, sym, START_MS, now_ms)
            print(f"  BN 1h      : {len(bn_k):,}", flush=True)
            bn_f = bn_funding(client, sym, START_MS, now_ms)
            print(f"  BN funding : {len(bn_f):,}", flush=True)

            (OUT / f"{coin}_funding.json").write_text(json.dumps(funding))
            (OUT / f"{coin}_1h_candles.json").write_text(json.dumps(candles_1h))
            (OUT / f"{coin}_binance_1h.json").write_text(json.dumps(bn_k))
            (OUT / f"{coin}_binance_funding.json").write_text(json.dumps(bn_f))
            manifest["assets"][coin] = {
                "hl_funding": {"n": len(funding),
                               "first": funding[0]["t"] if funding else None,
                               "last": funding[-1]["t"] if funding else None},
                "hl_1h": {"n": len(candles_1h)},
                "bn_1h": {"n": len(bn_k),
                          "first": bn_k[0]["t"] if bn_k else None,
                          "last": bn_k[-1]["t"] if bn_k else None},
                "bn_funding": {"n": len(bn_f),
                               "first": bn_f[0]["t"] if bn_f else None,
                               "last": bn_f[-1]["t"] if bn_f else None},
            }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest["assets"], indent=2))


if __name__ == "__main__":
    main()
