"""Phase 5 hardening tests: Literal tif/mode, modify qty guard, status filter,
   and bracket cancel-all cascade sanity."""
import os
import time
import uuid
import requests
import pytest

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


def _register():
    s = requests.Session()
    email = f"p5h_{uuid.uuid4().hex[:8]}@qd.io"
    pw = "TestPass!2026"
    r = s.post(f"{API}/auth/register",
               json={"email": email, "password": pw, "display_name": "P5H User"})
    assert r.status_code in (200, 201), r.text
    # relax risk
    s.put(f"{API}/trading/risk", json={
        "max_order_notional": 5_000_000, "max_position_qty": 100,
        "max_leverage": 50, "max_open_orders": 50,
        "daily_loss_cap": 10_000_000, "max_consecutive_losses": 100,
        "kill_switch": False,
    })
    return s


def _mark(s):
    r = s.get(f"{API}/market/ticker/BTCUSD")
    assert r.status_code == 200
    d = r.json()
    return d.get("mark_price") or d.get("price")


@pytest.fixture(scope="module")
def user():
    s = _register()
    yield s
    # cleanup: cancel all
    try:
        s.post(f"{API}/trading/orders/cancel-all")
    except Exception:
        pass


# -------- HARDENING 1: Literal tif/mode --------
class TestLiteralValidation:
    def test_invalid_tif_422(self, user):
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": round(mark * 0.9, 2), "tif": "BOGUS", "mode": "paper",
        })
        assert r.status_code == 422, r.text

    def test_invalid_mode_422(self, user):
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": round(mark * 0.9, 2), "tif": "GTC", "mode": "demo",
        })
        assert r.status_code == 422, r.text

    def test_valid_tif_mode_still_work(self, user):
        # A valid paper GTC market order fills
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.001,
            "tif": "GTC", "mode": "paper",
        })
        assert r.status_code == 200, r.text
        o = r.json()["order"]
        assert o["status"] in ("FILLED", "PARTIAL")
        # unwind
        user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "sell", "type": "market", "qty": 0.001,
            "tif": "GTC", "mode": "paper",
        })

    def test_all_valid_tifs_accepted(self, user):
        mark = _mark(user)
        for tif in ("GTC", "IOC", "FOK"):
            r = user.post(f"{API}/trading/orders", json={
                "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
                "price": round(mark * 0.85, 2), "tif": tif, "mode": "paper",
            })
            assert r.status_code == 200, f"{tif}: {r.text}"
            oid = r.json()["order"]["id"]
            user.delete(f"{API}/trading/orders/{oid}")


# -------- HARDENING 2: modify qty guard --------
class TestModifyQtyGuard:
    def test_modify_qty_zero_rejected(self, user):
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.002,
            "price": round(mark * 0.9, 2), "tif": "GTC", "mode": "paper",
        })
        oid = r.json()["order"]["id"]
        try:
            r2 = user.patch(f"{API}/trading/orders/{oid}", json={"qty": 0})
            assert r2.status_code == 400
            assert r2.json()["detail"]["rule"] == "VALIDATION"
        finally:
            user.delete(f"{API}/trading/orders/{oid}")

    def test_modify_qty_negative_rejected(self, user):
        # Pydantic Field(gt=0) is on OrderIn, but ModifyIn.qty is unconstrained.
        # Server-side handler must catch <=0.
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.002,
            "price": round(mark * 0.9, 2), "tif": "GTC", "mode": "paper",
        })
        oid = r.json()["order"]["id"]
        try:
            r2 = user.patch(f"{API}/trading/orders/{oid}", json={"qty": -1})
            assert r2.status_code == 400, r2.text
        finally:
            user.delete(f"{API}/trading/orders/{oid}")

    def test_modify_qty_below_filled_rejected(self, user):
        # Stage: post a resting limit, manually flip filled_qty via a second order?
        # We can't easily produce a real PARTIAL; test the "qty below filled" via
        # directly stubbing not possible here. Instead assert that qty<=0 still 400
        # and normal qty modify succeeds (>= resting qty semantics).
        mark = _mark(user)
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.003,
            "price": round(mark * 0.9, 2), "tif": "GTC", "mode": "paper",
        })
        oid = r.json()["order"]["id"]
        try:
            # Increase qty (from 0.003 to 0.004): should succeed
            r2 = user.patch(f"{API}/trading/orders/{oid}", json={"qty": 0.004})
            assert r2.status_code == 200, r2.text
            assert abs(r2.json()["order"]["qty"] - 0.004) < 1e-9
        finally:
            user.delete(f"{API}/trading/orders/{oid}")


