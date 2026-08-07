"""QuantDesk end-to-end backend tests (pytest).

Covers: auth (register/login/me/logout, wrong password), MFA setup/enable/login/disable,
market data (products/ticker/orderbook/candles + source field), paper trading
(order fill, positions, account, close, idempotency), risk engine (MAX_NOTIONAL,
MAX_LEVERAGE, kill-switch), vault CRUD, audit hash chain.
"""
import os
import time
import uuid
import pyotp
import pytest
import requests

BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/") if False else \
    "https://quantdesk-trading.preview.emergentagent.com"

# Read explicitly (fallback needed because backend tests read frontend env)
_env_path = "/app/frontend/.env"
try:
    with open(_env_path) as f:
        for line in f:
            if line.startswith("REACT_APP_BACKEND_URL"):
                BASE_URL = line.split("=", 1)[1].strip().rstrip("/")
except Exception:
    pass

OWNER_EMAIL = "owner@quantdesk.io"
OWNER_PASSWORD = "QuantDesk!2026"


def _new_session():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def owner_session():
    s = _new_session()
    r = s.post(f"{BASE_URL}/api/auth/login",
               json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
    assert r.status_code == 200, f"owner login failed: {r.status_code} {r.text}"
    return s


@pytest.fixture(scope="module")
def fresh_user():
    """Register a brand-new user for isolation-sensitive tests."""
    s = _new_session()
    email = f"test_{uuid.uuid4().hex[:10]}@quantdesk.io"
    pw = "TestPass!2026"
    r = s.post(f"{BASE_URL}/api/auth/register",
               json={"email": email, "password": pw, "name": "TEST User"})
    assert r.status_code == 200, f"register failed: {r.status_code} {r.text}"
    return {"session": s, "email": email, "password": pw}


# -------------------- AUTH --------------------
class TestAuth:
    def test_owner_login_sets_cookies(self):
        s = _new_session()
        r = s.post(f"{BASE_URL}/api/auth/login",
                   json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
        assert r.status_code == 200
        assert "access_token" in s.cookies
        assert "refresh_token" in s.cookies
        assert r.json()["user"]["email"] == OWNER_EMAIL

    def test_register_new_user(self, fresh_user):
        s = fresh_user["session"]
        assert "access_token" in s.cookies
        me = s.get(f"{BASE_URL}/api/auth/me")
        assert me.status_code == 200
        assert me.json()["user"]["email"] == fresh_user["email"]

    def test_wrong_password_401(self):
        s = _new_session()
        r = s.post(f"{BASE_URL}/api/auth/login",
                   json={"email": OWNER_EMAIL, "password": "wrong-pw-xxx"})
        assert r.status_code == 401

    def test_logout_clears(self, owner_session):
        s = _new_session()
        s.post(f"{BASE_URL}/api/auth/login",
               json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
        r = s.post(f"{BASE_URL}/api/auth/logout")
        assert r.status_code == 200
        me = s.get(f"{BASE_URL}/api/auth/me")
        assert me.status_code in (401, 403)


# -------------------- MFA --------------------
class TestMFA:
    def test_mfa_full_flow(self):
        s = _new_session()
        email = f"mfa_{uuid.uuid4().hex[:10]}@quantdesk.io"
        pw = "TestPass!2026"
        r = s.post(f"{BASE_URL}/api/auth/register",
                   json={"email": email, "password": pw, "name": "MFA"})
        assert r.status_code == 200

        setup = s.post(f"{BASE_URL}/api/auth/mfa/setup")
        assert setup.status_code == 200
        data = setup.json()
        assert "secret" in data and "otpauth_uri" in data
        secret = data["secret"]

        totp = pyotp.TOTP(secret)
        enable = s.post(f"{BASE_URL}/api/auth/mfa/enable",
                        json={"code": totp.now()})
        assert enable.status_code == 200, enable.text
        assert enable.json().get("mfa_enabled") is True

        # login without code -> mfa_required
        s2 = _new_session()
        r = s2.post(f"{BASE_URL}/api/auth/login",
                    json={"email": email, "password": pw})
        assert r.status_code == 200
        assert r.json().get("mfa_required") is True

        # login WITH code
        time.sleep(1)
        r = s2.post(f"{BASE_URL}/api/auth/login",
                    json={"email": email, "password": pw, "mfa_code": totp.now()})
        assert r.status_code == 200, r.text
        assert "access_token" in s2.cookies

        # disable
        time.sleep(1)
        r = s2.post(f"{BASE_URL}/api/auth/mfa/disable",
                    json={"code": totp.now()})
        assert r.status_code == 200
        assert r.json().get("mfa_enabled") is False


# -------------------- MARKET --------------------
class TestMarket:
    def test_products(self, owner_session):
        r = owner_session.get(f"{BASE_URL}/api/market/products")
        assert r.status_code == 200, r.text
        j = r.json()
        assert "source" in j
        assert isinstance(j.get("products"), list) and len(j["products"]) > 0

    def test_ticker(self, owner_session):
        r = owner_session.get(f"{BASE_URL}/api/market/ticker/BTCUSD")
        assert r.status_code == 200
        j = r.json()
        assert "source" in j
        assert isinstance(j.get("price"), (int, float))
        assert j["price"] > 0

    def test_orderbook(self, owner_session):
        r = owner_session.get(f"{BASE_URL}/api/market/orderbook/BTCUSD")
        assert r.status_code == 200
        j = r.json()
        assert "source" in j
        assert isinstance(j.get("bids"), list) and isinstance(j.get("asks"), list)
        assert len(j["bids"]) > 0 and len(j["asks"]) > 0

    def test_candles(self, owner_session):
        r = owner_session.get(f"{BASE_URL}/api/market/candles/BTCUSD?resolution=5m")
        assert r.status_code == 200
        j = r.json()
        assert "source" in j
        assert isinstance(j.get("candles"), list) and len(j["candles"]) > 0


# -------------------- TRADING (paper) --------------------
class TestPaperTrading:
    def test_paper_buy_fills_and_positions(self, fresh_user):
        s = fresh_user["session"]
        coid = f"TEST_{uuid.uuid4().hex[:10]}"
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                         "qty": 0.01, "mode": "paper", "client_order_id": coid})
        assert r.status_code == 200, r.text
        o = r.json()["order"]
        assert o["status"] == "FILLED"
        assert isinstance(o["avg_fill_price"], (int, float)) and o["avg_fill_price"] > 0

        # duplicate coid -> 409
        r2 = s.post(f"{BASE_URL}/api/trading/orders",
                    json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                          "qty": 0.01, "mode": "paper", "client_order_id": coid})
        assert r2.status_code == 409

        positions = s.get(f"{BASE_URL}/api/trading/positions").json()["positions"]
        btc = [p for p in positions if p["symbol"] == "BTCUSD"]
        assert len(btc) == 1
        assert btc[0]["side"] == "long"
        assert "mark_price" in btc[0] and "unrealized_pnl" in btc[0]

        acct = s.get(f"{BASE_URL}/api/trading/account").json()
        assert acct["open_positions"] >= 1
        assert "balance" in acct and acct["balance"]["available"] > 0

    def test_close_position(self, fresh_user):
        s = fresh_user["session"]
        # sell same qty w/ reduce_only to flatten
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "sell", "type": "market",
                         "qty": 0.01, "mode": "paper", "reduce_only": True})
        assert r.status_code == 200, r.text
        positions = s.get(f"{BASE_URL}/api/trading/positions").json()["positions"]
        btc = [p for p in positions if p["symbol"] == "BTCUSD"]
        assert len(btc) == 0, f"expected flattened, got {btc}"


