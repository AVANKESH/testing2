"""Backward-compatible broker facade.

Historically the app called `brokers.get_adapter(code)` and used `.ticker/.orderbook/
.trades/.candles/.products/.test_connectivity/.place_order`. That contract is kept,
but every call now routes through the multi-exchange `ExchangeManager` (retries,
rate-limiting, symbol mapping, error normalization). New code should prefer
`exchanges.manager.manager` directly.
"""
from exchanges.manager import manager, DEFAULT_CODE


class _AdapterProxy:
    """Thin per-exchange proxy that forwards to the ExchangeManager."""
    def __init__(self, code):
        self.code = code

    @property
    def name(self):
        return manager.get(self.code).name

    async def products(self):
        return await manager.products(self.code)

    async def ticker(self, symbol):
        return await manager.ticker(self.code, symbol)

    async def orderbook(self, symbol, depth=20):
        return await manager.orderbook(self.code, symbol, depth)

    async def trades(self, symbol, limit=30):
        return await manager.trades(self.code, symbol, limit)

    async def candles(self, symbol, resolution="5m", count=200):
        return await manager.candles(self.code, symbol, resolution, count)

    async def test_connectivity(self, api_key, api_secret):
        return await manager.test_connectivity(self.code, api_key, api_secret)

    async def place_order(self, api_key, api_secret, payload):
        return await manager.place_order(self.code, api_key, api_secret, payload)


def get_adapter(code: str = DEFAULT_CODE) -> _AdapterProxy:
    return _AdapterProxy(code if code in manager.codes() else DEFAULT_CODE)


def list_adapters():
    return manager.list()
