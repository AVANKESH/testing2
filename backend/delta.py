import os
import time
import hmac
import json
import math
import random
import hashlib
from datetime import datetime, timezone

import httpx

BASE = os.environ.get("DELTA_BASE_URL", "https://api.india.delta.exchange")
_TIMEOUT = httpx.Timeout(4.0, connect=3.0)

# ---- in-memory simulation state (fallback when exchange is unreachable) ----
_SEED_PRICES = {
    "BTCUSD": 67250.0, "ETHUSD": 3180.0, "SOLUSD": 172.5,
    "XRPUSD": 0.62, "BNBUSD": 605.0, "DOGEUSD": 0.158,
    "AVAXUSD": 38.4, "LINKUSD": 16.8, "MATICUSD": 0.71, "ADAUSD": 0.58,
}
_sim_state = {}


def _sim_price(symbol):
    st = _sim_state.get(symbol)
    now = time.time()
    if st is None:
        base = _SEED_PRICES.get(symbol, 100.0)
        st = {"price": base, "ts": now}
        _sim_state[symbol] = st
    dt = max(now - st["ts"], 0.0)
    vol = st["price"] * 0.0006 * (1 + dt)
    st["price"] = max(0.0001, st["price"] + random.uniform(-vol, vol))
    st["ts"] = now
    return st["price"]


DEFAULT_SYMBOLS = list(_SEED_PRICES.keys())


async def _get(client, path, params=None):
    r = await client.get(BASE + path, params=params)
    r.raise_for_status()
    return r.json()


async def get_products():
    """Perpetual futures list. Falls back to a simulated universe."""
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            data = await _get(client, "/v2/products", {"contract_types": "perpetual_futures", "states": "live"})
            out = []
            for p in data.get("result", []):
                out.append({
                    "symbol": p.get("symbol"),
                    "description": p.get("description") or p.get("symbol"),
                    "contract_type": p.get("contract_type"),
                    "tick_size": p.get("tick_size"),
                    "underlying": (p.get("underlying_asset") or {}).get("symbol"),
                })
            if out:
                # surface major pairs first; keep the full universe for search
                major = list(_SEED_PRICES.keys())
                order = {s: i for i, s in enumerate(major)}
                out.sort(key=lambda p: (order.get(p["symbol"], len(major)), p["symbol"] or ""))
                return {"source": "delta", "products": out}
    except Exception:
        pass
    return {"source": "simulated", "products": [
        {"symbol": s, "description": f"{s} Perpetual", "contract_type": "perpetual_futures",
         "tick_size": "0.5", "underlying": s.replace("USD", "")} for s in DEFAULT_SYMBOLS]}


async def get_ticker(symbol):
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            data = await _get(client, f"/v2/tickers/{symbol}")
            r = data.get("result") or {}
            if r.get("close") or r.get("mark_price"):
                price = float(r.get("mark_price") or r.get("close"))
                def fnum(k):
                    try:
                        return float(r[k]) if r.get(k) is not None else None
                    except Exception:
                        return None
                return {"source": "delta", "symbol": symbol, "price": price,
                        "change": fnum("change"),
                        "high": fnum("high"), "low": fnum("low"), "volume": fnum("volume"),
                        "mark_price": fnum("mark_price") or price,
                        "index_price": fnum("spot_price"),
                        "oi": fnum("oi") or fnum("oi_value"),
                        "funding_rate": fnum("funding_rate"),
                        "ts": datetime.now(timezone.utc).isoformat()}
    except Exception:
        pass
    price = _sim_price(symbol)
    base = _SEED_PRICES.get(symbol, price)
    return {"source": "simulated", "symbol": symbol, "price": round(price, 4),
            "change": round((price - base) / base * 100, 2),
            "high": round(price * 1.012, 4), "low": round(price * 0.988, 4),
            "volume": round(random.uniform(5_000, 90_000), 2),
            "mark_price": round(price, 4),
            "index_price": round(price * (1 + random.uniform(-0.0004, 0.0004)), 4),
            "oi": round(random.uniform(1_000_000, 40_000_000), 0),
            "funding_rate": round(random.uniform(-0.0005, 0.0005), 6),
            "ts": datetime.now(timezone.utc).isoformat()}