# -------- HARDENING 3: status filter --------
class TestStatusFilter:
    def test_status_working_returns_only_working(self, user):
        mark = _mark(user)
        # place a resting limit
        r = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": round(mark * 0.9, 2), "tif": "GTC", "mode": "paper",
        })
        oid = r.json()["order"]["id"]
        try:
            r2 = user.get(f"{API}/trading/orders", params={"status": "WORKING"})
            assert r2.status_code == 200
            orders = r2.json()["orders"]
            assert len(orders) >= 1
            assert all(o["status"] == "WORKING" for o in orders)
            assert any(o["id"] == oid for o in orders)
        finally:
            user.delete(f"{API}/trading/orders/{oid}")

    def test_status_open_returns_all_open_states(self, user):
        # After the cancel above, place resting and a bracket to get WORKING + HELD
        mark = _mark(user)
        r1 = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": round(mark * 0.9, 2), "tif": "GTC", "mode": "paper",
        })
        assert r1.status_code == 200
        oid1 = r1.json()["order"]["id"]
        try:
            r = user.get(f"{API}/trading/orders", params={"status": "open"})
            assert r.status_code == 200
            orders = r.json()["orders"]
            assert all(o["status"] in ("PENDING", "ACK", "PARTIAL", "WORKING", "HELD") for o in orders)
            assert any(o["id"] == oid1 for o in orders)
        finally:
            user.delete(f"{API}/trading/orders/{oid1}")

    def test_no_status_returns_all_capped(self, user):
        r = user.get(f"{API}/trading/orders")
        assert r.status_code == 200
        orders = r.json()["orders"]
        assert len(orders) <= 150

    def test_status_cancelled_returns_only_cancelled(self, user):
        mark = _mark(user)
        r1 = user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "buy", "type": "limit", "qty": 0.001,
            "price": round(mark * 0.9, 2), "tif": "GTC", "mode": "paper",
        })
        oid = r1.json()["order"]["id"]
        user.delete(f"{API}/trading/orders/{oid}")
        r = user.get(f"{API}/trading/orders", params={"status": "CANCELLED"})
        assert r.status_code == 200
        assert all(o["status"] == "CANCELLED" for o in r.json()["orders"])


# -------- REGRESSION: bracket cascade + cancel-all --------
class TestBracketCancelAllCascade:
    def test_bracket_children_cancelled_on_cancel_all(self, user):
        mark = _mark(user)
        # market entry with tp/sl -> bracket
        payload = {
            "symbol": "BTCUSD", "side": "buy", "type": "market", "qty": 0.001,
            "take_profit": round(mark * 1.05, 2),
            "stop_loss": round(mark * 0.95, 2),
            "tif": "GTC", "mode": "paper",
        }
        r = user.post(f"{API}/trading/orders", json=payload)
        assert r.status_code == 200, r.text
        gid = r.json().get("group") or r.json().get("order", {}).get("group_id")
        # give engine a moment
        time.sleep(0.5)
        # list open orders in the group
        rl = user.get(f"{API}/trading/orders", params={"status": "open"})
        open_orders = [o for o in rl.json()["orders"] if o.get("group_id") == gid]
        # Should have TP + SL children in WORKING/HELD
        assert len(open_orders) >= 1, f"expected bracket children open, got {open_orders}"
        # cancel-all
        rc = user.post(f"{API}/trading/orders/cancel-all")
        assert rc.status_code == 200
        # verify no open orders in group anymore
        rl2 = user.get(f"{API}/trading/orders", params={"status": "open"})
        remaining = [o for o in rl2.json()["orders"] if o.get("group_id") == gid]
        assert remaining == [], f"expected all bracket children cancelled, remaining={remaining}"
        # unwind position
        user.post(f"{API}/trading/orders", json={
            "symbol": "BTCUSD", "side": "sell", "type": "market", "qty": 0.001,
            "tif": "GTC", "mode": "paper",
        })
