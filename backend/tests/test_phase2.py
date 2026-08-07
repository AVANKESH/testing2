"""Phase 1/2 tests: advanced order types, bracket/OCO, partial close, auto-SL,
calc, broker registry, WebSocket streaming."""
import asyncio
import json
import os
import time
import uuid

import pytest
import requests
import websockets

BASE_URL = "https://quantdesk-trading.preview.emergentagent.com"
try:
    with open("/app/frontend/.env") as f:
        for line in f:
            if line.startswith("REACT_APP_BACKEND_URL"):
                BASE_URL = line.split("=", 1)[1].strip().rstrip("/")
except Exception:
    pass

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 QuantDeskTest/1.0"}


def _new_user():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json", **UA})
    email = f"p2_{uuid.uuid4().hex[:10]}@quantdesk.io"
    pw = "TestPass!2026"
    r = s.post(f"{BASE_URL}/api/auth/register",
               json={"email": email, "password": pw, "name": "P2"})
    assert r.status_code == 200, r.text
    # relax risk limits so tests don't hit MAX_NOTIONAL
    s.put(f"{BASE_URL}/api/trading/risk",
          json={"max_order_notional": 5_000_000, "max_position_qty": 1000,
                "max_leverage": 100, "max_open_orders": 50,
                "daily_loss_cap": 100000, "max_consecutive_losses": 100,
                "kill_switch": False, "auto_sl": False, "auto_sl_pct": 1.0})
    return s, email, pw


def _price(s):
    r = s.get(f"{BASE_URL}/api/market/ticker/BTCUSD")
    return float(r.json()["price"])


def _wait_status(s, order_id, target, timeout=6):
    start = time.time()
    while time.time() - start < timeout:
        r = s.get(f"{BASE_URL}/api/trading/orders").json()["orders"]
        for o in r:
            if o.get("id") == order_id or o.get("_id") == order_id:
                if o["status"] == target:
                    return o
        time.sleep(0.5)
    return None


def _find(orders, **filt):
    for o in orders:
        if all(o.get(k) == v for k, v in filt.items()):
            return o
    return None


# ---------------- Broker registry ----------------
class TestBrokers:
    def test_brokers_list(self):
        s, *_ = _new_user()
        r = s.get(f"{BASE_URL}/api/trading/brokers")
        assert r.status_code == 200
        brs = r.json()["brokers"]
        assert any(b.get("code") == "delta" for b in brs)


# ---------------- Position size calculator ----------------
class TestCalc:
    def test_calc(self):
        s, *_ = _new_user()
        r = s.post(f"{BASE_URL}/api/trading/calc",
                   json={"entry": 100, "stop": 95, "risk_amount": 50, "take_profit": 115})
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["qty"] == 10
        assert j["notional"] == 1000
        assert j["risk_per_unit"] == 5
        assert j["r_multiple_target"] == 3


# ---------------- Advanced order types ----------------
class TestAdvancedOrders:
    def test_market_fills(self):
        s, *_ = _new_user()
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                         "qty": 0.001, "mode": "paper"})
        assert r.status_code == 200, r.text
        assert r.json()["order"]["status"] == "FILLED"

    def test_limit_rests_working(self):
        s, *_ = _new_user()
        price = _price(s)
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "buy", "type": "limit",
                         "price": round(price * 0.5, 2),
                         "qty": 0.001, "mode": "paper"})
        assert r.status_code == 200, r.text
        assert r.json()["order"]["status"] == "WORKING"

    def test_stop_market_triggers(self):
        s, *_ = _new_user()
        price = _price(s)
        # sell-stop with trigger ABOVE current price -> price<=trigger => triggers immediately
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "sell", "type": "stop_market",
                         "trigger_price": round(price * 1.5, 2),
                         "qty": 0.001, "mode": "paper", "reduce_only": True})
        assert r.status_code == 200, r.text
        oid = r.json()["order"]["id"]
        filled = _wait_status(s, oid, "FILLED", timeout=6)
        assert filled is not None, f"stop_market did not fill within timeout; oid={oid}"

    def test_trailing_stop_rests(self):
        s, *_ = _new_user()
        # need an open long first so reduce_only sell is meaningful
        s.post(f"{BASE_URL}/api/trading/orders",
               json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                     "qty": 0.002, "mode": "paper"})
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "sell", "type": "trailing_stop",
                         "trail_offset": 100000,  # huge offset so it doesn't trigger
                         "qty": 0.001, "mode": "paper", "reduce_only": True})
        assert r.status_code == 200, r.text
        o = r.json()["order"]
        assert o["status"] == "WORKING"
        # after ~1s engine should stamp anchor
        time.sleep(1.5)
        orders = s.get(f"{BASE_URL}/api/trading/orders").json()["orders"]
        m = _find(orders, id=o["id"])
        assert m is not None
        assert m.get("trail_anchor") is not None


