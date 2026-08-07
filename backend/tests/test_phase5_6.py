"""Phase 5 (advanced orders) + Phase 6.5 (chart trading backend) tests.

Uses an isolated freshly-registered user per class to avoid disturbing owner
state (kill-switch, positions). All symbols use BTCUSD in paper mode.
"""
import os
import time
import uuid
import pytest
import requests

# Resolve public backend URL from frontend/.env (mirrors backend_test.py pattern)
BASE_URL = None
try:
    with open("/app/frontend/.env") as f:
        for line in f:
            if line.startswith("REACT_APP_BACKEND_URL"):
                BASE_URL = line.split("=", 1)[1].strip().rstrip("/")
except Exception:
    pass
assert BASE_URL, "REACT_APP_BACKEND_URL not set"

API = f"{BASE_URL}/api"


def _reg_user():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    email = f"p5_{uuid.uuid4().hex[:10]}@quantdesk.io"
    pw = "TestPass!2026"
    r = s.post(f"{API}/auth/register",
               json={"email": email, "password": pw, "display_name": "P5 User"})
    assert r.status_code in (200, 201), f"register failed: {r.status_code} {r.text}"
    return s, email


def _mark(s):
    r = s.get(f"{API}/market/ticker/BTCUSD")
    assert r.status_code == 200, r.text
    d = r.json()
    return d.get("mark_price") or d.get("price")


def _relax_risk(s):
    # bump the risk profile so notional/qty don't get in the way of phase-5 tests
    r = s.get(f"{API}/trading/risk")
    assert r.status_code == 200
    cur = (r.json() or {}).get("risk") or {}
    payload = {
        "max_order_notional": 5_000_000,
        "max_position_qty": 100,
        "max_leverage": 50,
        "max_open_orders": 50,
        "daily_loss_cap": 10_000_000,
        "max_consecutive_losses": 100,
        "kill_switch": False,
        "auto_sl": False,
        "auto_sl_pct": 1.0,
        "daily_profit_target": 0,
        "max_drawdown": 0,
    }
    r = s.put(f"{API}/trading/risk", json=payload)
    assert r.status_code == 200, r.text


@pytest.fixture(scope="module")
def user():
    s, email = _reg_user()
    _relax_risk(s)
    return s


# ---------------- Phase 5: TIF + Post-Only ---------------- #
class TestOrderTIFAndPostOnly:
    def test_post_only_crossing_rejected(self, user):
        mark = _mark(user)
        # buy limit ABOVE mark would cross → post-only must reject
        px = round(mark * 1.02, 2)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": px, "post_only": True, "tif": "GTC", "mode": "paper",
        })
        assert r.status_code == 400, r.text
        detail = r.json().get("detail")
        assert isinstance(detail, dict) and detail.get("rule") == "POST_ONLY", detail
        # order must be recorded REJECTED (find in listing)
        lst = user.get(f"{API}/trading/orders").json()["orders"]
        # find any REJECTED post-only order
        rej = [o for o in lst if o["status"] == "REJECTED" and o.get("post_only") and o["type"] == "limit"]
        assert rej, "expected a REJECTED post-only order in list"

    def test_ioc_non_marketable_cancelled(self, user):
        mark = _mark(user)
        # buy limit BELOW mark → not marketable → IOC must cancel
        px = round(mark * 0.9, 2)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": px, "tif": "IOC", "mode": "paper",
        })
        assert r.status_code == 200, r.text
        o = r.json()["order"]
        assert o["status"] == "CANCELLED", o

    def test_fok_non_marketable_cancelled(self, user):
        mark = _mark(user)
        px = round(mark * 0.9, 2)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": px, "tif": "FOK", "mode": "paper",
        })
        assert r.status_code == 200
        assert r.json()["order"]["status"] == "CANCELLED"

    def test_gtc_non_marketable_rests(self, user):
        mark = _mark(user)
        px = round(mark * 0.9, 2)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": px, "tif": "GTC", "mode": "paper",
        })
        assert r.status_code == 200
        o = r.json()["order"]
        assert o["status"] == "WORKING", o
        # cleanup: cancel it
        user.delete(f"{API}/trading/orders/{o['id']}")