async def get_orderbook(symbol, depth=15):
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            data = await _get(client, f"/v2/l2orderbook/{symbol}")
            r = data.get("result") or {}
            buy = r.get("buy") or []
            sell = r.get("sell") or []
            if buy and sell:
                bids = [[float(x["price"]), float(x["size"])] for x in buy[:depth]]
                asks = [[float(x["price"]), float(x["size"])] for x in sell[:depth]]
                return {"source": "delta", "symbol": symbol, "bids": bids, "asks": asks,
                        "ts": datetime.now(timezone.utc).isoformat()}
    except Exception:
        pass
    mid = _sim_price(symbol)
    tick = max(mid * 0.0002, 0.0001)
    bids, asks = [], []
    for i in range(depth):
        bids.append([round(mid - tick * (i + 1), 4), round(random.uniform(0.2, 12), 3)])
        asks.append([round(mid + tick * (i + 1), 4), round(random.uniform(0.2, 12), 3)])
    return {"source": "simulated", "symbol": symbol, "bids": bids, "asks": asks,
            "ts": datetime.now(timezone.utc).isoformat()}


async def get_recent_trades(symbol, limit=30):
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            data = await _get(client, f"/v2/trades/{symbol}")
            r = data.get("result") or []
            if r:
                out = [{"price": float(t["price"]), "size": float(t["size"]),
                        "side": t.get("buyer_role") == "taker" and "buy" or ("sell" if t.get("side") == "sell" else "buy"),
                        "ts": t.get("timestamp")} for t in r[:limit]]
                return {"source": "delta", "symbol": symbol, "trades": out}
    except Exception:
        pass
    mid = _sim_price(symbol)
    trades = []
    for _ in range(limit):
        side = random.choice(["buy", "sell"])
        px = mid * (1 + random.uniform(-0.0008, 0.0008))
        trades.append({"price": round(px, 4), "size": round(random.uniform(0.05, 6), 3),
                       "side": side, "ts": datetime.now(timezone.utc).isoformat()})
    return {"source": "simulated", "symbol": symbol, "trades": trades}


_RES_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}


async def get_candles(symbol, resolution="5m", count=200):
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            secs = _RES_SECONDS.get(resolution, 300)
            end = int(time.time())
            start = end - secs * count
            params = {"resolution": resolution, "symbol": symbol, "start": start, "end": end}
            data = await _get(client, "/v2/history/candles", params)
            r = data.get("result") or []
            if r:
                out = [{"time": c["time"], "open": float(c["open"]), "high": float(c["high"]),
                        "low": float(c["low"]), "close": float(c["close"]), "volume": float(c.get("volume", 0))}
                       for c in reversed(r)]
                return {"source": "delta", "symbol": symbol, "resolution": resolution, "candles": out}
    except Exception:
        pass
    secs = _RES_SECONDS.get(resolution, 300)
    end = int(time.time())
    price = _SEED_PRICES.get(symbol, 100.0)
    candles = []
    rnd = random.Random(hash(symbol) & 0xffffffff)
    for i in range(count):
        t = end - secs * (count - i)
        o = price
        price = max(0.0001, price * (1 + rnd.uniform(-0.008, 0.008)))
        c = price
        h = max(o, c) * (1 + abs(rnd.uniform(0, 0.005)))
        l = min(o, c) * (1 - abs(rnd.uniform(0, 0.005)))
        candles.append({"time": t, "open": round(o, 4), "high": round(h, 4),
                        "low": round(l, 4), "close": round(c, 4), "volume": round(rnd.uniform(100, 3000), 2)})
    _sim_state[symbol] = {"price": price, "ts": time.time()}
    return {"source": "simulated", "symbol": symbol, "resolution": resolution, "candles": candles}


# ---- Signed private API (live trading) ----
def _sign(secret, method, path, query, body, ts):
    msg = method + str(ts) + path + query + body
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


async def signed_request(api_key, api_secret, method, path, params=None, payload=None):
    ts = str(int(time.time()))
    query = ""
    if params:
        query = "?" + "&".join(f"{k}={v}" for k, v in params.items())
    body = json.dumps(payload) if payload else ""
    sig = _sign(api_secret, method, path, query, body, ts)
    headers = {"api-key": api_key, "signature": sig, "timestamp": ts,
               "Content-Type": "application/json", "User-Agent": "quantdesk"}
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        r = await client.request(method, BASE + path + query, headers=headers,
                                 content=body if body else None)
        return r.status_code, r.json() if r.content else {}


async def test_connectivity(api_key, api_secret):
    try:
        code, data = await signed_request(api_key, api_secret, "GET", "/v2/wallet/balances")
        if code == 200 and data.get("success", True):
            return True, "Connected — credentials valid."
        err = data.get("error") or data.get("message") or f"HTTP {code}"
        if isinstance(err, dict):
            err = err.get("code") or err.get("message") or ", ".join(f"{k}: {v}" for k, v in err.items())
        return False, str(err).replace("_", " ")
    except Exception as e:
        return False, f"Unreachable: {e}"
