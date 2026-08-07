"""Common exchange plugin interface.

Public market-data methods are required. Private/trading methods are optional so a
new venue can ship with public data first and add credentials/order-routing later
WITHOUT any architectural change (the manager reports capabilities).

Symbol mapping: the app speaks a *canonical* symbol (e.g. BTCUSD). Each plugin maps
canonical <-> its native symbol (e.g. BTCUSDT / BTC-USDT). Default is identity.
"""
from abc import ABC, abstractmethod


class ExchangePlugin(ABC):
    code: str = "base"
    name: str = "Base"
    # requests/second budget the manager will pace calls to (per exchange)
    rate_limit_rps: float = 10.0
    capabilities: dict = {"public_data": True, "private_trading": False, "websocket": False}

    # ---- symbol mapping (canonical <-> native) ----
    def to_native(self, canonical: str) -> str:
        return canonical

    def to_canonical(self, native: str) -> str:
        return native

    # ---- public market data (required) ----
    @abstractmethod
    async def products(self): ...
    @abstractmethod
    async def ticker(self, symbol): ...
    @abstractmethod
    async def orderbook(self, symbol, depth=20): ...
    @abstractmethod
    async def trades(self, symbol, limit=30): ...
    @abstractmethod
    async def candles(self, symbol, resolution="5m", count=200): ...

    # ---- private / trading (optional) ----
    async def test_connectivity(self, api_key, api_secret):
        raise NotImplementedError(f"{self.code}: private API not implemented yet")

    async def place_order(self, api_key, api_secret, payload):
        raise NotImplementedError(f"{self.code}: order placement not implemented yet")
