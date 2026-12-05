"""Fetch 1h klines for 9 additional liquid perps (2023-06 -> now) for the
diversification experiment. Saves datasets/research/hyperliquid/alt/{COIN}_1h.json.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

API = "https://fapi.binance.com/fapi/v1/klines"
COINS = ["XRP", "DOGE", "ADA", "AVAX", "LINK", "LTC", "BCH", "ARB", "OP"]
OUT = Path("datasets/research/hyperliquid/alt")
START_MS = int(time.mktime(time.strptime("2023-06-01", "%Y-%m-%d"))) * 1000


def _get(client, params, retries=5):
    delay = 1.5
    for _ in range(retries):
        r = client.get(API, params=params, timeout=25.0)
        if r.status_code == 429:
            time.sleep(float(r.headers.get("Retry-After") or delay * 2)); delay *= 1.6; continue
        r.raise_for_status(); return r.json()
    raise RuntimeError("giving up")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    now_ms = int(time.time() * 1000)
    manifest = {}
    with httpx.Client(headers={"User-Agent": "quantioa-alpha-research/0.1"}) as client:
        for coin in COINS:
            rows, cursor = [], START_MS
            while cursor < now_ms:
                raw = _get(client, {"symbol": f"{coin}USDT", "interval": "1h",
                                    "startTime": cursor, "endTime": now_ms, "limit": 1500})
                if not raw: break
                for k in raw:
                    rows.append({"t": int(k[0]), "o": float(k[1]), "h": float(k[2]),
                                 "l": float(k[3]), "c": float(k[4]), "v": float(k[5])})
                last = int(raw[-1][0])
                if last <= cursor: break
                cursor = last + 3_600_000
                time.sleep(0.22)
            dedup = {r["t"]: r for r in rows}
            out = [dedup[t] for t in sorted(dedup)]
            (OUT / f"{coin}_1h.json").write_text(json.dumps(out))
            manifest[coin] = len(out)
            print(f"{coin}: {len(out):,} bars", flush=True)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
