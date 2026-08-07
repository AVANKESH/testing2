"""Binance SPOT public market-data plugin.

Public data only — NO auth / keys / trading (deferred by design). Uses the latest
official Binance SPOT REST endpoints (api.binance.com /api/v3/*) and normalizes into
the app's unified model.

Symbol mapping: canonical BTCUSD  <->  Binance native BTCUSDT (USDT spot pair).

Spot markets have no funding rate or open interest (those are futures concepts), so
`funding_rate` and `oi` are None — the USDT-M perpetual variant (funding/OI) lands in
the separate `binancefutures` plugin milestone.

Resilience: like the Delta/Bybit plugins, if Binance's API is unreachable (e.g. the
host region is geo-blocked / 451), each method falls back to shape-valid SIMULATED
data tagged `source="binance-sim"` so the architecture and UI keep working. Where the
region is allowed, real data flows unchanged.
"""
import time
import random
import httpx

import delta  # reuse the shared simulated-price universe for the fallback
from exchanges.base import ExchangePlugin
from exchanges import unified

REST = "https://api.binance.com"
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
# Binance uses these interval tokens directly (identical to the app's canonical set)
_INTERVALS = {"1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m",
              "1h": "1h", "4h": "4h", "1d": "1d", "1w": "1w"}
_RES_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
                "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800}
_OB_LIMITS = [5, 10, 20, 50, 100, 500, 1000, 5000]
SIM = "binance-sim"


async def _get(client, path, params=None):
    r = await client.get(REST + path, params={k: v for k, v in (params or {}).items() if v is not None})
    r.raise_for_status()
    return r.json()


def _fnum(v):
    try:
        return float(v) if v not in (None, "") else None
    except Exception:
        return None


class BinancePlugin(ExchangePlugin):
    code = "binance"
    name = "Binance"
    rate_limit_rps = 18.0
    capabilities = {"public_data": True, "private_trading": False, "websocket": True}

    # ---- symbol mapping (canonical BTCUSD <-> native BTCUSDT) ----
    def to_native(self, s):
        s = s.upper()
        if s.endswith("USDT"):
            return s
        if s.endswith("USD"):
            return s + "T"
        return s

    def to_canonical(self, s):
        s = s.upper()
        return s[:-1] if s.endswith("USDT") else s

    # ---- public market data ----
    async def products(self):
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/api/v3/exchangeInfo")
            out = []
            for x in res.get("symbols", []):
                if (x.get("status") == "TRADING" and x.get("quoteAsset") == "USDT"
                        and x.get("isSpotTradingAllowed", True)):
                    tick = None
                    for f in x.get("filters", []):
                        if f.get("filterType") == "PRICE_FILTER":
                            tick = f.get("tickSize")
                            break
                    out.append({
                        "symbol": self.to_canonical(x["symbol"]),
                        "description": x["symbol"],
                        "contract_type": "spot",
                        "tick_size": tick,
                        "underlying": x.get("baseAsset"),
                    })
            if out:
                majors = list(delta._SEED_PRICES.keys())
                order = {s: i for i, s in enumerate(majors)}
                out.sort(key=lambda p: (order.get(p["symbol"], len(majors)), p["symbol"]))
                return {"source": "binance", "products": out}
        except Exception:
            pass
        prods = [{"symbol": s, "description": s.replace("USD", "USDT"), "contract_type": "spot",
                  "tick_size": None, "underlying": s.replace("USD", "")}
                 for s in delta._SEED_PRICES.keys()]
        return {"source": SIM, "products": prods}

    async def ticker(self, symbol):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                r = await _get(client, "/api/v3/ticker/24hr", {"symbol": symbol})
            price = _fnum(r.get("lastPrice"))
            if price:
                return unified.ticker(
                    "binance", canon, price,
                    change=_fnum(r.get("priceChangePercent")),
                    high=_fnum(r.get("highPrice")), low=_fnum(r.get("lowPrice")),
                    volume=_fnum(r.get("volume")),
                    mark_price=price,       # spot: no separate mark
                    index_price=None,
                    oi=None,                # spot: no open interest
                    funding_rate=None)      # spot: no funding
        except Exception:
            pass
        return self._sim_ticker(canon)

    async def orderbook(self, symbol, depth=20):
        canon = self.to_canonical(symbol)
        limit = next((l for l in _OB_LIMITS if l >= depth), 100)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/api/v3/depth", {"symbol": symbol, "limit": limit})
            bids = [[float(p), float(s)] for p, s in res.get("bids", [])[:depth]]
            asks = [[float(p), float(s)] for p, s in res.get("asks", [])[:depth]]
            if bids and asks:
                return unified.orderbook("binance", canon, bids, asks)
        except Exception:
            pass
        return self._sim_orderbook(canon, depth)

    async def trades(self, symbol, limit=30):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/api/v3/trades", {"symbol": symbol, "limit": min(limit, 1000)})
            # isBuyerMaker True => aggressor was the seller => taker SELL
            rows = [{"price": float(t["price"]), "size": float(t["qty"]),
                     "side": "sell" if t.get("isBuyerMaker") else "buy",
                     "ts": t.get("time")} for t in res[:limit]]
            if rows:
                return unified.trades("binance", canon, rows)
        except Exception:
            pass
        return self._sim_trades(canon, limit)

    async def candles(self, symbol, resolution="5m", count=200):
        canon = self.to_canonical(symbol)
        iv = _INTERVALS.get(resolution, "5m")
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/api/v3/klines",
                                 {"symbol": symbol, "interval": iv, "limit": min(count, 1000)})
            rows = [{"time": int(c[0]) // 1000, "open": float(c[1]), "high": float(c[2]),
                     "low": float(c[3]), "close": float(c[4]), "volume": float(c[5])}
                    for c in res]
            if rows:
                return unified.candles("binance", canon, resolution, rows)
        except Exception:
            pass
        return self._sim_candles(canon, resolution, count)

    # ---- simulated fallback (geo-block / outage) ----
    def _sim_ticker(self, symbol):
        price = delta._sim_price(symbol)
        base = delta._SEED_PRICES.get(symbol, price)
        return {"source": SIM, "symbol": symbol, "price": round(price, 4),
                "change": round((price - base) / base * 100, 2),
                "high": round(price * 1.011, 4), "low": round(price * 0.989, 4),
                "volume": round(random.uniform(8_000, 120_000), 2),
                "mark_price": round(price, 4),
                "index_price": None,
                "oi": None,
                "funding_rate": None,
                "ts": unified.now_iso()}

    def _sim_orderbook(self, symbol, depth):
        mid = delta._sim_price(symbol)
        tick = max(mid * 0.0002, 0.0001)
        bids = [[round(mid - tick * (i + 1), 4), round(random.uniform(0.2, 12), 3)] for i in range(depth)]
        asks = [[round(mid + tick * (i + 1), 4), round(random.uniform(0.2, 12), 3)] for i in range(depth)]
        return {"source": SIM, "symbol": symbol, "bids": bids, "asks": asks, "ts": unified.now_iso()}

    def _sim_trades(self, symbol, limit):
        mid = delta._sim_price(symbol)
        rows = [{"price": round(mid * (1 + random.uniform(-0.0008, 0.0008)), 4),
                 "size": round(random.uniform(0.05, 6), 3),
                 "side": random.choice(["buy", "sell"]), "ts": unified.now_iso()} for _ in range(limit)]
        return {"source": SIM, "symbol": symbol, "trades": rows}

    def _sim_candles(self, symbol, resolution, count):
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
        return {"source": SIM, "symbol": symbol, "resolution": resolution, "candles": rows}