# ---------------- Bracket ----------------
class TestBracket:
    def test_bracket_children_activate(self):
        s, *_ = _new_user()
        price = _price(s)
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                         "qty": 0.001, "mode": "paper",
                         "take_profit": round(price * 2, 2),
                         "stop_loss": round(price * 0.5, 2)})
        assert r.status_code == 200, r.text
        assert r.json()["order"]["status"] == "FILLED"
        gid = r.json().get("group")
        assert gid
        # poll for tp/sl WORKING
        deadline = time.time() + 6
        tp = sl = None
        while time.time() < deadline:
            orders = s.get(f"{BASE_URL}/api/trading/orders", params={"status": "open"}).json()["orders"]
            tp = _find(orders, group_id=gid, role="tp")
            sl = _find(orders, group_id=gid, role="sl")
            if tp and sl and tp["status"] == "WORKING" and sl["status"] == "WORKING":
                break
            time.sleep(0.5)
        assert tp and tp["status"] == "WORKING", f"tp={tp}"
        assert sl and sl["status"] == "WORKING", f"sl={sl}"

    def test_bracket_oco_cancel_on_fill(self):
        """TP set BELOW current price for a long -> TP limit sell is immediately
        marketable, engine fills TP and cancels SL sibling."""
        s, *_ = _new_user()
        price = _price(s)
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                         "qty": 0.001, "mode": "paper",
                         "take_profit": round(price * 0.5, 2),  # already marketable for sell
                         "stop_loss": round(price * 0.3, 2)})
        assert r.status_code == 200, r.text
        gid = r.json()["group"]
        deadline = time.time() + 8
        while time.time() < deadline:
            orders = s.get(f"{BASE_URL}/api/trading/orders").json()["orders"]
            tp = _find(orders, group_id=gid, role="tp")
            sl = _find(orders, group_id=gid, role="sl")
            if tp and sl and tp["status"] == "FILLED" and sl["status"] == "CANCELLED":
                return
            time.sleep(0.5)
        pytest.fail(f"OCO cancel-on-fill not observed. tp={tp} sl={sl}")


# ---------------- OCO explicit ----------------
class TestOCO:
    def test_oco_two_linked(self):
        s, *_ = _new_user()
        price = _price(s)
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "buy", "type": "oco",
                         "price": round(price * 0.5, 2),          # limit far below
                         "trigger_price": round(price * 1.5, 2),  # stop far above
                         "qty": 0.001, "mode": "paper"})
        assert r.status_code == 200, r.text
        gid = r.json()["group"]
        assert gid
        orders = s.get(f"{BASE_URL}/api/trading/orders").json()["orders"]
        legs = [o for o in orders if o.get("group_id") == gid]
        assert len(legs) == 2
        types = sorted([l["type"] for l in legs])
        assert types == ["limit", "stop_market"]


