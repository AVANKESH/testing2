"""KuCoin FUTURES public market-data plugin (USDT-M perpetuals).

Public data only. Official KuCoin Futures REST (api-futures.kucoin.com). Normalized to
the unified model with real mark/index/funding/OI/next-funding-time.

Symbol mapping: canonical BTCUSD <-> native XBTUSDTM (KuCoin uses XBT for BTC), ETHUSD
<-> ETHUSDTM. Simulated fallback tagged `source="kucoinfutures-sim"`.
"""
import time
import httpx

from exchanges.base import ExchangePlugin
from exchanges import unified, simfeed
import delta

REST = "https://api-futures.kucoin.com"
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
# KuCoin futures kline granularity is in MINUTES
_GRAN = {"1m": 1, "3m": 5, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440, "1w": 10080}
SIM = "kucoinfutures-sim"


async def _get(client, path, params=None):
    r = await client.get(REST + path, params=params)
    r.raise_for_status()
    body = r.json()
    if str(body.get("code")) not in ("200000", "None"):
        raise RuntimeError(f"KuCoinF {body.get('code')}: {body.get('msg')}")
    return body.get("data")


def _fnum(v):
    try:
        return float(v) if v not in (None, "") else None
    except Exception:
        return None


class KucoinFuturesPlugin(ExchangePlugin):
    code = "kucoinfutures"
    name = "KuCoin Futures"
    rate_limit_rps = 15.0
    capabilities = {"public_data": True, "private_trading": False, "websocket": True}

    # canonical BTCUSD <-> native XBTUSDTM (BTC->XBT quirk)
    def to_native(self, s):
        s = s.upper()
        if s.endswith("USDTM"):
            return s
        base = s[:-4] if s.endswith("USDT") else (s[:-3] if s.endswith("USD") else s)
        if base == "BTC":
            base = "XBT"
        return f"{base}USDTM"

    def to_canonical(self, s):
        s = s.upper()
        base = s[:-5] if s.endswith("USDTM") else (s[:-4] if s.endswith("USDT") else s)
        if base == "XBT":
            base = "BTC"
        return f"{base}USD"

    async def products(self):
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                data = await _get(client, "/api/v1/contracts/active")
            out = []
            for x in data:
                if x.get("quoteCurrency") == "USDT" and str(x.get("status")).lower() == "open":
                    out.append({
                        "symbol": self.to_canonical(x["symbol"]),
                        "description": x["symbol"],
                        "contract_type": "perpetual_futures",
                        "tick_size": x.get("tickSize"),
                        "underlying": x.get("baseCurrency"),
                    })
            if out:
                majors = list(delta._SEED_PRICES.keys())
                order = {s: i for i, s in enumerate(majors)}
                out.sort(key=lambda p: (order.get(p["symbol"], len(majors)), p["symbol"]))
                return {"source": "kucoinfutures", "products": out}
        except Exception:
            pass
        prods = [{"symbol": s, "description": ("XBT" if s == "BTCUSD" else s[:-3]) + "USDTM",
                  "contract_type": "perpetual_futures", "tick_size": None,
                  "underlying": s.replace("USD", "")} for s in delta._SEED_PRICES.keys()]
        return {"source": SIM, "products": prods}

    async def ticker(self, symbol):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                d = await _get(client, f"/api/v1/contracts/{symbol}")  # one call has it all
            price = _fnum(d.get("lastTradePrice")) or _fnum(d.get("markPrice"))
            if price:
                nfr = d.get("nextFundingRateTime")  # ms until next funding
                nft = int(time.time() * 1000 + nfr) if isinstance(nfr, (int, float)) else simfeed.next_funding_ms()
                pct = _fnum(d.get("priceChgPct"))
                return unified.ticker(
                    "kucoinfutures", canon, price,
                    change=round(pct * 100, 3) if pct is not None else None,
                    high=_fnum(d.get("highPrice")), low=_fnum(d.get("lowPrice")),
                    volume=_fnum(d.get("volumeOf24h")),
                    mark_price=_fnum(d.get("markPrice")) or price,
                    index_price=_fnum(d.get("indexPrice")),
                    oi=_fnum(d.get("openInterest")),
                    funding_rate=_fnum(d.get("fundingFeeRate")),
                    next_funding_time=nft)
        except Exception:
            pass
        return simfeed.sim_ticker(SIM, canon, perp=True)

    async def orderbook(self, symbol, depth=20):
        canon = self.to_canonical(symbol)
        level = "depth20" if depth <= 20 else "depth100"
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                d = await _get(client, f"/api/v1/level2/{level}", {"symbol": symbol})
            bids = [[float(p), float(s)] for p, s in d.get("bids", [])[:depth]]
            asks = [[float(p), float(s)] for p, s in d.get("asks", [])[:depth]]
            if bids and asks:
                return unified.orderbook("kucoinfutures", canon, bids, asks)
        except Exception:
            pass
        return simfeed.sim_orderbook(SIM, canon, depth)

    async def trades(self, symbol, limit=30):
        canon = self.to_canonical(symbol)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                d = await _get(client, "/api/v1/trade/history", {"symbol": symbol})
            rows = [{"price": float(t["price"]), "size": float(t["size"]),
                     "side": "buy" if str(t.get("side")).lower() == "buy" else "sell",
                     "ts": int(t["ts"]) // 1_000_000 if t.get("ts") else None}
                    for t in (d or [])[:limit]]
            if rows:
                return unified.trades("kucoinfutures", canon, rows)
        except Exception:
            pass
        return simfeed.sim_trades(SIM, canon, limit)

    async def candles(self, symbol, resolution="5m", count=200):
        canon = self.to_canonical(symbol)
        gran = _GRAN.get(resolution, 5)
        try:
            to_ms = int(time.time() * 1000)
            from_ms = to_ms - count * gran * 60 * 1000
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                d = await _get(client, "/api/v1/kline/query",
                               {"symbol": symbol, "granularity": gran, "from": from_ms, "to": to_ms})
            # [[time(ms), open, high, low, close, volume], ...]
            rows = [{"time": int(c[0]) // 1000, "open": float(c[1]), "high": float(c[2]),
                     "low": float(c[3]), "close": float(c[4]), "volume": float(c[5])}
                    for c in (d or [])][-count:]
            if rows:
                return unified.candles("kucoinfutures", canon, resolution, rows)
        except Exception:
            pass
        return simfeed.sim_candles(SIM, canon, resolution, count)
