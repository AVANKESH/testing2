"""Step 3 — Binance SPOT public market-data plugin regression tests.

Covers:
- /api/market/exchanges lists binance with correct caps (public_data, no trading, ws)
- Binance REST unified shapes (ticker/orderbook/trades/candles/products) for multiple
  symbols with source in {"binance","binance-sim"} and canonical BTCUSD symbol echo
- Spot semantics: funding_rate / oi keys present (None on spot) but shape intact
- Symbol mapping: BTCUSD and BTCUSDT both work idempotently on binance
- Delta regression: default (no exchange) still source=delta
- WebSocket streaming for binance (snapshot + periodic frames, exchange tag)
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
BINANCE_SOURCES = {"binance", "binance-sim"}


@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json=CREDS, timeout=15)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    if r.json().get("mfa_required"):
        pytest.skip("Owner MFA is enabled — disable it before running these tests")
    assert "access_token" in s.cookies, "no access_token cookie"
    return s


@pytest.fixture(scope="module")
def cookie_header(session):
    return "; ".join(f"{k}={v}" for k, v in session.cookies.items())


class TestExchangesRegistry:
    def test_exchanges_lists_binance(self, session):
        r = session.get(f"{BASE_URL}/api/market/exchanges", timeout=10)
        assert r.status_code == 200
        body = r.json()
        codes = {x["code"] for x in body["exchanges"]}
        assert "binance" in codes, f"binance missing from {codes}"
        assert "delta" in codes, "delta must still be present (no regression)"
        bn = next(x for x in body["exchanges"] if x["code"] == "binance")
        caps = bn["capabilities"]
        assert caps["public_data"] is True
        assert caps["private_trading"] is False
        assert caps["websocket"] is True


@pytest.mark.parametrize("symbol", ["BTCUSD", "ETHUSD", "SOLUSD"])
class TestBinanceRest:
    def test_ticker_shape(self, session, symbol):
        r = session.get(f"{BASE_URL}/api/market/ticker/{symbol}?exchange=binance", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BINANCE_SOURCES
        assert d["symbol"] == symbol, f"symbol should be canonical, got {d['symbol']}"
        assert isinstance(d["price"], (int, float)) and d["price"] > 0
        # spot: funding_rate/oi keys MUST exist for a uniform shape (values may be None)
        assert "funding_rate" in d and "oi" in d
        assert d["ts"]

    def test_orderbook_shape(self, session, symbol):
        r = session.get(f"{BASE_URL}/api/market/orderbook/{symbol}?exchange=binance&depth=15", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BINANCE_SOURCES
        assert d["symbol"] == symbol
        assert isinstance(d["bids"], list) and isinstance(d["asks"], list)
        assert len(d["bids"]) > 0 and len(d["asks"]) > 0
        for lvl in d["bids"][:3] + d["asks"][:3]:
            assert len(lvl) == 2 and isinstance(lvl[0], (int, float)) and isinstance(lvl[1], (int, float))
        # book must be ordered: best bid < best ask
        assert d["bids"][0][0] < d["asks"][0][0]

    def test_trades_side_lowercase(self, session, symbol):
        r = session.get(f"{BASE_URL}/api/market/trades/{symbol}?exchange=binance&limit=20", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BINANCE_SOURCES
        assert d["symbol"] == symbol
        assert isinstance(d["trades"], list) and len(d["trades"]) > 0
        for t in d["trades"]:
            assert t["side"] in ("buy", "sell"), f"expected lowercase side, got {t['side']}"

    def test_candles_ascending_and_count(self, session, symbol):
        r = session.get(
            f"{BASE_URL}/api/market/candles/{symbol}?exchange=binance&resolution=5m&count=50",
            timeout=15,
        )
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BINANCE_SOURCES
        assert d["symbol"] == symbol
        assert d["resolution"] == "5m"
        rows = d["candles"]
        assert len(rows) == 50, f"count mismatch: {len(rows)}"
        times = [c["time"] for c in rows]
        assert times == sorted(times), "candles must be ascending by time"
        for c in rows[:3]:
            assert c["high"] >= c["low"]


class TestBinanceMisc:
    def test_products_majors_first(self, session):
        r = session.get(f"{BASE_URL}/api/market/products?exchange=binance", timeout=20)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BINANCE_SOURCES
        prods = d["products"]
        assert isinstance(prods, list) and len(prods) > 0
        assert prods[0]["symbol"] == "BTCUSD"
        assert all(not p["symbol"].endswith("USDT") for p in prods)

    def test_symbol_mapping_idempotent_btcusdt(self, session):
        r = session.get(f"{BASE_URL}/api/market/ticker/BTCUSDT?exchange=binance", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BINANCE_SOURCES
        assert d["symbol"] == "BTCUSD", f"BTCUSDT should map to canonical BTCUSD, got {d['symbol']}"


class TestDeltaRegression:
    def test_ticker_default_no_exchange(self, session):
        r = session.get(f"{BASE_URL}/api/market/ticker/BTCUSD", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] == "delta"
        assert d["symbol"] == "BTCUSD"
        assert isinstance(d["price"], (int, float)) and d["price"] > 0

    def test_products_delta_still_real(self, session):
        r = session.get(f"{BASE_URL}/api/market/products", timeout=20)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] == "delta"
        assert d["products"][0]["symbol"] == "BTCUSD"


# ---------- WebSocket streaming ----------
async def _ws_collect(cookie_header, exchange, symbol, seconds=6):
    headers = [("Cookie", cookie_header)]
    async with websockets.connect(WS_URL, additional_headers=headers, open_timeout=10) as ws:
        sub = {"action": "subscribe", "symbols": [symbol]}
        if exchange:
            sub["exchange"] = exchange
        await ws.send(json.dumps(sub))
        msgs = []
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=deadline - time.time() + 0.1)
                msgs.append(json.loads(raw))
            except (asyncio.TimeoutError, Exception):
                break
        try:
            unsub = {"action": "unsubscribe", "symbols": [symbol]}
            if exchange:
                unsub["exchange"] = exchange
            await ws.send(json.dumps(unsub))
            await asyncio.sleep(0.2)
        except Exception:
            pass
        return msgs


@pytest.mark.asyncio
class TestWebSocketStreaming:
    async def test_binance_ws_streams(self, cookie_header):
        msgs = await _ws_collect(cookie_header, "binance", "BTCUSD", seconds=6)
        assert msgs, "no WS messages received for binance"
        types = {m.get("type") for m in msgs}
        assert "snapshot" in types, f"expected snapshot in {types}"
        for m in msgs:
            assert m.get("exchange") == "binance", f"msg missing exchange=binance: {m.get('type')} -> {m.get('exchange')}"
        tickers = [m for m in msgs if m.get("type") == "ticker"]
        if tickers:
            assert tickers[0]["data"]["source"] in BINANCE_SOURCES
            assert "cvd" in tickers[0]["data"]
            assert "imbalance" in tickers[0]["data"]
        assert types & {"ticker", "orderbook", "trades"}, f"no periodic frames: {types}"