# ---------------- Partial close ----------------
class TestPartialClose:
    def test_scale_out(self):
        s, *_ = _new_user()
        s.post(f"{BASE_URL}/api/trading/orders",
               json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                     "qty": 0.010, "mode": "paper"})
        pos = s.get(f"{BASE_URL}/api/trading/positions").json()["positions"]
        assert pos and abs(pos[0]["qty"] - 0.01) < 1e-6

        r = s.post(f"{BASE_URL}/api/trading/positions/BTCUSD/close", params={"fraction": 0.5})
        assert r.status_code == 200, r.text
        pos = s.get(f"{BASE_URL}/api/trading/positions").json()["positions"]
        assert pos and abs(pos[0]["qty"] - 0.005) < 1e-5, pos

        r = s.post(f"{BASE_URL}/api/trading/positions/BTCUSD/close", params={"fraction": 1.0})
        assert r.status_code == 200
        pos = s.get(f"{BASE_URL}/api/trading/positions").json()["positions"]
        assert not [p for p in pos if p["symbol"] == "BTCUSD"]


# ---------------- Auto SL ----------------
class TestAutoSL:
    def test_auto_sl_creates_stop(self):
        s, *_ = _new_user()
        r = s.put(f"{BASE_URL}/api/trading/risk",
                  json={"max_order_notional": 5_000_000, "max_position_qty": 1000,
                        "max_leverage": 100, "max_open_orders": 50,
                        "daily_loss_cap": 100000, "max_consecutive_losses": 100,
                        "kill_switch": False, "auto_sl": True, "auto_sl_pct": 1.0})
        assert r.status_code == 200
        price = _price(s)
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                         "qty": 0.001, "mode": "paper"})
        assert r.status_code == 200, r.text
        time.sleep(1)
        orders = s.get(f"{BASE_URL}/api/trading/orders", params={"status": "open"}).json()["orders"]
        auto_sl = [o for o in orders if o.get("role") == "sl" and o.get("auto")]
        assert len(auto_sl) >= 1, f"auto SL not created; orders={orders}"
        sl = auto_sl[0]
        assert sl["type"] == "stop_market"
        assert sl["reduce_only"] is True
        assert sl["side"] == "sell"
        # trigger ~1% below fill
        assert sl["trigger_price"] < price
        # turn it off
        s.put(f"{BASE_URL}/api/trading/risk",
              json={"max_order_notional": 5_000_000, "max_position_qty": 1000,
                    "max_leverage": 100, "max_open_orders": 50,
                    "daily_loss_cap": 100000, "max_consecutive_losses": 100,
                    "kill_switch": False, "auto_sl": False, "auto_sl_pct": 1.0})


# ---------------- WebSocket streaming ----------------
class TestWebSocket:
    def test_ws_snapshot_and_ticker(self):
        s, *_ = _new_user()
        # cookie from login is on session already after register
        token = s.cookies.get("access_token")
        assert token, "no access_token cookie"
        host = BASE_URL.replace("https://", "").replace("http://", "").rstrip("/")
        ws_url = f"wss://{host}/api/ws"

        async def run():
            headers = [("Cookie", f"access_token={token}"),
                       ("User-Agent", UA["User-Agent"])]
            async with websockets.connect(ws_url, additional_headers=headers,
                                          open_timeout=10, close_timeout=5) as w:
                await w.send(json.dumps({"action": "subscribe", "symbols": ["BTCUSD"]}))
                got_snapshot = False
                got_ticker = False
                ticker_fields_ok = False
                deadline = time.time() + 15
                while time.time() < deadline:
                    raw = await asyncio.wait_for(w.recv(), timeout=10)
                    msg = json.loads(raw)
                    typ = msg.get("type")
                    if typ == "snapshot":
                        got_snapshot = True
                    elif typ == "ticker":
                        got_ticker = True
                        d = msg.get("data") or msg
                        ticker_fields_ok = any(
                            k in d for k in ("price", "mark_price")
                        )
                    if got_snapshot and got_ticker and ticker_fields_ok:
                        return
                assert got_snapshot, "no snapshot received"
                assert got_ticker, "no ticker received"
                assert ticker_fields_ok, "ticker missing price/mark_price"

        asyncio.run(run())
