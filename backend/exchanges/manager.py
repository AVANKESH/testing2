"""Exchange Manager — the single router in front of all exchange plugins.

Responsibilities:
- adapter routing (pick the plugin by `code`),
- symbol mapping (canonical -> native before the call),
- rate-limiting (token bucket per exchange),
- retries with backoff for transient failures (NEVER for order placement — idempotency),
- error normalization (uniform ExchangeError).

Existing callers keep their response shapes: market-data methods return the same
unified dicts the app already consumes.
"""
import asyncio
import time
import logging

from exchanges import registry

logger = logging.getLogger("quantdesk.exchanges")

DEFAULT_CODE = "delta"


class ExchangeError(Exception):
    def __init__(self, exchange, message, code=None):
        self.exchange = exchange
        self.message = message
        self.code = code
        super().__init__(f"[{exchange}] {message}")


class _RateLimiter:
    """Simple async token bucket. Paces calls to ~rps without adding latency
    until the budget is exceeded."""
    def __init__(self, rps: float):
        self.capacity = max(1.0, rps)
        self.tokens = self.capacity
        self.rps = max(0.1, rps)
        self.updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self):
        # Reserve a token under the lock, then release BEFORE sleeping so concurrent
        # callers are not head-of-line blocked behind one waiter.
        async with self._lock:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rps)
            self.updated = now
            self.tokens -= 1.0
            wait = 0.0 if self.tokens >= 0 else (-self.tokens) / self.rps
        if wait > 0:
            await asyncio.sleep(wait)


class ExchangeManager:
    def __init__(self):
        self._plugins = registry.discover()
        self._limiters = {code: _RateLimiter(p.rate_limit_rps) for code, p in self._plugins.items()}

    # ---- registry helpers ----
    def codes(self):
        return list(self._plugins.keys())

    def get(self, code=DEFAULT_CODE):
        return self._plugins.get(code) or self._plugins[DEFAULT_CODE]

    def list(self):
        return [{"code": p.code, "name": p.name, "capabilities": p.capabilities}
                for p in self._plugins.values()]

    def _limiter(self, code):
        return self._limiters.get(code) or self._limiters[DEFAULT_CODE]

    async def _call(self, code, method_name, *args, retries=2, symbol_arg=None, **kwargs):
        plugin = self.get(code)
        # canonical -> native symbol mapping
        args = list(args)
        if symbol_arg is not None and len(args) > symbol_arg:
            args[symbol_arg] = plugin.to_native(args[symbol_arg])
        fn = getattr(plugin, method_name)
        last = None
        for attempt in range(retries + 1):
            try:
                await self._limiter(plugin.code).acquire()
                return await fn(*args, **kwargs)
            except NotImplementedError:
                raise
            except Exception as e:  # transient — retry with backoff
                last = e
                if attempt < retries:
                    await asyncio.sleep(0.15 * (attempt + 1))
        raise ExchangeError(plugin.code, str(last) or f"{method_name} failed")

    # ---- public market data ----
    async def products(self, code=DEFAULT_CODE):
        return await self._call(code, "products")

    async def ticker(self, code, symbol):
        return await self._call(code, "ticker", symbol, symbol_arg=0)

    async def orderbook(self, code, symbol, depth=20):
        return await self._call(code, "orderbook", symbol, depth, symbol_arg=0)

    async def trades(self, code, symbol, limit=30):
        return await self._call(code, "trades", symbol, limit, symbol_arg=0)

    async def candles(self, code, symbol, resolution="5m", count=200):
        return await self._call(code, "candles", symbol, resolution, count, symbol_arg=0)

    # ---- private / trading ----
    async def test_connectivity(self, code, api_key, api_secret):
        return await self._call(code, "test_connectivity", api_key, api_secret, retries=1)

    async def place_order(self, code, api_key, api_secret, payload):
        # NEVER retry order placement — avoids duplicate live orders.
        return await self._call(code, "place_order", api_key, api_secret, payload, retries=0)


manager = ExchangeManager()