# -------------------- RISK ENGINE --------------------
class TestRisk:
    def test_max_notional_blocks(self):
        s = _new_session()
        email = f"risk_{uuid.uuid4().hex[:10]}@quantdesk.io"
        s.post(f"{BASE_URL}/api/auth/register",
               json={"email": email, "password": "TestPass!2026", "name": "R"})
        # set very low notional cap
        r = s.put(f"{BASE_URL}/api/trading/risk",
                  json={"max_order_notional": 10, "max_position_qty": 100,
                        "max_leverage": 20, "max_open_orders": 20,
                        "daily_loss_cap": 2000, "max_consecutive_losses": 5,
                        "kill_switch": False})
        assert r.status_code == 200
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                         "qty": 0.5, "mode": "paper"})
        assert r.status_code == 400
        detail = r.json()["detail"]
        assert detail["rule"] == "MAX_NOTIONAL"

    def test_max_leverage_blocks(self):
        s = _new_session()
        email = f"risk2_{uuid.uuid4().hex[:10]}@quantdesk.io"
        s.post(f"{BASE_URL}/api/auth/register",
               json={"email": email, "password": "TestPass!2026", "name": "R2"})
        s.put(f"{BASE_URL}/api/trading/risk",
              json={"max_order_notional": 5_000_000, "max_position_qty": 100,
                    "max_leverage": 5, "max_open_orders": 20,
                    "daily_loss_cap": 2000, "max_consecutive_losses": 5,
                    "kill_switch": False})
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                         "qty": 0.01, "leverage": 50, "mode": "paper"})
        assert r.status_code == 400
        assert r.json()["detail"]["rule"] == "MAX_LEVERAGE"

    def test_kill_switch_blocks(self):
        s = _new_session()
        email = f"kill_{uuid.uuid4().hex[:10]}@quantdesk.io"
        s.post(f"{BASE_URL}/api/auth/register",
               json={"email": email, "password": "TestPass!2026", "name": "K"})
        r = s.post(f"{BASE_URL}/api/trading/kill-switch")
        assert r.status_code == 200
        assert r.json().get("kill_switch") is True
        r = s.post(f"{BASE_URL}/api/trading/orders",
                   json={"symbol": "BTCUSD", "side": "buy", "type": "market",
                         "qty": 0.01, "mode": "paper"})
        assert r.status_code == 403
        assert r.json()["detail"]["rule"] == "KILL_SWITCH"


