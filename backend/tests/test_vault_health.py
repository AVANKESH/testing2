"""Vault health-check endpoint & background loop verification."""
import os
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://quantdesk-trading.preview.emergentagent.com").rstrip("/")
EMAIL = "owner@quantdesk.io"
PASS = "QuantDesk!2026"


def _login():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": EMAIL, "password": PASS})
    assert r.status_code == 200, r.text
    return s


def test_health_check_no_keys_or_with_fake():
    s = _login()
    # Ensure baseline: list keys
    r = s.get(f"{BASE_URL}/api/vault/keys")
    assert r.status_code == 200
    pre_keys = r.json()["keys"]
    # Cleanup any leftover TEST_ keys
    for k in pre_keys:
        if str(k.get("label", "")).startswith("TEST_") or k.get("label") == "MonTest":
            s.delete(f"{BASE_URL}/api/vault/keys/{k['id']}")

    # Add fake key
    r = s.post(f"{BASE_URL}/api/vault/keys", json={
        "label": "TEST_hc", "broker_code": "delta", "env": "live",
        "api_key": "fakeABCD1234", "api_secret": "fakeSEC",
        "permissions": ["read", "trade"],
    })
    assert r.status_code == 200, r.text
    kid = r.json()["key"]["id"]

    # Health check
    r = s.post(f"{BASE_URL}/api/vault/keys/health-check")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "checked" in body and "results" in body
    assert body["checked"] >= 1
    ours = [x for x in body["results"] if x["id"] == kid]
    assert ours, "our fake key not in results"
    assert ours[0]["ok"] is False
    assert "invalid" in (ours[0]["message"] or "").lower()

    # Verify persistence
    r = s.get(f"{BASE_URL}/api/vault/keys")
    ks = [k for k in r.json()["keys"] if k["id"] == kid]
    assert ks and ks[0]["last_test_ok"] is False
    assert ks[0].get("last_tested_at")

    # Cleanup
    s.delete(f"{BASE_URL}/api/vault/keys/{kid}")


def test_health_check_requires_auth():
    r = requests.post(f"{BASE_URL}/api/vault/keys/health-check")
    assert r.status_code in (401, 403)
