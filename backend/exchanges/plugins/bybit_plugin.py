"""Bybit V5 public market-data plugin (category=linear, USDT perpetuals).

Public data only — NO auth / keys / trading (deferred by design). Uses the latest
official Bybit V5 REST endpoints and normalizes into the app's unified model.

Symbol mapping: canonical BTCUSD  <->  Bybit native BTCUSDT (linear perp).

Resilience: like the Delta plugin, if Bybit's API is unreachable (e.g. the host
region is CloudFront geo-blocked), each method falls back to shape-valid SIMULATED
data tagged `source="bybit-sim"` so the architecture and UI keep working. Where the
region is allowed, real data flows unchanged.
"""
import time
import random
import httpx

import delta  # reuse the shared simulated-price universe for the fallback
from exchanges.base import ExchangePlugin
from exchanges import unified

REST = "https://api.bybit.com"
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_INTERVALS = {"1m": "1", "5m": "5", "15m": "15", "1h": "60", "4h": "240", "1d": "D"}
_RES_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
_OB_LIMITS = [1, 50, 200, 500]
SIM = "bybit-sim"


async def _get(client, path, params):
    params = {"category": "linear", **{k: v for k, v in params.items() if v is not None}}
    r = await client.get(REST + path, params=params)
    r.raise_for_status()
    body = r.json()
    if body.get("retCode") != 0:
        raise RuntimeError(f"Bybit {body.get('retCode')}: {body.get('retMsg')}")
    return body["result"]


def _fnum(v):
    try:
        return float(v) if v not in (None, "") else None
    except Exception:
        return None


class BybitPlugin(ExchangePlugin):
    code = "bybit"
    name = "Bybit"
    rate_limit_rps = 20.0
    capabilities = {"public_data": True, "private_trading": False, "websocket": True}

    # ---- symbol mapping ----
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
            out, cursor = [], None
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                for _ in range(6):  # bounded pagination
                    res = await _get(client, "/v5/market/instruments-info",
                                     {"status": "Trading", "limit": 1000, "cursor": cursor})
                    for x in res.get("list", []):
                        if (x.get("contractType") == "LinearPerpetual"
                                and x.get("quoteCoin") == "USDT" and x.get("settleCoin") == "USDT"):
                            out.append({
                                "symbol": self.to_canonical(x["symbol"]),
                                "description": x["symbol"],
                                "contract_type": "perpetual_futures",
                                "tick_size": (x.get("priceFilter") or {}).get("tickSize"),
                                "underlying": x.get("baseCoin"),
                            })
                    cursor = res.get("nextPageCursor") or None
                    if not cursor:
                        break
            if out:
                majors = list(delta._SEED_PRICES.keys())
                order = {s: i for i, s in enumerate(majors)}
                out.sort(key=lambda p: (order.get(p["symbol"], len(majors)), p["symbol"]))
                return {"source": "bybit", "products": out}
        except Exception:
            pass
        # fallback: the shared majors universe
        prods = [{"symbol": s, "description": s, "contract_type": "perpetual_futures",
                  "tick_size": None, "underlying": s.replace("USD", "")}
                 for s in delta._SEED_PRICES.keys()]
        return {"source": SIM, "products": prods}

    async def ticker(self, symbol):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/v5/market/tickers", {"symbol": symbol})
                r = (res.get("list") or [{}])[0]
                price = _fnum(r.get("lastPrice")) or _fnum(r.get("markPrice"))
                if price:
                    pct = _fnum(r.get("price24hPcnt"))
                    return unified.ticker(
                        "bybit", canon, price,
                        change=round(pct * 100, 3) if pct is not None else None,
                        high=_fnum(r.get("highPrice24h")), low=_fnum(r.get("lowPrice24h")),
                        volume=_fnum(r.get("volume24h")),
                        mark_price=_fnum(r.get("markPrice")) or price,
                        index_price=_fnum(r.get("indexPrice")),
                        oi=_fnum(r.get("openInterest")),
                        funding_rate=_fnum(r.get("fundingRate")),
                        next_funding_time=int(_fnum(r.get("nextFundingTime"))) if _fnum(r.get("nextFundingTime")) else None)
        except Exception:
            pass
        return self._sim_ticker(canon)

    async def orderbook(self, symbol, depth=20):
        canon = self.to_canonical(symbol)
        limit = next((l for l in _OB_LIMITS if l >= depth), 200)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/v5/market/orderbook", {"symbol": symbol, "limit": limit})
                bids = [[float(p), float(s)] for p, s in res.get("b", [])[:depth]]
                asks = [[float(p), float(s)] for p, s in res.get("a", [])[:depth]]
                if bids and asks:
                    return unified.orderbook("bybit", canon, bids, asks)
        except Exception:
            pass
        return self._sim_orderbook(canon, depth)

    async def trades(self, symbol, limit=30):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/v5/market/recent-trade", {"symbol": symbol, "limit": limit})
                rows = [{"price": float(t["price"]), "size": float(t["size"]),
                         "side": "buy" if str(t.get("side")).lower() == "buy" else "sell",
                         "ts": t.get("time")} for t in res.get("list", [])[:limit]]
                if rows:
                    return unified.trades("bybit", canon, rows)
        except Exception:
            pass
        return self._sim_trades(canon, limit)

    async def candles(self, symbol, resolution="5m", count=200):
        canon = self.to_canonical(symbol)
        iv = _INTERVALS.get(resolution, "5")
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/v5/market/kline",
                                 {"symbol": symbol, "interval": iv, "limit": min(count, 1000)})
                rows = [{"time": int(c[0]) // 1000, "open": float(c[1]), "high": float(c[2]),
                         "low": float(c[3]), "close": float(c[4]), "volume": float(c[5])}
                        for c in reversed(res.get("list", []))]
                if rows:
                    return unified.candles("bybit", canon, resolution, rows)
        except Exception:
            pass
        return self._sim_candles(canon, resolution, count)

    # ---- simulated fallback (geo-block / outage) ----
    def _sim_ticker(self, symbol):
        price = delta._sim_price(symbol)
        base = delta._SEED_PRICES.get(symbol, price)
        return {"source": SIM, "symbol": symbol, "price": round(price, 4),
                "change": round((price - base) / base * 100, 2),
                "high": round(price * 1.012, 4), "low": round(price * 0.988, 4),
                "volume": round(random.uniform(5_000, 90_000), 2),
                "mark_price": round(price, 4),
                "index_price": round(price * (1 + random.uniform(-0.0004, 0.0004)), 4),
                "oi": round(random.uniform(1_000_000, 40_000_000), 0),
                "funding_rate": round(random.uniform(-0.0005, 0.0005), 6),
                "next_funding_time": int((time.time() - (time.time() % 28800) + 28800) * 1000),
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
