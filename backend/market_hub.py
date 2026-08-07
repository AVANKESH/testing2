"""Market data hub: one upstream producer per (exchange, symbol), fanned out to
all clients via Redis Pub/Sub (with in-process fallback). Computes CVD and
order-book imbalance on the hot path so every subscriber shares one feed.

Exchange-aware: streams are keyed as "{exchange}:{symbol}". All public methods
default `exchange="delta"` so existing Delta call sites are unchanged.
"""
import asyncio
import json
import os
import logging
from collections import deque

from exchanges.manager import manager, DEFAULT_CODE

logger = logging.getLogger("quantdesk.hub")
REDIS_URL = os.environ.get("REDIS_URL")
POLL_INTERVAL = 0.8


def _key(exchange, symbol):
    return f"{exchange}:{symbol}"


class MarketHub:
    def __init__(self):
        self.redis = None
        self.tasks = {}          # key -> asyncio.Task
        self.refcount = {}       # key -> int
        self.latest = {}         # key -> {ticker, orderbook, cvd, imbalance}
        self._cvd = {}           # key -> float
        self._seen = {}          # key -> deque of trade signatures
        self._local_subs = {}    # key -> set[asyncio.Queue]

    async def start(self):
        if not REDIS_URL:
            return
        try:
            import redis.asyncio as aioredis
            self.redis = aioredis.from_url(REDIS_URL, decode_responses=True)
            await self.redis.ping()
            logger.info("MarketHub connected to Redis")
        except Exception as e:
            logger.warning("Redis unavailable, using in-process fanout: %s", e)
            self.redis = None

    def price(self, symbol, exchange=DEFAULT_CODE):
        t = self.latest.get(_key(exchange, symbol), {}).get("ticker")
        if not t:
            return None
        return t.get("mark_price") if t.get("mark_price") is not None else t.get("price")

    async def _publish(self, key, msg):
        data = json.dumps(msg)
        if self.redis:
            try:
                await self.redis.publish(f"md:{key}", data)
            except Exception:
                pass
        for q in list(self._local_subs.get(key, ())):
            try:
                q.put_nowait(data)
            except asyncio.QueueFull:
                pass

    def _update_cvd(self, key, trades):
        seen = self._seen.setdefault(key, deque(maxlen=400))
        seen_set = set(seen)
        delta_sum = 0.0
        for t in trades:
            sig = f"{t.get('ts')}:{t['price']}:{t['size']}"
            if sig in seen_set:
                continue
            seen.append(sig)
            seen_set.add(sig)
            delta_sum += t["size"] if t["side"] == "buy" else -t["size"]
        self._cvd[key] = self._cvd.get(key, 0.0) + delta_sum
        return self._cvd[key]

    @staticmethod
    def _imbalance(ob):
        bids = ob.get("bids", [])[:10]
        asks = ob.get("asks", [])[:10]
        bv = sum(q for _, q in bids)
        av = sum(q for _, q in asks)
        tot = bv + av
        return round((bv - av) / tot, 4) if tot else 0.0

    async def _producer(self, exchange, symbol):
        key = _key(exchange, symbol)
        logger.info("hub producer start %s", key)
        try:
            while True:
                try:
                    tk = await manager.ticker(exchange, symbol)
                    ob = await manager.orderbook(exchange, symbol, 20)
                    tr = await manager.trades(exchange, symbol, 25)
                    cvd = self._update_cvd(key, tr.get("trades", []))
                    imb = self._imbalance(ob)
                    tk["cvd"] = round(cvd, 3)
                    tk["imbalance"] = imb
                    self.latest[key] = {"ticker": tk, "orderbook": ob,
                                        "trades": tr, "cvd": cvd, "imbalance": imb}
                    await self._publish(key, {"type": "ticker", "exchange": exchange, "symbol": symbol, "data": tk})
                    await self._publish(key, {"type": "orderbook", "exchange": exchange, "symbol": symbol, "data": ob})
                    await self._publish(key, {"type": "trades", "exchange": exchange, "symbol": symbol, "data": tr})
                except Exception as e:
                    logger.debug("producer %s error %s", key, e)
                await asyncio.sleep(POLL_INTERVAL)
        except asyncio.CancelledError:
            logger.info("hub producer stop %s", key)
            raise

    def ensure(self, symbol, exchange=DEFAULT_CODE):
        key = _key(exchange, symbol)
        self.refcount[key] = self.refcount.get(key, 0) + 1
        if key not in self.tasks or self.tasks[key].done():
            self.tasks[key] = asyncio.create_task(self._producer(exchange, symbol))

    def release(self, symbol, exchange=DEFAULT_CODE):
        key = _key(exchange, symbol)
        self.refcount[key] = max(0, self.refcount.get(key, 0) - 1)
        if self.refcount[key] == 0:
            t = self.tasks.pop(key, None)
            if t:
                t.cancel()
            self.latest.pop(key, None)
            self._cvd.pop(key, None)
            self._seen.pop(key, None)
            self._local_subs.pop(key, None)
            self.refcount.pop(key, None)

    async def snapshot(self, symbol, exchange=DEFAULT_CODE):
        key = _key(exchange, symbol)
        if key not in self.latest:
            self.ensure(symbol, exchange)
            for _ in range(15):
                if key in self.latest:
                    break
                await asyncio.sleep(0.1)
        return self.latest.get(key)

    def add_local(self, key, q):
        self._local_subs.setdefault(key, set()).add(q)

    def remove_local(self, key, q):
        self._local_subs.get(key, set()).discard(q)

    async def stop(self):
        for t in self.tasks.values():
            t.cancel()


hub = MarketHub()
