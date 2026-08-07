"""Delta Exchange plugin.

Wraps the existing low-level Delta REST client (`delta.py`) — which already returns
unified dicts and handles the simulated fallback — behind the ExchangePlugin
interface. Canonical symbols equal Delta's native symbols (e.g. BTCUSD), so mapping
is identity. Full public + private (signed) support, preserving current behavior.
"""
import delta
from exchanges.base import ExchangePlugin


class DeltaPlugin(ExchangePlugin):
    code = "delta"
    name = "Delta Exchange"
    rate_limit_rps = 40.0  # generous: preserves existing polling cadence without throttling
    capabilities = {"public_data": True, "private_trading": True, "websocket": True}

    # ---- public ----
    async def products(self):
        return await delta.get_products()

    async def ticker(self, symbol):
        return await delta.get_ticker(symbol)

    async def orderbook(self, symbol, depth=20):
        return await delta.get_orderbook(symbol, depth)

    async def trades(self, symbol, limit=30):
        return await delta.get_recent_trades(symbol, limit)

    async def candles(self, symbol, resolution="5m", count=200):
        return await delta.get_candles(symbol, resolution, count)

    # ---- private ----
    async def test_connectivity(self, api_key, api_secret):
        return await delta.test_connectivity(api_key, api_secret)

    async def place_order(self, api_key, api_secret, payload):
        return await delta.signed_request(api_key, api_secret, "POST", "/v2/orders", payload=payload)
