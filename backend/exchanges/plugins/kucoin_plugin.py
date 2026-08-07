"""KuCoin SPOT public market-data plugin.

Public data only. Official KuCoin SPOT REST (api.kucoin.com). Normalized to the
unified model. Symbol mapping: canonical BTCUSD <-> native BTC-USDT.

Spot has no funding/OI (None). Simulated fallback tagged `source="kucoin-sim"`.
"""
import time
import httpx

from exchanges.base import ExchangePlugin
from exchanges import unified, simfeed
import delta

REST = "https://api.kucoin.com"
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_INTERVALS = {"1m": "1min", "3m": "3min", "5m": "5min", "15m": "15min", "30m": "30min",
              "1h": "1hour", "4h": "4hour", "1d": "1day", "1w": "1week"}
SIM = "kucoin-sim"


async def _get(client, path, params=None):
    r = await client.get(REST + path, params=params)
    r.raise_for_status()
    body = r.json()
    if str(body.get("code")) not in ("200000", "None"):
        raise RuntimeError(f"KuCoin {body.get('code')}: {body.get('msg')}")
    return body.get("data")


def _fnum(v):
    try:
        return float(v) if v not in (None, "") else None
    except Exception:
        return None


class KucoinPlugin(ExchangePlugin):
    code = "kucoin"
    name = "KuCoin"
    rate_limit_rps = 15.0
    capabilities = {"public_data": True, "private_trading": False, "websocket": True}

    # canonical BTCUSD <-> native BTC-USDT
    def to_native(self, s):
        s = s.upper()
        if "-" in s:
            return s
        base = s[:-4] if s.endswith("USDT") else (s[:-3] if s.endswith("USD") else s)
        return f"{base}-USDT"

    def to_canonical(self, s):
        s = s.upper()
        base = s.split("-")[0] if "-" in s else (s[:-4] if s.endswith("USDT") else s)
        return f"{base}USD"

    async def products(self):
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                data = await _get(client, "/api/v2/symbols")
            out = []
            for x in data:
                if x.get("quoteCurrency") == "USDT" and x.get("enableTrading"):
                    out.append({
                        "symbol": self.to_canonical(x["symbol"]),
                        "description": x["symbol"],
                        "contract_type": "spot",
                        "tick_size": x.get("priceIncrement"),
                        "underlying": x.get("baseCurrency"),
                    })
            if out:
                majors = list(delta._SEED_PRICES.keys())
                order = {s: i for i, s in enumerate(majors)}
                out.sort(key=lambda p: (order.get(p["symbol"], len(majors)), p["symbol"]))
                return {"source": "kucoin", "products": out}
        except Exception:
            pass
        prods = [{"symbol": s, "description": s.replace("USD", "-USDT"), "contract_type": "spot",
                  "tick_size": None, "underlying": s.replace("USD", "")} for s in delta._SEED_PRICES.keys()]
        return {"source": SIM, "products": prods}

    async def ticker(self, symbol):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                d = await _get(client, "/api/v1/market/stats", {"symbol": symbol})
            price = _fnum(d.get("last"))
            if price:
                pct = _fnum(d.get("changeRate"))
                return unified.ticker(
                    "kucoin", canon, price,
                    change=round(pct * 100, 3) if pct is not None else None,
                    high=_fnum(d.get("high")), low=_fnum(d.get("low")),
                    volume=_fnum(d.get("vol")),
                    mark_price=price, index_price=None, oi=None, funding_rate=None)
        except Exception:
            pass
        return simfeed.sim_ticker(SIM, canon, perp=False)

    async def orderbook(self, symbol, depth=20):
        canon = self.to_canonical(symbol)
        level = "level2_20" if depth <= 20 else "level2_100"
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                d = await _get(client, f"/api/v1/market/orderbook/{level}", {"symbol": symbol})
            bids = [[float(p), float(s)] for p, s in d.get("bids", [])[:depth]]
            asks = [[float(p), float(s)] for p, s in d.get("asks", [])[:depth]]
            if bids and asks:
                return unified.orderbook("kucoin", canon, bids, asks)
        except Exception:
            pass
        return simfeed.sim_orderbook(SIM, canon, depth)

    async def trades(self, symbol, limit=30):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                d = await _get(client, "/api/v1/market/histories", {"symbol": symbol})
            rows = [{"price": float(t["price"]), "size": float(t["size"]),
                     "side": "buy" if str(t.get("side")).lower() == "buy" else "sell",
                     "ts": int(t["time"]) // 1_000_000 if t.get("time") else None}  # ns -> ms
                    for t in (d or [])[-limit:]][::-1]
            if rows:
                return unified.trades("kucoin", canon, rows)
        except Exception:
            pass
        return simfeed.sim_trades(SIM, canon, limit)

    async def candles(self, symbol, resolution="5m", count=200):
        canon = self.to_canonical(symbol)
        typ = _INTERVALS.get(resolution, "5min")
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                d = await _get(client, "/api/v1/market/candles", {"symbol": symbol, "type": typ})
            # KuCoin returns newest-first: [time(s), open, close, high, low, volume, turnover]
            rows = [{"time": int(c[0]), "open": float(c[1]), "close": float(c[2]),
                     "high": float(c[3]), "low": float(c[4]), "volume": float(c[5])}
                    for c in reversed(d or [])][-count:]
            if rows:
                return unified.candles("kucoin", canon, resolution, rows)
        except Exception:
            pass
        return simfeed.sim_candles(SIM, canon, resolution, count)
