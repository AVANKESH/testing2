"""HTX (Huobi) SPOT public market-data plugin.

Public data only. Official HTX SPOT REST (api.huobi.pro). Normalized to the unified
model: tickers, candles, order book, trades. Symbol mapping: canonical BTCUSD <->
native btcusdt (lowercase). Spot: no funding/OI. Simulated fallback `source="htx-sim"`.
"""
import httpx

from exchanges.base import ExchangePlugin
from exchanges import unified, simfeed
import delta

REST = "https://api.huobi.pro"
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_PERIODS = {"1m": "1min", "3m": "5min", "5m": "5min", "15m": "15min", "30m": "30min",
            "1h": "60min", "4h": "4hour", "1d": "1day", "1w": "1week"}
SIM = "htx-sim"


async def _get(client, path, params=None):
    r = await client.get(REST + path, params=params)
    r.raise_for_status()
    body = r.json()
    if body.get("status") == "error":
        raise RuntimeError(f"HTX {body.get('err-code')}: {body.get('err-msg')}")
    return body


def _fnum(v):
    try:
        return float(v) if v not in (None, "") else None
    except Exception:
        return None


class HtxPlugin(ExchangePlugin):
    code = "htx"
    name = "HTX"
    rate_limit_rps = 10.0
    capabilities = {"public_data": True, "private_trading": False, "websocket": True}

    # canonical BTCUSD <-> native btcusdt
    def to_native(self, s):
        s = s.upper()
        base = s[:-4] if s.endswith("USDT") else (s[:-3] if s.endswith("USD") else s)
        return f"{base}usdt".lower()

    def to_canonical(self, s):
        s = s.lower()
        base = s[:-4] if s.endswith("usdt") else s
        return f"{base.upper()}USD"

    async def products(self):
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                body = await _get(client, "/v1/common/symbols")
            out = []
            for x in body.get("data", []):
                if x.get("quote-currency") == "usdt" and x.get("state") == "online":
                    out.append({
                        "symbol": self.to_canonical(x["symbol"]),
                        "description": x["symbol"],
                        "contract_type": "spot",
                        "tick_size": None,
                        "underlying": (x.get("base-currency") or "").upper(),
                    })
            if out:
                majors = list(delta._SEED_PRICES.keys())
                order = {s: i for i, s in enumerate(majors)}
                out.sort(key=lambda p: (order.get(p["symbol"], len(majors)), p["symbol"]))
                return {"source": "htx", "products": out}
        except Exception:
            pass
        prods = [{"symbol": s, "description": s.replace("USD", "usdt").lower(), "contract_type": "spot",
                  "tick_size": None, "underlying": s.replace("USD", "")} for s in delta._SEED_PRICES.keys()]
        return {"source": SIM, "products": prods}

    async def ticker(self, symbol):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                body = await _get(client, "/market/detail/merged", {"symbol": symbol})
            t = body.get("tick") or {}
            price = _fnum(t.get("close"))
            if price:
                op = _fnum(t.get("open"))
                change = round((price - op) / op * 100, 3) if op else None
                return unified.ticker(
                    "htx", canon, price,
                    change=change, high=_fnum(t.get("high")), low=_fnum(t.get("low")),
                    volume=_fnum(t.get("amount")),
                    mark_price=price, index_price=None, oi=None, funding_rate=None)
        except Exception:
            pass
        return simfeed.sim_ticker(SIM, canon, perp=False)

    async def orderbook(self, symbol, depth=20):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                body = await _get(client, "/market/depth", {"symbol": symbol, "type": "step0"})
            t = body.get("tick") or {}
            bids = [[float(p), float(s)] for p, s in t.get("bids", [])[:depth]]
            asks = [[float(p), float(s)] for p, s in t.get("asks", [])[:depth]]
            if bids and asks:
                return unified.orderbook("htx", canon, bids, asks)
        except Exception:
            pass
        return simfeed.sim_orderbook(SIM, canon, depth)

    async def trades(self, symbol, limit=30):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                body = await _get(client, "/market/history/trade", {"symbol": symbol, "size": min(limit, 100)})
            rows = []
            for blk in body.get("data", []):
                for t in blk.get("data", []):
                    rows.append({"price": float(t["price"]), "size": float(t["amount"]),
                                 "side": "buy" if str(t.get("direction")).lower() == "buy" else "sell",
                                 "ts": t.get("ts")})
            rows = rows[:limit]
            if rows:
                return unified.trades("htx", canon, rows)
        except Exception:
            pass
        return simfeed.sim_trades(SIM, canon, limit)

    async def candles(self, symbol, resolution="5m", count=200):
        canon = self.to_canonical(symbol)
        period = _PERIODS.get(resolution, "5min")
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                body = await _get(client, "/market/history/kline",
                                  {"symbol": symbol, "period": period, "size": min(count, 2000)})
            # HTX returns newest-first: {id(s), open, close, low, high, amount, vol}
            rows = [{"time": int(c["id"]), "open": float(c["open"]), "high": float(c["high"]),
                     "low": float(c["low"]), "close": float(c["close"]), "volume": float(c.get("amount", 0))}
                    for c in reversed(body.get("data", []))][-count:]
            if rows:
                return unified.candles("htx", canon, resolution, rows)
        except Exception:
            pass
        return simfeed.sim_candles(SIM, canon, resolution, count)
