"""Tests for the partial-risk-update bug fix (PUT /api/trading/risk)."""
import os
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/frontend/.env")
BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
EMAIL = "owner@quantdesk.io"
PASSWORD = "QuantDesk!2026"

RISK_FIELDS = [
    "max_order_notional", "max_position_qty", "max_leverage", "max_open_orders",
    "daily_loss_cap", "max_consecutive_losses", "kill_switch", "auto_sl",
    "auto_sl_pct", "daily_profit_target", "max_drawdown",
]


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login",
               json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    assert r.status_code == 200, f"Login failed: {r.status_code} {r.text}"
    return s


def _get_risk(client):
    r = client.get(f"{BASE_URL}/api/trading/risk", timeout=30)
    assert r.status_code == 200, r.text
    return r.json()["risk"]


def test_full_update_then_partial_kill_switch_false(client):
    """FULL update works and PUT {kill_switch:false} returns 200 with all fields merged."""
    full = {
        "max_order_notional": 60000, "max_position_qty": 120, "max_leverage": 25,
        "max_open_orders": 25, "daily_loss_cap": 3000, "max_consecutive_losses": 6,
        "kill_switch": True, "auto_sl": True, "auto_sl_pct": 1.5,
        "daily_profit_target": 5000, "max_drawdown": 10000,
    }
    r = client.put(f"{BASE_URL}/api/trading/risk", json=full, timeout=30)
    assert r.status_code == 200, f"Full PUT failed: {r.status_code} {r.text}"
    risk = r.json()["risk"]
    for k, v in full.items():
        assert risk[k] == v, f"Full update field {k} mismatch: {risk[k]} vs {v}"

    # Partial disarm
    r = client.put(f"{BASE_URL}/api/trading/risk", json={"kill_switch": False}, timeout=30)
    assert r.status_code == 200, f"Partial PUT should be 200 (was 422 pre-fix): {r.status_code} {r.text}"
    risk = r.json()["risk"]
    for k in RISK_FIELDS:
        assert k in risk and risk[k] is not None, f"Field {k} missing/null after partial update: {risk}"
    assert risk["kill_switch"] is False
    # Other fields preserved
    assert risk["daily_loss_cap"] == 3000
    assert risk["max_order_notional"] == 60000
    assert risk["auto_sl_pct"] == 1.5


def test_partial_merge_preserves_other_fields(client):
    """PUT full profile, then PUT only kill_switch:true; GET must show both preserved."""
    full = {
        "max_order_notional": 55000, "max_position_qty": 110, "max_leverage": 22,
        "max_open_orders": 22, "daily_loss_cap": 3000, "max_consecutive_losses": 5,
        "kill_switch": False, "auto_sl": False, "auto_sl_pct": 1.2,
        "daily_profit_target": 4000, "max_drawdown": 8000,
    }
    r = client.put(f"{BASE_URL}/api/trading/risk", json=full, timeout=30)
    assert r.status_code == 200, r.text

    r = client.put(f"{BASE_URL}/api/trading/risk", json={"kill_switch": True}, timeout=30)
    assert r.status_code == 200, r.text

    risk = _get_risk(client)
    assert risk["kill_switch"] is True
    assert risk["daily_loss_cap"] == 3000
    assert risk["max_order_notional"] == 55000
    assert risk["auto_sl_pct"] == 1.2


def test_kill_switch_endpoint_then_disarm(client):
    """POST /kill-switch engages; PUT {kill_switch:false} disarms."""
    # ensure baseline
    client.put(f"{BASE_URL}/api/trading/risk", json={"kill_switch": False}, timeout=30)

    r = client.post(f"{BASE_URL}/api/trading/kill-switch", timeout=30)
    assert r.status_code == 200, r.text
    assert r.json().get("kill_switch") is True

    assert _get_risk(client)["kill_switch"] is True

    r = client.put(f"{BASE_URL}/api/trading/risk", json={"kill_switch": False}, timeout=30)
    assert r.status_code == 200, r.text
    assert _get_risk(client)["kill_switch"] is False


def test_regression_risk_checks_after_partial_update(client):
    """After partial update, /orders enforces merged max_order_notional."""
    # set a low notional cap via full update
    full = {
        "max_order_notional": 100, "max_position_qty": 100, "max_leverage": 20,
        "max_open_orders": 20, "daily_loss_cap": 2000, "max_consecutive_losses": 5,
        "kill_switch": True, "auto_sl": False, "auto_sl_pct": 1.0,
        "daily_profit_target": 0, "max_drawdown": 0,
    }
    r = client.put(f"{BASE_URL}/api/trading/risk", json=full, timeout=30)
    assert r.status_code == 200, r.text

    # partial disarm (kill_switch off), but keep max_order_notional=100
    r = client.put(f"{BASE_URL}/api/trading/risk", json={"kill_switch": False}, timeout=30)
    assert r.status_code == 200, r.text
    risk = _get_risk(client)
    assert risk["max_order_notional"] == 100
    assert risk["kill_switch"] is False

    # a large notional order should be rejected by MAX_NOTIONAL rule
    payload = {"symbol": "BTCUSD", "side": "buy", "type": "market",
               "qty": 1.0, "leverage": 1, "mode": "paper"}
    r = client.post(f"{BASE_URL}/api/trading/orders", json=payload, timeout=30)
    # Either 400 MAX_NOTIONAL or another risk rule; must NOT be 200.
    assert r.status_code != 200, f"Order should be blocked by risk, got {r.status_code}: {r.text}"
    body_txt = r.text
    assert "MAX_NOTIONAL" in body_txt or "notional" in body_txt.lower() or r.status_code in (400, 403), body_txt

    # Now raise cap via partial update and place a tiny order to confirm accept path.
    r = client.put(f"{BASE_URL}/api/trading/risk", json={"max_order_notional": 500000}, timeout=30)
    assert r.status_code == 200, r.text
    risk = _get_risk(client)
    assert risk["max_order_notional"] == 500000
    assert risk["kill_switch"] is False  # preserved

    tiny = {"symbol": "BTCUSD", "side": "buy", "type": "market",
            "qty": 0.0001, "leverage": 1, "mode": "paper"}
    r = client.post(f"{BASE_URL}/api/trading/orders", json=tiny, timeout=30)
    assert r.status_code == 200, f"Tiny order should be accepted: {r.status_code} {r.text}"
