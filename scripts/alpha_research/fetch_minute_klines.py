"""Fetch Binance 1-minute perp klines for short-horizon research (last N days).

Saves datasets/research/minute/{COIN}_1m.json as [{t,o,h,l,c,v}, ...].
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

API = "https://fapi.binance.com/fapi/v1/klines"
COINS = ["BTC", "ETH", "SOL"]
DAYS = 90
OUT = Path("datasets/research/minute")


def _get(client: httpx.Client, params: dict, retries: int = 5):
    delay = 1.5
    for attempt in range(retries):
        r = client.get(API, params=params, timeout=25.0)
        if r.status_code == 429:
            time.sleep(float(r.headers.get("Retry-After") or delay * 2))
            delay *= 1.6
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("giving up on klines")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    now_ms = int(time.time() * 1000)
    start_ms = now_ms - DAYS * 86_400_000
    manifest = {}
    with httpx.Client(headers={"User-Agent": "quantioa-alpha-research/0.1"}) as client:
        for coin in COINS:
            rows, cursor = [], start_ms
            while cursor < now_ms:
                raw = _get(client, {"symbol": f"{coin}USDT", "interval": "1m",
                                    "startTime": cursor, "endTime": now_ms, "limit": 1500})
                if not raw:
                    break
                for k in raw:
                    rows.append({"t": int(k[0]), "o": float(k[1]), "h": float(k[2]),
                                 "l": float(k[3]), "c": float(k[4]), "v": float(k[5])})
                last = int(raw[-1][0])
                if last <= cursor:
                    break
                cursor = last + 60_000
                time.sleep(0.25)
            dedup = {r["t"]: r for r in rows}
            out = [dedup[t] for t in sorted(dedup)]
            (OUT / f"{coin}_1m.json").write_text(json.dumps(out))
            manifest[coin] = {"n": len(out), "first_ms": out[0]["t"] if out else None,
                              "last_ms": out[-1]["t"] if out else None}
            print(f"{coin}: {len(out):,} minute bars", flush=True)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
