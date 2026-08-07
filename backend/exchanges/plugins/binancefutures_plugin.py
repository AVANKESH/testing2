"""Binance USDT-M FUTURES public market-data plugin (perpetuals).

Public data only — NO auth / keys / trading (deferred by design). Uses the latest
official Binance USDT-M Futures REST endpoints (fapi.binance.com /fapi/v1/*) and
normalizes into the app's unified model.

Symbol mapping: canonical BTCUSD  <->  Binance native BTCUSDT (USDT-M perpetual).

Perp semantics: real mark price, index price, funding rate, next funding time
(for the header countdown) and open interest are included.

Resilience: if the API is unreachable (e.g. the host region is geo-blocked / 451),
each method falls back to shape-valid SIMULATED data tagged `source="binancefutures-sim"`
so the architecture and UI keep working. Where the region is allowed, real data flows.
"""
import asyncio
import time
import random
import httpx

import delta  # reuse the shared simulated-price universe for the fallback
from exchanges.base import ExchangePlugin
from exchanges import unified

REST = "https://fapi.binance.com"
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_INTERVALS = {"1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m",
              "1h": "1h", "4h": "4h", "1d": "1d", "1w": "1w"}
_RES_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
                "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800}
_OB_LIMITS = [5, 10, 20, 50, 100, 500, 1000]
SIM = "binancefutures-sim"
_FUNDING_SECS = 8 * 3600  # Binance perps fund every 8h (00:00 / 08:00 / 16:00 UTC)


def _next_funding_ms():
    now = time.time()
    return int((now - (now % _FUNDING_SECS) + _FUNDING_SECS) * 1000)


async def _get(client, path, params=None):
    r = await client.get(REST + path, params={k: v for k, v in (params or {}).items() if v is not None})
    r.raise_for_status()
    return r.json()


def _fnum(v):
    try:
        return float(v) if v not in (None, "") else None
    except Exception:
        return None


class BinanceFuturesPlugin(ExchangePlugin):
    code = "binancefutures"
    name = "Binance Futures"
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
                res = await _get(client, "/fapi/v1/exchangeInfo")
            out = []
            for x in res.get("symbols", []):
                if (x.get("status") == "TRADING" and x.get("contractType") == "PERPETUAL"
                        and x.get("quoteAsset") == "USDT"):
                    tick = None
                    for f in x.get("filters", []):
                        if f.get("filterType") == "PRICE_FILTER":
                            tick = f.get("tickSize")
                            break
                    out.append({
                        "symbol": self.to_canonical(x["symbol"]),
                        "description": x["symbol"],
                        "contract_type": "perpetual_futures",
                        "tick_size": tick,
                        "underlying": x.get("baseAsset"),
                    })
            if out:
                majors = list(delta._SEED_PRICES.keys())
                order = {s: i for i, s in enumerate(majors)}
                out.sort(key=lambda p: (order.get(p["symbol"], len(majors)), p["symbol"]))
                return {"source": "binancefutures", "products": out}
        except Exception:
            pass
        prods = [{"symbol": s, "description": s.replace("USD", "USDT"), "contract_type": "perpetual_futures",
                  "tick_size": None, "underlying": s.replace("USD", "")}
                 for s in delta._SEED_PRICES.keys()]
        return {"source": SIM, "products": prods}

    async def ticker(self, symbol):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                stats, prem, oi = await asyncio.gather(
                    _get(client, "/fapi/v1/ticker/24hr", {"symbol": symbol}),
                    _get(client, "/fapi/v1/premiumIndex", {"symbol": symbol}),
                    _get(client, "/fapi/v1/openInterest", {"symbol": symbol}),
                    return_exceptions=True,
                )
            stats = stats if isinstance(stats, dict) else {}
            prem = prem if isinstance(prem, dict) else {}
            oi = oi if isinstance(oi, dict) else {}
            price = _fnum(stats.get("lastPrice")) or _fnum(prem.get("markPrice"))
            if price:
                nft = prem.get("nextFundingTime")
                return unified.ticker(
                    "binancefutures", canon, price,
                    change=_fnum(stats.get("priceChangePercent")),
                    high=_fnum(stats.get("highPrice")), low=_fnum(stats.get("lowPrice")),
                    volume=_fnum(stats.get("volume")),
                    mark_price=_fnum(prem.get("markPrice")) or price,
                    index_price=_fnum(prem.get("indexPrice")),
                    oi=_fnum(oi.get("openInterest")),
                    funding_rate=_fnum(prem.get("lastFundingRate")),
                    next_funding_time=int(nft) if nft else None)
        except Exception:
            pass
        return self._sim_ticker(canon)

    async def orderbook(self, symbol, depth=20):
        canon = self.to_canonical(symbol)
        limit = next((l for l in _OB_LIMITS if l >= depth), 100)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/fapi/v1/depth", {"symbol": symbol, "limit": limit})
            bids = [[float(p), float(s)] for p, s in res.get("bids", [])[:depth]]
            asks = [[float(p), float(s)] for p, s in res.get("asks", [])[:depth]]
            if bids and asks:
                return unified.orderbook("binancefutures", canon, bids, asks)
        except Exception:
            pass
        return self._sim_orderbook(canon, depth)

    async def trades(self, symbol, limit=30):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/fapi/v1/trades", {"symbol": symbol, "limit": min(limit, 1000)})
            rows = [{"price": float(t["price"]), "size": float(t["qty"]),
                     "side": "sell" if t.get("isBuyerMaker") else "buy",
                     "ts": t.get("time")} for t in res[:limit]]
            if rows:
                return unified.trades("binancefutures", canon, rows)
        except Exception:
            pass
        return self._sim_trades(canon, limit)

    async def candles(self, symbol, resolution="5m", count=200):
        canon = self.to_canonical(symbol)
        iv = _INTERVALS.get(resolution, "5m")
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await _get(client, "/fapi/v1/klines",
                                 {"symbol": symbol, "interval": iv, "limit": min(count, 1500)})
            rows = [{"time": int(c[0]) // 1000, "open": float(c[1]), "high": float(c[2]),
                     "low": float(c[3]), "close": float(c[4]), "volume": float(c[5])}
                    for c in res]
            if rows:
                return unified.candles("binancefutures", canon, resolution, rows)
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
                "volume": round(random.uniform(20_000, 250_000), 2),
                "mark_price": round(price, 4),
                "index_price": round(price * (1 + random.uniform(-0.0004, 0.0004)), 4),
                "oi": round(random.uniform(2_000_000, 80_000_000), 0),
                "funding_rate": round(random.uniform(-0.0005, 0.0005), 6),
                "next_funding_time": _next_funding_ms(),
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
