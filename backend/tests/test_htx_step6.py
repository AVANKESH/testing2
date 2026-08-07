"""Step 6 — HTX (Huobi) SPOT public market-data plugin regression tests."""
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
SRC = {"htx", "htx-sim"}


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
    def test_lists_htx(self, session):
        codes = {x["code"] for x in session.get(f"{BASE_URL}/api/market/exchanges", timeout=10).json()["exchanges"]}
        assert {"htx", "delta"} <= codes, f"got {codes}"


@pytest.mark.parametrize("symbol", ["BTCUSD", "ETHUSD", "SOLUSD"])
class TestHtxRest:
    def test_ticker(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/ticker/{symbol}?exchange=htx", timeout=15).json()
        assert d["source"] in SRC and d["symbol"] == symbol
        assert d["price"] > 0
        assert d["funding_rate"] is None and d["oi"] is None  # spot
        assert d["ts"]

    def test_orderbook(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/orderbook/{symbol}?exchange=htx&depth=15", timeout=15).json()
        assert d["source"] in SRC and d["bids"] and d["asks"]
        assert d["bids"][0][0] < d["asks"][0][0]

    def test_trades(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/trades/{symbol}?exchange=htx&limit=20", timeout=15).json()
        assert d["source"] in SRC and len(d["trades"]) > 0
        assert all(t["side"] in ("buy", "sell") for t in d["trades"])

    def test_candles(self, session, symbol):
        d = session.get(f"{BASE_URL}/api/market/candles/{symbol}?exchange=htx&resolution=5m&count=40", timeout=15).json()
        assert d["source"] in SRC and d["resolution"] == "5m"
        assert len(d["candles"]) == 40
        assert [c["time"] for c in d["candles"]] == sorted(c["time"] for c in d["candles"])


class TestMappingAndRegression:
    def test_products_majors_first(self, session):
        d = session.get(f"{BASE_URL}/api/market/products?exchange=htx", timeout=20).json()
        assert d["source"] in SRC
        assert d["products"][0]["symbol"] == "BTCUSD"
        assert all(not p["symbol"].endswith("USDT") for p in d["products"])

    def test_btcusdt_maps(self, session):
        d = session.get(f"{BASE_URL}/api/market/ticker/BTCUSDT?exchange=htx", timeout=15).json()
        assert d["symbol"] == "BTCUSD"

    def test_delta_still_real(self, session):
        d = session.get(f"{BASE_URL}/api/market/ticker/BTCUSD", timeout=15).json()
        assert d["source"] == "delta" and d["price"] > 0


@pytest.mark.asyncio
class TestWebSocketStreaming:
    async def test_htx_ws(self, cookie_header):
        async with websockets.connect(WS_URL, additional_headers=[("Cookie", cookie_header)], open_timeout=10) as ws:
            await ws.send(json.dumps({"action": "subscribe", "exchange": "htx", "symbols": ["BTCUSD"]}))
            msgs, deadline = [], time.time() + 6
            while time.time() < deadline:
                try:
                    msgs.append(json.loads(await asyncio.wait_for(ws.recv(), timeout=deadline - time.time() + 0.1)))
                except Exception:
                    break
            await ws.send(json.dumps({"action": "unsubscribe", "exchange": "htx", "symbols": ["BTCUSD"]}))
        assert msgs and "snapshot" in {m.get("type") for m in msgs}
        assert all(m.get("exchange") == "htx" for m in msgs)