# ---------------- Phase 5: Smart validation ---------------- #
class TestSmartValidation:
    def test_sell_stop_above_mark_blocked(self, user):
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "sell", "type": "stop_market", "qty": 0.001,
            "trigger_price": round(mark * 1.05, 2), "mode": "paper",
        })
        assert r.status_code == 400
        assert r.json()["detail"]["rule"] == "SMART_VALIDATION"

    def test_buy_stop_below_mark_blocked(self, user):
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "stop_market", "qty": 0.001,
            "trigger_price": round(mark * 0.95, 2), "mode": "paper",
        })
        assert r.status_code == 400
        assert r.json()["detail"]["rule"] == "SMART_VALIDATION"

    def test_fat_finger_3x_blocked(self, user):
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": round(mark * 4, 2), "mode": "paper",
        })
        assert r.status_code == 400
        assert r.json()["detail"]["rule"] == "FAT_FINGER"

    def test_fat_finger_third_blocked(self, user):
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "sell", "type": "limit", "qty": 0.001,
            "price": round(mark / 4, 2), "mode": "paper",
        })
        assert r.status_code == 400
        assert r.json()["detail"]["rule"] == "FAT_FINGER"

    def test_bracket_long_tp_below_entry_blocked(self, user):
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.001,
            "take_profit": round(mark * 0.9, 2), "mode": "paper",
        })
        assert r.status_code == 400
        assert r.json()["detail"]["rule"] == "SMART_VALIDATION"

    def test_bracket_long_sl_above_entry_blocked(self, user):
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.001,
            "stop_loss": round(mark * 1.1, 2), "mode": "paper",
        })
        assert r.status_code == 400
        assert r.json()["detail"]["rule"] == "SMART_VALIDATION"

    def test_reduce_only_without_position_blocked(self, user):
        # ensure no BTC position exists first (flat)
        pos = user.get(f"{API}/trading/positions").json()["positions"]
        for p in pos:
            if p["symbol"] == "BTCUSD":
                user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")
                break
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "sell", "type": "market", "qty": 0.001,
            "reduce_only": True, "mode": "paper",
        })
        assert r.status_code == 400
        assert r.json()["detail"]["rule"] == "REDUCE_ONLY"

    def test_reduce_only_same_side_blocked(self, user):
        # open a long, then try reduce_only buy (same side)
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.002, "mode": "paper",
        })
        assert r.status_code == 200 and r.json()["order"]["status"] == "FILLED"
        try:
            r = user.post(f"{API}/trading/orders", json={
                "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.001,
                "reduce_only": True, "mode": "paper",
            })
            assert r.status_code == 400
            assert r.json()["detail"]["rule"] == "REDUCE_ONLY"
        finally:
            user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")


# ---------------- Phase 5: Modify order ---------------- #
class TestModifyOrder:
    def test_modify_price_success(self, user):
        mark = _mark(user)
        # rest a GTC buy limit far below mark
        px = round(mark * 0.9, 2)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": px, "tif": "GTC", "mode": "paper",
        })
        assert r.status_code == 200
        o = r.json()["order"]
        assert o["status"] == "WORKING"
        oid = o["id"]
        new_px = round(mark * 0.85, 2)
        r2 = user.patch(f"{API}/trading/orders/{oid}", json={"price": new_px})
        assert r2.status_code == 200, r2.text
        o2 = r2.json()["order"]
        assert abs(o2["price"] - new_px) < 1e-6
        user.delete(f"{API}/trading/orders/{oid}")

    def test_modify_fat_finger_blocked(self, user):
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": round(mark * 0.9, 2), "tif": "GTC", "mode": "paper",
        })
        oid = r.json()["order"]["id"]
        try:
            r2 = user.patch(f"{API}/trading/orders/{oid}", json={"price": round(mark * 5, 2)})
            assert r2.status_code == 400
            assert r2.json()["detail"]["rule"] == "FAT_FINGER"
        finally:
            user.delete(f"{API}/trading/orders/{oid}")

    def test_modify_malformed_id_404(self, user):
        r = user.patch(f"{API}/trading/orders/not-a-real-id", json={"price": 100})
        assert r.status_code == 404, r.text


# ---------------- Phase 5: Cancel-all + Reverse ---------------- #
class TestBulkAndReverse:
    def test_cancel_all_symbol(self, user):
        mark = _mark(user)
        ids = []
        for i in range(3):
            r = user.post(f"{API}/trading/orders", json={
                "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
                "price": round(mark * (0.85 - i * 0.01), 2), "tif": "GTC", "mode": "paper",
            })
            assert r.status_code == 200
            ids.append(r.json()["order"]["id"])
        r = user.post(f"{API}/trading/orders/cancel-all?symbol=BTCUSD")
        assert r.status_code == 200
        assert r.json()["cancelled"] >= 3
        lst = user.get(f"{API}/trading/orders").json()["orders"]
        by_id = {o["id"]: o for o in lst}
        for i in ids:
            assert by_id[i]["status"] == "CANCELLED"

    def test_reverse_position(self, user):
        # ensure flat first
        pos = user.get(f"{API}/trading/positions").json()["positions"]
        for p in pos:
            if p["symbol"] == "BTCUSD":
                user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")
        # open a long
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.003, "mode": "paper",
        })
        assert r.status_code == 200
        # reverse
        r2 = user.post(f"{API}/trading/positions/BTCUSD/reverse")
        assert r2.status_code == 200, r2.text
        d = r2.json()
        assert d["new_side"] == "sell"
        pos = user.get(f"{API}/trading/positions").json()["positions"]
        btc = [p for p in pos if p["symbol"] == "BTCUSD"]
        assert btc and btc[0]["side"] == "short"
        assert abs(btc[0]["qty"] - 0.003) < 1e-6
        # cleanup
        user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")


