"""Step 4 — Binance USDT-M Futures public market-data plugin regression tests.

Covers:
- /api/market/exchanges lists binancefutures with correct caps
- Perp REST unified shapes (ticker/orderbook/trades/candles/products) for multiple
  symbols; source in {"binancefutures","binancefutures-sim"}; canonical BTCUSD echo
- Perp fields present & numeric: mark_price, index_price, oi, funding_rate,
  next_funding_time (drives the header funding countdown; must be a FUTURE epoch ms)
- Symbol mapping BTCUSDT -> BTCUSD idempotent
- Delta + Binance-spot regression preserved
- WebSocket streaming for binancefutures (snapshot + frames carry next_funding_time)
"""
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
SRC = {"binancefutures", "binancefutures-sim"}


@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json=CREDS, timeout=15)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    if r.json().get("mfa_required"):
        pytest.skip("Owner MFA is enabled — disable it before running these tests")
    assert "access_token" in s.cookies
    return s


@pytest.fixture(scope="module")
def cookie_header(session):
    return "; ".join(f"{k}={v}" for k, v in session.cookies.items())


class TestExchangesRegistry:
    def test_lists_binancefutures(self, session):
        r = session.get(f"{BASE_URL}/api/market/exchanges", timeout=10)
        assert r.status_code == 200
        body = r.json()
        codes = {x["code"] for x in body["exchanges"]}
        assert {"binancefutures", "binance", "delta"} <= codes, f"got {codes}"
        bf = next(x for x in body["exchanges"] if x["code"] == "binancefutures")
        assert bf["capabilities"] == {"public_data": True, "private_trading": False, "websocket": True}


@pytest.mark.parametrize("symbol", ["BTCUSD", "ETHUSD", "SOLUSD"])
class TestPerpRest:
    def test_ticker_perp_fields(self, session, symbol):
        r = session.get(f"{BASE_URL}/api/market/ticker/{symbol}?exchange=binancefutures", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in SRC
        assert d["symbol"] == symbol
        assert isinstance(d["price"], (int, float)) and d["price"] > 0
        # perp-specific fields must be present and numeric
        assert isinstance(d["mark_price"], (int, float)) and d["mark_price"] > 0
        assert isinstance(d["index_price"], (int, float)) and d["index_price"] > 0
        assert isinstance(d["oi"], (int, float)) and d["oi"] > 0
        assert isinstance(d["funding_rate"], (int, float))
        # next_funding_time must be a future epoch in ms
        assert isinstance(d["next_funding_time"], (int, float))
        assert d["next_funding_time"] > time.time() * 1000, "next funding must be in the future"

    def test_orderbook(self, session, symbol):
        r = session.get(f"{BASE_URL}/api/market/orderbook/{symbol}?exchange=binancefutures&depth=15", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in SRC and d["symbol"] == symbol
        assert len(d["bids"]) > 0 and len(d["asks"]) > 0
        assert d["bids"][0][0] < d["asks"][0][0]

    def test_trades(self, session, symbol):
        r = session.get(f"{BASE_URL}/api/market/trades/{symbol}?exchange=binancefutures&limit=20", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in SRC and d["symbol"] == symbol
        assert len(d["trades"]) > 0
        for t in d["trades"]:
            assert t["side"] in ("buy", "sell")

    def test_candles(self, session, symbol):
        r = session.get(f"{BASE_URL}/api/market/candles/{symbol}?exchange=binancefutures&resolution=5m&count=50", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in SRC and d["resolution"] == "5m"
        rows = d["candles"]
        assert len(rows) == 50
        assert [c["time"] for c in rows] == sorted(c["time"] for c in rows)


class TestMisc:
    def test_products_perp(self, session):
        r = session.get(f"{BASE_URL}/api/market/products?exchange=binancefutures", timeout=20)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in SRC
        assert d["products"][0]["symbol"] == "BTCUSD"
        assert all(p["contract_type"] == "perpetual_futures" for p in d["products"][:5])

    def test_symbol_mapping_idempotent(self, session):
        r = session.get(f"{BASE_URL}/api/market/ticker/BTCUSDT?exchange=binancefutures", timeout=15)
        assert r.status_code == 200
        assert r.json()["symbol"] == "BTCUSD"


class TestRegressionPreserved:
    def test_delta_default_real(self, session):
        d = session.get(f"{BASE_URL}/api/market/ticker/BTCUSD", timeout=15).json()
        assert d["source"] == "delta" and d["price"] > 0

    def test_binance_spot_still_spot(self, session):
        d = session.get(f"{BASE_URL}/api/market/ticker/BTCUSD?exchange=binance", timeout=15).json()
        assert d["source"] in {"binance", "binance-sim"}
        # spot has no funding/oi
        assert d["funding_rate"] is None and d["oi"] is None


@pytest.mark.asyncio
class TestWebSocketStreaming:
    async def test_binancefutures_ws(self, cookie_header):
        headers = [("Cookie", cookie_header)]
        async with websockets.connect(WS_URL, additional_headers=headers, open_timeout=10) as ws:
            await ws.send(json.dumps({"action": "subscribe", "exchange": "binancefutures", "symbols": ["BTCUSD"]}))
            msgs = []
            deadline = time.time() + 6
            while time.time() < deadline:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=deadline - time.time() + 0.1)
                    msgs.append(json.loads(raw))
                except Exception:
                    break
            await ws.send(json.dumps({"action": "unsubscribe", "exchange": "binancefutures", "symbols": ["BTCUSD"]}))
        assert msgs, "no WS messages for binancefutures"
        types = {m.get("type") for m in msgs}
        assert "snapshot" in types
        for m in msgs:
            assert m.get("exchange") == "binancefutures"
        tickers = [m for m in msgs if m.get("type") == "ticker"]
        if tickers:
            td = tickers[0]["data"]
            assert td["source"] in SRC
            assert "next_funding_time" in td and td["next_funding_time"]
            assert "cvd" in td and "imbalance" in td
