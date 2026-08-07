"""Step 7 — CoinEx SPOT + FUTURES public market-data plugin regression tests."""
import asyncio
import json
import os
import time
import pytest
import requests
import websockets

BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
WS_URL = BASE_URL.replace("https://", "wss://").replace("http://", "ws://") + "/api/ws"
CREDS = {"email": "owner@quantdesk.io", "password": "QuantDesk!2026"}
SPOT_SRC = {"coinex", "coinex-sim"}
PERP_SRC = {"coinexfutures", "coinexfutures-sim"}


@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json=CREDS, timeout=15)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    if r.json().get("mfa_required"):
        pytest.skip("Owner MFA enabled")
    return s


@pytest.fixture(scope="module")
def cookie_header(session):
    return "; ".join(f"{k}={v}" for k, v in session.cookies.items())


class TestRegistry:
    def test_lists_coinex_venues(self, session):
        codes = {x["code"] for x in session.get(f"{BASE_URL}/api/market/exchanges", timeout=10).json()["exchanges"]}
        assert {"coinex", "coinexfutures", "delta"} <= codes, f"got {codes}"


@pytest.mark.parametrize("symbol", ["BTCUSD", "ETHUSD", "SOLUSD"])
class TestCoinexSpot:
    def test_ticker(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/ticker/{symbol}?exchange=coinex", timeout=15).json()
        assert d["source"] in SPOT_SRC and d["symbol"] == symbol and d["price"] > 0
        assert d["funding_rate"] is None and d["oi"] is None

    def test_orderbook(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/orderbook/{symbol}?exchange=coinex&depth=15", timeout=15).json()
        assert d["source"] in SPOT_SRC and d["bids"][0][0] < d["asks"][0][0]

    def test_trades(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/trades/{symbol}?exchange=coinex&limit=20", timeout=15).json()
        assert d["source"] in SPOT_SRC and len(d["trades"]) > 0
        assert all(t["side"] in ("buy", "sell") for t in d["trades"])

    def test_candles(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/candles/{symbol}?exchange=coinex&resolution=5m&count=40", timeout=15).json()
        assert d["source"] in SPOT_SRC and len(d["candles"]) == 40
        assert [c["time"] for c in d["candles"]] == sorted(c["time"] for c in d["candles"])


@pytest.mark.parametrize("symbol", ["BTCUSD", "ETHUSD"])
class TestCoinexFutures:
    def test_ticker_perp_fields(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/ticker/{symbol}?exchange=coinexfutures", timeout=15).json()
        assert d["source"] in PERP_SRC and d["symbol"] == symbol
        assert d["price"] > 0 and d["mark_price"] > 0
        assert isinstance(d["index_price"], (int, float)) and d["index_price"] > 0
        assert isinstance(d["oi"], (int, float)) and d["oi"] > 0
        assert isinstance(d["funding_rate"], (int, float))
        assert isinstance(d["next_funding_time"], (int, float)) and d["next_funding_time"] > time.time() * 1000

    def test_orderbook(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/orderbook/{symbol}?exchange=coinexfutures&depth=15", timeout=15).json()
        assert d["source"] in PERP_SRC and d["bids"][0][0] < d["asks"][0][0]

    def test_candles(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/candles/{symbol}?exchange=coinexfutures&resolution=5m&count=30", timeout=15).json()
        assert d["source"] in PERP_SRC and len(d["candles"]) == 30
        assert [c["time"] for c in d["candles"]] == sorted(c["time"] for c in d["candles"])


class TestMappingAndRegression:
    def test_btcusdt_maps(self, session):
        d = session.get(f"{BASE_URL}/api/market/ticker/BTCUSDT?exchange=coinex", timeout=15).json()
        assert d["symbol"] == "BTCUSD"

    def test_futures_products_perp(self, session):
        d = session.get(f"{BASE_URL}/api/market/products?exchange=coinexfutures", timeout=20).json()
        assert d["source"] in PERP_SRC and d["products"][0]["symbol"] == "BTCUSD"

    def test_delta_still_real(self, session):
        d = session.get(f"{BASE_URL}/api/market/ticker/BTCUSD", timeout=15).json()
        assert d["source"] == "delta" and d["price"] > 0


@pytest.mark.asyncio
class TestWebSocketStreaming:
    async def _collect(self, cookie_header, exchange):
        async with websockets.connect(WS_URL, additional_headers=[("Cookie", cookie_header)], open_timeout=10) as ws:
            await ws.send(json.dumps({"action": "subscribe", "exchange": exchange, "symbols": ["BTCUSD"]}))
            msgs, deadline = [], time.time() + 6
            while time.time() < deadline:
                try:
                    msgs.append(json.loads(await asyncio.wait_for(ws.recv(), timeout=deadline - time.time() + 0.1)))
                except Exception:
                    break
            await ws.send(json.dumps({"action": "unsubscribe", "exchange": exchange, "symbols": ["BTCUSD"]}))
        return msgs

    async def test_coinex_ws(self, cookie_header):
        msgs = await self._collect(cookie_header, "coinex")
        assert msgs and "snapshot" in {m.get("type") for m in msgs}
        assert all(m.get("exchange") == "coinex" for m in msgs)

    async def test_coinexfutures_ws(self, cookie_header):
        msgs = await self._collect(cookie_header, "coinexfutures")
        assert msgs and "snapshot" in {m.get("type") for m in msgs}
        assert all(m.get("exchange") == "coinexfutures" for m in msgs)