# ---------------- Phase 5: Market, Limit-marketable, Bracket, OCO, Trailing, Idempotency, Calc ---------------- #
class TestOrderTypesAndLifecycle:
    def test_market_order_fills_and_updates_position(self, user):
        # Ensure flat first
        pos = user.get(f"{API}/trading/positions").json()["positions"]
        for p in pos:
            if p["symbol"] == "BTCUSD":
                user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.001, "mode": "paper",
        })
        assert r.status_code == 200, r.text
        o = r.json()["order"]
        assert o["status"] == "FILLED"
        assert o.get("filled_qty", 0) > 0 and o.get("avg_fill_price", 0) > 0
        pos = user.get(f"{API}/trading/positions").json()["positions"]
        btc = [p for p in pos if p["symbol"] == "BTCUSD"]
        assert btc and btc[0]["side"] == "long" and abs(btc[0]["qty"] - 0.001) < 1e-6
        # cleanup
        user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")

    def test_marketable_limit_fills(self, user):
        mark = _mark(user)
        # buy limit ABOVE mark → marketable → should fill (not post_only)
        px = round(mark * 1.02, 2)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": px, "tif": "GTC", "post_only": False, "mode": "paper",
        })
        assert r.status_code == 200, r.text
        o = r.json()["order"]
        assert o["status"] == "FILLED", o
        # cleanup
        user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")

    def test_stop_market_rests_with_trigger(self, user):
        mark = _mark(user)
        # buy stop above mark (correct direction)
        trig = round(mark * 1.05, 2)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "stop_market", "qty": 0.001,
            "trigger_price": trig, "mode": "paper",
        })
        assert r.status_code == 200, r.text
        o = r.json()["order"]
        assert o["status"] == "WORKING"
        assert abs(o["trigger_price"] - trig) < 1e-6
        user.delete(f"{API}/trading/orders/{o['id']}")

    def test_stop_limit_rests_with_trigger_and_price(self, user):
        mark = _mark(user)
        trig = round(mark * 1.05, 2)
        px = round(mark * 1.06, 2)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "stop_limit", "qty": 0.001,
            "trigger_price": trig, "price": px, "mode": "paper",
        })
        assert r.status_code == 200, r.text
        o = r.json()["order"]
        assert o["status"] == "WORKING"
        assert o["type"] == "stop_limit"
        assert abs(o["trigger_price"] - trig) < 1e-6
        user.delete(f"{API}/trading/orders/{o['id']}")

    def test_bracket_entry_tp_sl(self, user):
        # ensure flat
        user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")
        mark = _mark(user)
        tp = round(mark * 1.05, 2)
        sl = round(mark * 0.95, 2)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.001,
            "take_profit": tp, "stop_loss": sl, "mode": "paper",
        })
        assert r.status_code == 200, r.text
        entry = r.json()["order"]
        assert entry["status"] == "FILLED"
        gid = entry.get("group_id")
        assert gid, "entry must have group_id for bracket"
        # give the engine a moment to activate HELD → WORKING
        time.sleep(1.5)
        lst = user.get(f"{API}/trading/orders").json()["orders"]
        siblings = [o for o in lst if o.get("group_id") == gid and o["id"] != entry["id"]]
        roles = {o.get("role"): o for o in siblings}
        assert "tp" in roles and "sl" in roles, roles
        assert roles["tp"]["type"] == "limit" and roles["tp"]["reduce_only"] is True
        assert roles["sl"]["type"] == "stop_market" and roles["sl"]["reduce_only"] is True
        # children should activate to WORKING after entry fill
        assert roles["tp"]["status"] in ("WORKING", "HELD")
        assert roles["sl"]["status"] in ("WORKING", "HELD")
        # ideally WORKING (activation loop ran)
        if roles["tp"]["status"] == "HELD" and roles["sl"]["status"] == "HELD":
            # give another tick
            time.sleep(2)
            lst = user.get(f"{API}/trading/orders").json()["orders"]
            roles = {o.get("role"): o for o in lst if o.get("group_id") == gid and o["id"] != entry["id"]}
        # cleanup: cancel bracket children + close position
        user.post(f"{API}/trading/orders/cancel-all?symbol=BTCUSD")
        user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")

    def test_oco_creates_pair(self, user):
        mark = _mark(user)
        # OCO: a resting limit + a stop_market sharing group_id
        # limit BELOW mark (non-marketable buy) + stop above mark (buy stop)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "oco", "qty": 0.001,
            "price": round(mark * 0.9, 2),
            "trigger_price": round(mark * 1.1, 2),
            "tif": "GTC", "mode": "paper",
        })
        assert r.status_code == 200, r.text
        d = r.json()
        gid = d.get("group") or d.get("group_id") or (d.get("order") or {}).get("group_id")
        assert gid, d
        # verify both children exist by querying orders list
        lst = user.get(f"{API}/trading/orders").json()["orders"]
        siblings = [o for o in lst if o.get("group_id") == gid]
        assert len(siblings) >= 2, siblings
        types = {o["type"] for o in siblings}
        assert "limit" in types and "stop_market" in types, siblings
        user.post(f"{API}/trading/orders/cancel-all?symbol=BTCUSD")

    def test_trailing_stop_accepted(self, user):
        # trailing stop needs an existing position (reduce_only exit typically),
        # but engine should just accept it and rest.
        # ensure a long position exists
        user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.002, "mode": "paper",
        })
        assert r.status_code == 200
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "sell", "type": "trailing_stop", "qty": 0.002,
            "trail_offset": 100, "reduce_only": True, "mode": "paper",
        })
        assert r.status_code == 200, r.text
        o = r.json()["order"]
        assert o["type"] == "trailing_stop"
        assert o["status"] in ("WORKING", "HELD")
        assert o.get("trail_offset") == 100
        user.post(f"{API}/trading/orders/cancel-all?symbol=BTCUSD")
        user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")

    def test_idempotency_duplicate_client_order_id(self, user):
        mark = _mark(user)
        coid = f"idem-{uuid.uuid4().hex[:12]}"
        payload = {
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": round(mark * 0.9, 2), "tif": "GTC", "mode": "paper",
            "client_order_id": coid,
        }
        r = user.post(f"{API}/trading/orders", json=payload)
        assert r.status_code == 200, r.text
        oid = r.json()["order"]["id"]
        r2 = user.post(f"{API}/trading/orders", json=payload)
        assert r2.status_code == 409, r2.text
        user.delete(f"{API}/trading/orders/{oid}")

    def test_position_size_calc(self, user):
        r = user.post(f"{API}/trading/calc", json={
            "entry": 100.0, "stop": 90.0, "risk_amount": 100.0, "take_profit": 130.0,
        })
        assert r.status_code == 200, r.text
        d = r.json()
        # qty = 100 / (100-90) = 10 ; notional = 10*100 = 1000 ; rr = 30/10 = 3
        assert abs(d["qty"] - 10.0) < 1e-6
        assert abs(d["notional"] - 1000.0) < 1e-3
        assert abs(d["risk_per_unit"] - 10.0) < 1e-6
        assert d["r_multiple_target"] == 3.0

    def test_partial_close_half(self, user):
        user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.004, "mode": "paper",
        })
        assert r.status_code == 200
        r = user.post(f"{API}/trading/positions/BTCUSD/close?fraction=0.5")
        assert r.status_code == 200, r.text
        pos = user.get(f"{API}/trading/positions").json()["positions"]
        btc = [p for p in pos if p["symbol"] == "BTCUSD"]
        assert btc and abs(btc[0]["qty"] - 0.002) < 1e-6, btc
        user.post(f"{API}/trading/positions/BTCUSD/close?fraction=1")


# ---------------- Regression: risk + market order ---------------- #
class TestRegression:
    def test_market_order_and_risk_cap(self, user):
        # tighten notional cap for this specific check then restore
        r = user.get(f"{API}/trading/risk").json()["risk"]
        low = {k: r[k] for k in ["max_order_notional", "max_position_qty", "max_leverage",
                                  "max_open_orders", "daily_loss_cap", "max_consecutive_losses",
                                  "kill_switch", "auto_sl", "auto_sl_pct", "daily_profit_target",
                                  "max_drawdown"]}
        low["max_order_notional"] = 10  # $10 cap
        assert user.put(f"{API}/trading/risk", json=low).status_code == 200
        rr = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.01, "mode": "paper",
        })
        assert rr.status_code == 400
        assert rr.json()["detail"]["rule"] == "MAX_NOTIONAL"
        # restore
        _relax_risk(user)

    def test_kill_switch_403(self, user):
        # engage kill switch
        r = user.post(f"{API}/trading/kill-switch")
        assert r.status_code == 200
        rr = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.001, "mode": "paper",
        })
        assert rr.status_code == 403
        assert rr.json()["detail"]["rule"] == "KILL_SWITCH"
        # disarm
        _relax_risk(user)
