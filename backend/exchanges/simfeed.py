"""Shared simulated-feed helpers for exchange plugins.

New plugins reuse these to produce shape-valid SIMULATED market data (tagged with a
`*-sim` source) when a venue is unreachable (outage / region geo-block). Existing
plugins keep their own inline sim methods unchanged — this is additive only.

`perp=True` fills mark/index/oi/funding/next_funding_time; `perp=False` (spot) leaves
those as None to match real spot semantics.
"""
import time
import random

import delta
from exchanges import unified

_RES_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
                "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800}
_FUNDING_SECS = 8 * 3600


def next_funding_ms():
    now = time.time()
    return int((now - (now % _FUNDING_SECS) + _FUNDING_SECS) * 1000)


def sim_ticker(source, symbol, perp=True):
    price = delta._sim_price(symbol)
    base = delta._SEED_PRICES.get(symbol, price)
    return {
        "source": source, "symbol": symbol, "price": round(price, 4),
        "change": round((price - base) / base * 100, 2),
        "high": round(price * 1.012, 4), "low": round(price * 0.988, 4),
        "volume": round(random.uniform(8_000, 150_000), 2),
        "mark_price": round(price, 4),
        "index_price": round(price * (1 + random.uniform(-0.0004, 0.0004)), 4) if perp else None,
        "oi": round(random.uniform(1_000_000, 60_000_000), 0) if perp else None,
        "funding_rate": round(random.uniform(-0.0005, 0.0005), 6) if perp else None,
        "next_funding_time": next_funding_ms() if perp else None,
        "ts": unified.now_iso(),
    }


def sim_orderbook(source, symbol, depth):
    mid = delta._sim_price(symbol)
    tick = max(mid * 0.0002, 0.0001)
    bids = [[round(mid - tick * (i + 1), 4), round(random.uniform(0.2, 12), 3)] for i in range(depth)]
    asks = [[round(mid + tick * (i + 1), 4), round(random.uniform(0.2, 12), 3)] for i in range(depth)]
    return {"source": source, "symbol": symbol, "bids": bids, "asks": asks, "ts": unified.now_iso()}


def sim_trades(source, symbol, limit):
    mid = delta._sim_price(symbol)
    rows = [{"price": round(mid * (1 + random.uniform(-0.0008, 0.0008)), 4),
             "size": round(random.uniform(0.05, 6), 3),
             "side": random.choice(["buy", "sell"]), "ts": unified.now_iso()} for _ in range(limit)]
    return {"source": source, "symbol": symbol, "trades": rows}


def sim_candles(source, symbol, resolution, count):
    secs = _RES_SECONDS.get(resolution, 300)
    end = int(time.time())
    mid = delta._sim_price(symbol)
    rows = []
    px = mid * 0.97
    for i in range(count):
        o = px
        c = o * (1 + random.uniform(-0.006, 0.006))
        hi = max(o, c) * (1 + random.uniform(0, 0.004))
        lo = min(o, c) * (1 - random.uniform(0, 0.004))
        rows.append({"time": end - secs * (count - i), "open": round(o, 4), "high": round(hi, 4),
                     "low": round(lo, 4), "close": round(c, 4), "volume": round(random.uniform(10, 500), 2)})
        px = c
    return {"source": source, "symbol": symbol, "resolution": resolution, "candles": rows}
