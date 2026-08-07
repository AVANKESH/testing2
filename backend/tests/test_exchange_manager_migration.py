"""Regression suite for the Multi-Exchange Manager migration (Step 1).

Goal: absolutely NO behavior change. Verify:
  - /api/market/exchanges (NEW) returns delta with capabilities and default=delta.
  - Market endpoints return the same unified shapes (source/symbol/etc) with and
    without the optional ?exchange=delta query, defaulting to delta.
  - Products returns ~200+ symbols, majors-first (BTCUSD first).
  - A paper market BUY fills + creates a position; flatten closes it.
  - Vault add/list/test/revoke still works (test on fake key => 'invalid api key').
"""
import os
import time
import uuid
import requests
import pytest

def _load_base():
    url = os.environ.get("REACT_APP_BACKEND_URL")
    if not url:
        # fallback: read from /app/frontend/.env
        try:
            with open("/app/frontend/.env") as f:
                for line in f:
                    if line.startswith("REACT_APP_BACKEND_URL="):
                        url = line.split("=", 1)[1].strip()
                        break
        except Exception:
            pass
    assert url, "REACT_APP_BACKEND_URL not set"
    return url.rstrip("/")

BASE = _load_base()

OWNER_EMAIL = "owner@quantdesk.io"
OWNER_PASS = "QuantDesk!2026"


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{BASE}/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASS}, timeout=15)
    assert r.status_code == 200, f"login failed {r.status_code} {r.text}"
    # Disarm kill-switch pre-emptively
    sess.put(f"{BASE}/api/trading/risk", json={"kill_switch": False}, timeout=10)
    yield sess
    # cleanup: kill-switch off + flatten owner
    try:
        sess.put(f"{BASE}/api/trading/risk", json={"kill_switch": False}, timeout=5)
    except Exception:
        pass


# ---- NEW endpoint: /api/market/exchanges ----
class TestExchangesEndpoint:
    def test_lists_delta_with_capabilities(self, s):
        r = s.get(f"{BASE}/api/market/exchanges", timeout=10)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body.get("default") == "delta"
        exs = body.get("exchanges", [])
        codes = [e["code"] for e in exs]
        assert "delta" in codes
        delta_row = next(e for e in exs if e["code"] == "delta")
        assert delta_row["name"]
        caps = delta_row.get("capabilities", {})
        assert caps.get("public_data") is True
        assert caps.get("private_trading") is True

    def test_exchanges_requires_auth(self):
        r = requests.get(f"{BASE}/api/market/exchanges", timeout=10)
        assert r.status_code == 401


# ---- Market data unchanged (unified shapes) ----
class TestMarketDataShapes:
    def test_products_majors_first(self, s):
        r = s.get(f"{BASE}/api/market/products", timeout=20)
        assert r.status_code == 200
        body = r.json()
        assert body.get("source") == "delta"
        prods = body.get("products")
        assert isinstance(prods, list) and len(prods) >= 100, f"only {len(prods) if prods else 0}"
        assert prods[0]["symbol"] == "BTCUSD", f"expected BTCUSD first, got {prods[0]['symbol']}"

    def test_products_with_exchange_query_identical(self, s):
        a = s.get(f"{BASE}/api/market/products", timeout=20).json()["products"]
        b = s.get(f"{BASE}/api/market/products?exchange=delta", timeout=20).json()["products"]
        assert [p["symbol"] for p in a[:20]] == [p["symbol"] for p in b[:20]]

    def test_ticker_shape(self, s):
        r = s.get(f"{BASE}/api/market/ticker/BTCUSD", timeout=15)
        assert r.status_code == 200
        t = r.json()
        for k in ("source", "symbol", "price", "mark_price", "ts"):
            assert k in t, f"missing {k} in ticker: {t}"
        assert t["symbol"] == "BTCUSD"
        assert isinstance(t["price"], (int, float)) and t["price"] > 0

    def test_ticker_exchange_query_same_shape(self, s):
        r = s.get(f"{BASE}/api/market/ticker/BTCUSD?exchange=delta", timeout=15)
        assert r.status_code == 200
        assert r.json()["symbol"] == "BTCUSD"

    def test_orderbook_shape(self, s):
        r = s.get(f"{BASE}/api/market/orderbook/BTCUSD?depth=10", timeout=15)
        assert r.status_code == 200
        ob = r.json()
        assert "bids" in ob and "asks" in ob
        assert isinstance(ob["bids"], list) and isinstance(ob["asks"], list)
        assert ob.get("symbol") == "BTCUSD"

    def test_trades_shape(self, s):
        r = s.get(f"{BASE}/api/market/trades/BTCUSD?limit=10", timeout=15)
        assert r.status_code == 200
        tr = r.json()
        assert "trades" in tr and isinstance(tr["trades"], list)

    def test_candles_shape(self, s):
        r = s.get(f"{BASE}/api/market/candles/BTCUSD?resolution=5m&count=50", timeout=20)
        assert r.status_code == 200
        c = r.json()
        assert "candles" in c and isinstance(c["candles"], list)
        assert len(c["candles"]) > 0


