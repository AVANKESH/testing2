"""Step 2 — Bybit public market-data plugin regression tests.

Covers:
- /api/market/exchanges lists [bybit, delta] with correct caps and default=delta
- Bybit REST unified shapes (ticker/orderbook/trades/candles/products) for multiple
  symbols with source in {"bybit","bybit-sim"} and canonical BTCUSD symbol echo
- Symbol mapping: BTCUSD and BTCUSDT both work idempotently on bybit
- Unknown exchange -> 400
- Delta regression: default (no exchange) and ?exchange=delta return source=delta
- WebSocket streaming for both bybit and delta (snapshot + periodic messages)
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
BYBIT_SOURCES = {"bybit", "bybit-sim"}


# ---------- fixtures ----------
@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json=CREDS, timeout=15)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    body = r.json()
    if body.get("mfa_required"):
        pytest.skip("Owner MFA is enabled — disable it before running these tests")
    assert "access_token" in s.cookies, "no access_token cookie"
    return s


@pytest.fixture(scope="module")
def cookie_header(session):
    return "; ".join(f"{k}={v}" for k, v in session.cookies.items())


# ---------- registry ----------
class TestExchangesRegistry:
    def test_exchanges_lists_bybit_and_delta(self, session):
        r = session.get(f"{BASE_URL}/api/market/exchanges", timeout=10)
        assert r.status_code == 200
        body = r.json()
        assert body["default"] == "delta"
        codes = {x["code"] for x in body["exchanges"]}
        assert {"bybit", "delta"} <= codes, f"expected bybit+delta present, got {codes}"
        by = next(x for x in body["exchanges"] if x["code"] == "bybit")
        caps = by["capabilities"]
        assert caps["public_data"] is True
        assert caps["private_trading"] is False
        assert caps["websocket"] is True

    def test_unknown_exchange_returns_400(self, session):
        r = session.get(f"{BASE_URL}/api/market/ticker/BTCUSD?exchange=kraken", timeout=10)
        assert r.status_code == 400


# ---------- Bybit REST ----------
@pytest.mark.parametrize("symbol", ["BTCUSD", "ETHUSD", "SOLUSD"])
class TestBybitRest:
    def test_ticker_shape(self, session, symbol):
        r = session.get(f"{BASE_URL}/api/market/ticker/{symbol}?exchange=bybit", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BYBIT_SOURCES
        assert d["symbol"] == symbol, f"symbol should be canonical, got {d['symbol']}"
        assert isinstance(d["price"], (int, float)) and d["price"] > 0
        # funding_rate + oi keys must be present (may be None in real data path but sim always fills)
        assert "funding_rate" in d and "oi" in d
        assert d["ts"]

    def test_orderbook_shape(self, session, symbol):
        r = session.get(f"{BASE_URL}/api/market/orderbook/{symbol}?exchange=bybit&depth=15", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BYBIT_SOURCES
        assert d["symbol"] == symbol
        assert isinstance(d["bids"], list) and isinstance(d["asks"], list)
        assert len(d["bids"]) > 0 and len(d["asks"]) > 0
        for lvl in d["bids"][:3] + d["asks"][:3]:
            assert len(lvl) == 2 and isinstance(lvl[0], (int, float)) and isinstance(lvl[1], (int, float))

    def test_trades_side_lowercase(self, session, symbol):
        r = session.get(f"{BASE_URL}/api/market/trades/{symbol}?exchange=bybit&limit=20", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BYBIT_SOURCES
        assert d["symbol"] == symbol
        assert isinstance(d["trades"], list) and len(d["trades"]) > 0
        for t in d["trades"]:
            assert t["side"] in ("buy", "sell"), f"expected lowercase side, got {t['side']}"

    def test_candles_ascending_and_count(self, session, symbol):
        r = session.get(
            f"{BASE_URL}/api/market/candles/{symbol}?exchange=bybit&resolution=5m&count=50",
            timeout=15,
        )
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BYBIT_SOURCES
        assert d["symbol"] == symbol
        assert d["resolution"] == "5m"
        rows = d["candles"]
        assert len(rows) == 50, f"count mismatch: {len(rows)}"
        times = [c["time"] for c in rows]
        assert times == sorted(times), "candles must be ascending by time"


class TestBybitMisc:
    def test_products_majors_first(self, session):
        r = session.get(f"{BASE_URL}/api/market/products?exchange=bybit", timeout=20)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BYBIT_SOURCES
        prods = d["products"]
        assert isinstance(prods, list) and len(prods) > 0
        # canonical symbols (no USDT suffix) and BTCUSD is first
        assert prods[0]["symbol"] == "BTCUSD"
        assert all(not p["symbol"].endswith("USDT") for p in prods)

    def test_symbol_mapping_idempotent_btcusdt(self, session):
        # BTCUSDT should also work on bybit and echo canonical BTCUSD
        r = session.get(f"{BASE_URL}/api/market/ticker/BTCUSDT?exchange=bybit", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] in BYBIT_SOURCES
        assert d["symbol"] == "BTCUSD", f"BTCUSDT should map to canonical BTCUSD, got {d['symbol']}"


# ---------- Delta regression ----------
class TestDeltaRegression:
    def test_ticker_default_no_exchange(self, session):
        r = session.get(f"{BASE_URL}/api/market/ticker/BTCUSD", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] == "delta"
        assert d["symbol"] == "BTCUSD"
        assert isinstance(d["price"], (int, float)) and d["price"] > 0

    def test_ticker_explicit_delta(self, session):
        r = session.get(f"{BASE_URL}/api/market/ticker/BTCUSD?exchange=delta", timeout=15)
        assert r.status_code == 200
        assert r.json()["source"] == "delta"

    def test_orderbook_delta(self, session):
        r = session.get(f"{BASE_URL}/api/market/orderbook/BTCUSD", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] == "delta"
        assert d["bids"] and d["asks"]

    def test_trades_delta(self, session):
        r = session.get(f"{BASE_URL}/api/market/trades/BTCUSD", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] == "delta"
        for t in d["trades"]:
            assert t["side"] in ("buy", "sell")

    def test_candles_delta(self, session):
        r = session.get(f"{BASE_URL}/api/market/candles/BTCUSD?resolution=5m&count=100", timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] == "delta"
        assert len(d["candles"]) == 100

    def test_products_delta(self, session):
        r = session.get(f"{BASE_URL}/api/market/products", timeout=20)
        assert r.status_code == 200
        d = r.json()
        assert d["source"] == "delta"
        assert d["products"][0]["symbol"] == "BTCUSD"


# ---------- Delta paper trading regression ----------
class TestDeltaTradingRegression:
    def test_disarm_kill_switch(self, session):
        r = session.put(f"{BASE_URL}/api/trading/risk", json={"kill_switch": False}, timeout=10)
        assert r.status_code == 200

    def test_paper_market_buy_and_flatten(self, session):
        # market BUY
        r = session.post(
            f"{BASE_URL}/api/trading/orders",
            json={"symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.01},
            timeout=15,
        )
        assert r.status_code in (200, 201), r.text
        # position exists
        time.sleep(0.5)
        rp = session.get(f"{BASE_URL}/api/trading/positions", timeout=10)
        assert rp.status_code == 200
        positions = rp.json()
        pos_list = positions if isinstance(positions, list) else positions.get("positions", [])
        btc = [p for p in pos_list if p.get("symbol") == "BTCUSD" and abs(float(p.get("qty", p.get("quantity", 0)) or 0)) > 1e-9]
        assert btc, f"expected BTCUSD position, got {pos_list}"
        # flatten
        rc = session.post(f"{BASE_URL}/api/trading/positions/BTCUSD/close", timeout=15)
        assert rc.status_code in (200, 201, 204), rc.text


# ---------- WebSocket streaming ----------
@pytest.mark.asyncio
async def _ws_collect(cookie_header, exchange, symbol, seconds=6):
    """Connect, subscribe, collect messages for a few seconds, unsubscribe."""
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
        # unsubscribe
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
    async def test_bybit_ws_streams(self, cookie_header):
        msgs = await _ws_collect(cookie_header, "bybit", "BTCUSD", seconds=6)
        assert msgs, "no WS messages received for bybit"
        types = {m.get("type") for m in msgs}
        assert "snapshot" in types, f"expected snapshot in {types}"
        # every message must carry exchange=bybit
        for m in msgs:
            assert m.get("exchange") == "bybit", f"msg missing exchange=bybit: {m.get('type')} -> {m.get('exchange')}"
        # ticker should carry bybit-sim source
        tickers = [m for m in msgs if m.get("type") == "ticker"]
        if tickers:
            assert tickers[0]["data"]["source"] in BYBIT_SOURCES
            # cvd / imbalance computed
            assert "cvd" in tickers[0]["data"]
            assert "imbalance" in tickers[0]["data"]
        # cover ticker+orderbook+trades within window
        assert types & {"ticker", "orderbook", "trades"}, f"no periodic frames: {types}"

    async def test_delta_ws_default_no_exchange(self, cookie_header):
        msgs = await _ws_collect(cookie_header, None, "BTCUSD", seconds=6)
        assert msgs
        types = {m.get("type") for m in msgs}
        assert "snapshot" in types
        for m in msgs:
            # default exchange should be delta
            assert m.get("exchange") in ("delta", None), f"unexpected exchange: {m.get('exchange')}"
        tickers = [m for m in msgs if m.get("type") == "ticker"]
        if tickers:
            assert tickers[0]["data"]["source"] == "delta"