# -------------------- VAULT --------------------
class TestVault:
    def test_vault_flow(self, owner_session):
        s = owner_session
        payload = {"label": "TEST_key", "broker_code": "delta", "env": "testnet",
                   "api_key": "TESTKEY1234", "api_secret": "TESTSECRETABCDEF12345"}
        r = s.post(f"{BASE_URL}/api/vault/keys", json=payload)
        assert r.status_code == 200, r.text
        key = r.json()["key"]
        assert "TESTSECRETABCDEF12345" not in r.text  # secret never returned
        assert "secret_enc" not in key
        kid = key["id"] if "id" in key else key.get("_id")
        assert kid

        # list
        lst = s.get(f"{BASE_URL}/api/vault/keys").json()["keys"]
        assert any(k.get("label") == "TEST_key" for k in lst)
        assert all("secret_enc" not in k for k in lst)

        # test connectivity (dummy creds -> ok:false, no 500)
        r = s.post(f"{BASE_URL}/api/vault/keys/{kid}/test")
        assert r.status_code == 200, r.text
        j = r.json()
        assert j.get("ok") is False
        assert isinstance(j.get("message"), str)

        # delete
        r = s.delete(f"{BASE_URL}/api/vault/keys/{kid}")
        assert r.status_code == 200

    def test_audit_hash_chain(self, owner_session):
        s = owner_session
        r = s.get(f"{BASE_URL}/api/vault/audit")
        assert r.status_code == 200
        entries = r.json()["entries"]
        assert len(entries) > 0
        for e in entries:
            assert "entry_hash" in e
            assert "prev_hash" in e