# ---- Paper order engine sanity (unchanged) ----
class TestPaperOrderFlow:
    def test_market_buy_fills_and_flatten(self, s):
        # ensure account exists / kill switch off
        s.put(f"{BASE}/api/trading/risk", json={"kill_switch": False}, timeout=5)
        cid = f"TEST_{uuid.uuid4().hex[:10]}"
        payload = {
            "symbol": "BTCUSD", "side": "BUY", "type": "MARKET",
            "qty": 1, "mode": "paper", "client_order_id": cid,
        }
        r = s.post(f"{BASE}/api/trading/orders", json=payload, timeout=15)
        assert r.status_code in (200, 201), r.text
        body = r.json()
        order = body.get("order") or body
        oid = order.get("id") or order.get("order_id")
        assert oid, body
        # wait briefly
        time.sleep(0.5)
        # position should exist
        p = s.get(f"{BASE}/api/trading/positions", timeout=10).json()
        syms = [x.get("symbol") for x in (p if isinstance(p, list) else p.get("positions", []))]
        assert "BTCUSD" in syms, f"no BTCUSD position after market fill: {p}"
        # flatten
        f = s.post(f"{BASE}/api/trading/positions/BTCUSD/close", json={"mode": "paper"}, timeout=15)
        assert f.status_code in (200, 201), f.text
        time.sleep(0.4)
        p2 = s.get(f"{BASE}/api/trading/positions", timeout=10).json()
        syms2 = [x.get("symbol") for x in (p2 if isinstance(p2, list) else p2.get("positions", []))]
        assert "BTCUSD" not in syms2, f"position not flattened: {p2}"


# ---- Vault connectivity now routed via manager.test_connectivity ----
class TestVaultConnectivity:
    def test_add_test_revoke_fake_key(self, s):
        # add fake key
        r = s.post(f"{BASE}/api/vault/keys",
                   json={"broker": "delta", "label": "TEST_mgr", "api_key": "fake_key_zzz", "api_secret": "fake_secret_zzz"},
                   timeout=15)
        assert r.status_code in (200, 201), r.text
        body = r.json()
        krow = body.get("key") or body
        key_id = krow.get("id") or krow.get("_id")
        assert key_id, body
        # list is masked
        lst = s.get(f"{BASE}/api/vault/keys", timeout=10).json()
        rows = lst.get("keys", lst) if isinstance(lst, dict) else lst
        target = next((k for k in rows if (k.get("id") or k.get("_id")) == key_id), None)
        assert target is not None
        assert "api_secret" not in str(target).lower() or target.get("api_secret") in (None, "", "***")
        # test connectivity -> should fail as "invalid api key"
        t = s.post(f"{BASE}/api/vault/keys/{key_id}/test", timeout=20)
        # endpoint should respond 200 with status field or 400
        assert t.status_code in (200, 400, 401), t.text
        body = t.text.lower()
        assert "invalid" in body or "unauthor" in body or "fail" in body or t.json().get("ok") is False
        # cleanup
        d = s.delete(f"{BASE}/api/vault/keys/{key_id}", timeout=10)
        assert d.status_code in (200, 204)
