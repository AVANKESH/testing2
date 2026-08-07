"""CoinEx SPOT public market-data plugin (CoinEx v2 API).

Public data only. api.coinex.com/v2/spot/*. Unified model. Map BTCUSD<->BTCUSDT.
Spot: no funding/OI. Simulated fallback `source="coinex-sim"`.
"""
import httpx

from exchanges.base import ExchangePlugin
from exchanges import unified, simfeed
import delta

REST = "https://api.coinex.com/v2"
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_PERIODS = {"1m": "1min", "3m": "3min", "5m": "5min", "15m": "15min", "30m": "30min",
            "1h": "1hour", "4h": "4hour", "1d": "1day", "1w": "1week"}
_OB_LIMITS = [5, 10, 20, 50]
SIM = "coinex-sim"


async def _get(client, path, params=None):
    r = await client.get(REST + path, params=params)
    r.raise_for_status()
    body = r.json()
    if body.get("code") != 0:
        raise RuntimeError(f"CoinEx {body.get('code')}: {body.get('message')}")
    return body.get("data")


def _fnum(v):
    try:
        return float(v) if v not in (None, "") else None
    except Exception:
        return None


class CoinexPlugin(ExchangePlugin):
    code = "coinex"
    name = "CoinEx"
    rate_limit_rps = 12.0
    capabilities = {"public_data": True, "private_trading": False, "websocket": True}

    def to_native(self, s):
        s = s.upper()
        if s.endswith("USDT"):
            return s
        return (s[:-3] if s.endswith("USD") else s) + "USDT"

    def to_canonical(self, s):
        s = s.upper()
        return (s[:-4] + "USD") if s.endswith("USDT") else s

    async def products(self):
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                data = await _get(client, "/spot/market")
            out = [{"symbol": self.to_canonical(x["market"]), "description": x["market"],
                    "contract_type": "spot", "tick_size": None, "underlying": x.get("base_ccy")}
                   for x in data if x.get("quote_ccy") == "USDT" and x.get("is_api_trading_available", True)]
            if out:
                majors = list(delta._SEED_PRICES.keys())
                order = {s: i for i, s in enumerate(majors)}
                out.sort(key=lambda p: (order.get(p["symbol"], len(majors)), p["symbol"]))
                return {"source": "coinex", "products": out}
        except Exception:
            pass
        prods = [{"symbol": s, "description": s.replace("USD", "USDT"), "contract_type": "spot",
                  "tick_size": None, "underlying": s.replace("USD", "")} for s in delta._SEED_PRICES.keys()]
        return {"source": SIM, "products": prods}

    async def ticker(self, symbol):
        canon = self.to_canonical(symbol)
        native = self.to_native(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                data = await _get(client, "/spot/ticker", {"market": native})
            d = (data or [{}])[0]
            price = _fnum(d.get("last"))
            if price:
                op = _fnum(d.get("open"))
                return unified.ticker(
                    "coinex", canon, price,
                    change=round((price - op) / op * 100, 3) if op else None,
                    high=_fnum(d.get("high")), low=_fnum(d.get("low")), volume=_fnum(d.get("volume")),
                    mark_price=price, index_price=None, oi=None, funding_rate=None)
        except Exception:
            pass
        return simfeed.sim_ticker(SIM, canon, perp=False)

    async def orderbook(self, symbol, depth=20):
        canon = self.to_canonical(symbol)
        native = self.to_native(symbol)
        limit = next((l for l in _OB_LIMITS if l >= depth), 50)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                data = await _get(client, "/spot/depth", {"market": native, "limit": limit, "interval": "0"})
            dep = (data or {}).get("depth") or {}
            bids = [[float(p), float(a)] for p, a in dep.get("bids", [])[:depth]]
            asks = [[float(p), float(a)] for p, a in dep.get("asks", [])[:depth]]
            if bids and asks:
                return unified.orderbook("coinex", canon, bids, asks)
        except Exception:
            pass
        return simfeed.sim_orderbook(SIM, canon, depth)

    async def trades(self, symbol, limit=30):
        canon = self.to_canonical(symbol)
        native = self.to_native(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                data = await _get(client, "/spot/deals", {"market": native, "limit": min(limit, 1000)})
            rows = [{"price": float(t["price"]), "size": float(t["amount"]),
                     "side": "buy" if str(t.get("side")).lower() == "buy" else "sell",
                     "ts": t.get("created_at")} for t in (data or [])[:limit]]
            if rows:
                return unified.trades("coinex", canon, rows)
        except Exception:
            pass
        return simfeed.sim_trades(SIM, canon, limit)

    async def candles(self, symbol, resolution="5m", count=200):
        canon = self.to_canonical(symbol)
        native = self.to_native(symbol)
        period = _PERIODS.get(resolution, "5min")
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                data = await _get(client, "/spot/kline", {"market": native, "period": period, "limit": min(count, 1000)})
            rows = [{"time": int(c["created_at"]) // 1000, "open": float(c["open"]), "high": float(c["high"]),
                     "low": float(c["low"]), "close": float(c["close"]), "volume": float(c["volume"])}
                    for c in (data or [])][-count:]
            if rows:
                return unified.candles("coinex", canon, resolution, rows)
        except Exception:
            pass
        return simfeed.sim_candles(SIM, canon, resolution, count)
