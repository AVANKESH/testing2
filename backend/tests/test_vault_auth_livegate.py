"""Auth (register/login/MFA/lockout) + Vault (AES-256-GCM key storage) +
Paper→Live fail-safe gate tests for QuantDesk. Cookies via requests.Session.
"""
import os
import time
import uuid
import pytest
import pyotp
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://quantdesk-trading.preview.emergentagent.com").rstrip("/")
API = BASE_URL + "/api"

OWNER_EMAIL = "owner@quantdesk.io"
OWNER_PASS = "QuantDesk!2026"


def _rand_email(prefix="vaulttest"):
    return f"{prefix}+{uuid.uuid4().hex[:10]}@quantdesk.io"


def _session():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


# =========== AUTH ===========

class TestAuth:
    def setup_method(self):
        self.s = _session()
        self.email = _rand_email("regtest")
        self.pw = "Passw0rd!23"

    def test_register_creates_user_with_paper_balance(self):
        r = self.s.post(f"{API}/auth/register", json={"email": self.email, "password": self.pw, "name": "Reg Tester"})
        assert r.status_code == 200, r.text
        data = r.json()
        assert "user" in data
        u = data["user"]
        assert u["email"] == self.email
        assert u.get("role") == "trader"
        # Cookies set
        assert "access_token" in self.s.cookies
        assert "refresh_token" in self.s.cookies
        # No plaintext password fields exposed
        assert "password" not in u
        # /me works
        me = self.s.get(f"{API}/auth/me")
        assert me.status_code == 200
        # account has $100k paper USD
        acct = self.s.get(f"{API}/trading/account")
        assert acct.status_code == 200
        j = acct.json()
        bal = j.get("balance") or {}
        assert bal.get("asset") == "USD"
        assert float(bal["available"]) == pytest.approx(100000.0)

    def test_register_duplicate_400(self):
        self.s.post(f"{API}/auth/register", json={"email": self.email, "password": self.pw})
        r = self.s.post(f"{API}/auth/register", json={"email": self.email, "password": self.pw})
        assert r.status_code == 400

    def test_login_success_and_wrong_password_and_lockout(self):
        # Fresh user
        email = _rand_email("locktest")
        pw = "Passw0rd!23"
        r = self.s.post(f"{API}/auth/register", json={"email": email, "password": pw})
        assert r.status_code == 200
        # logout
        self.s.post(f"{API}/auth/logout")
        # Correct login
        s2 = _session()
        r = s2.post(f"{API}/auth/login", json={"email": email, "password": pw})
        assert r.status_code == 200
        assert "access_token" in s2.cookies

        # 5 wrong attempts to trigger lockout; 6th should be 429
        s3 = _session()
        codes = []
        for i in range(6):
            rr = s3.post(f"{API}/auth/login", json={"email": email, "password": "wrongpass!"})
            codes.append(rr.status_code)
        # First 5 should be 401
        assert codes[:5] == [401] * 5, f"Expected 5x401, got {codes}"
        # BUG: 6th attempt returns 500 due to tz-naive vs tz-aware datetime compare in
        # auth_routes.py:78 (`attempt["locked_until"] > datetime.now(timezone.utc)`).
        # Motor returns naive datetime from Mongo -> TypeError -> 500 instead of 429.
        assert 429 in codes, (
            f"Brute-force lockout broken. Expected 429 in codes, got {codes}. "
            "Root cause: tz-naive locked_until compared to tz-aware now() in auth_routes.py:78"
        )

    def test_refresh_and_logout(self):
        email = _rand_email("reftest")
        pw = "Passw0rd!23"
        r = self.s.post(f"{API}/auth/register", json={"email": email, "password": pw})
        assert r.status_code == 200
        # refresh
        r = self.s.post(f"{API}/auth/refresh")
        assert r.status_code == 200
        # bad refresh
        s2 = _session()
        s2.cookies.set("refresh_token", "invalid.token.here")
        r = s2.post(f"{API}/auth/refresh")
        assert r.status_code == 401
        # logout clears cookies
        r = self.s.post(f"{API}/auth/logout")
        assert r.status_code == 200

    def test_me_requires_auth(self):
        s = _session()
        r = s.get(f"{API}/auth/me")
        assert r.status_code == 401

    def test_lockout_further_attempt_after_window_written_is_429_not_500(self):
        """After lockout is written, another wrong pw must still be 429 (tz-safe read)."""
        email = _rand_email("locktz")
        pw = "Passw0rd!23"
        s = _session()
        r = s.post(f"{API}/auth/register", json={"email": email, "password": pw})
        assert r.status_code == 200
        s.post(f"{API}/auth/logout")
        s2 = _session()
        codes = []
        for _ in range(6):
            rr = s2.post(f"{API}/auth/login", json={"email": email, "password": "wrong!"})
            codes.append(rr.status_code)
        assert codes[:5] == [401] * 5, f"got {codes}"
        assert codes[5] == 429, f"6th attempt must be 429, got {codes}"
        # Further attempts must still be 429 (not 500) - proves tz-normalization on read
        for _ in range(3):
            rr = s2.post(f"{API}/auth/login", json={"email": email, "password": "wrong!"})
            assert rr.status_code == 429, f"post-lockout attempt returned {rr.status_code}, body={rr.text}"

    def test_no_secret_or_hash_leakage_anywhere(self):
        email = _rand_email("leaktest")
        pw = "Passw0rd!23"
        s = _session()
        r = s.post(f"{API}/auth/register", json={"email": email, "password": pw, "name": "Leak"})
        assert r.status_code == 200
        for forbidden in ("password_hash", "mfa_secret_enc", "mfa_pending_enc"):
            assert forbidden not in r.text, f"{forbidden} leaked in register: {r.text}"
        me = s.get(f"{API}/auth/me")
        assert me.status_code == 200
        for forbidden in ("password_hash", "mfa_secret_enc", "mfa_pending_enc"):
            assert forbidden not in me.text, f"{forbidden} leaked in /me: {me.text}"
        # Start MFA setup - creates mfa_pending_enc in DB - /me must still not leak it
        r = s.post(f"{API}/auth/mfa/setup")
        assert r.status_code == 200
        me2 = s.get(f"{API}/auth/me")
        assert me2.status_code == 200
        assert "mfa_pending_enc" not in me2.text, f"mfa_pending_enc leaked after setup: {me2.text}"
        # login response also stripped
        s.post(f"{API}/auth/logout")
        s3 = _session()
        rl = s3.post(f"{API}/auth/login", json={"email": email, "password": pw})
        assert rl.status_code == 200
        for forbidden in ("password_hash", "mfa_secret_enc", "mfa_pending_enc"):
            assert forbidden not in rl.text, f"{forbidden} leaked in login: {rl.text}"


class TestMFALockout:
    """MFA wrong-code failures must also count toward brute-force lockout."""

    def test_mfa_failures_trigger_lockout(self):
        s = _session()
        email = _rand_email("mfalock")
        pw = "Passw0rd!23"
        r = s.post(f"{API}/auth/register", json={"email": email, "password": pw})
        assert r.status_code == 200
        # Enable MFA
        r = s.post(f"{API}/auth/mfa/setup")
        assert r.status_code == 200
        secret = r.json()["secret"]
        code = pyotp.TOTP(secret).now()
        r = s.post(f"{API}/auth/mfa/enable", json={"code": code})
        assert r.status_code == 200
        s.post(f"{API}/auth/logout")

        # 5 wrong MFA attempts (correct password) -> 401 each; 6th -> 429
        s2 = _session()
        codes = []
        for _ in range(6):
            rr = s2.post(f"{API}/auth/login",
                         json={"email": email, "password": pw, "mfa_code": "000000"})
            codes.append(rr.status_code)
        assert codes[:5] == [401] * 5, f"expected 5x401 on wrong MFA, got {codes}"
        assert codes[5] == 429, f"6th wrong-MFA attempt should be 429, got {codes}"


# =========== MFA ===========

class TestMFA:
    def setup_method(self):
        self.s = _session()
        self.email = _rand_email("mfatest")
        self.pw = "Passw0rd!23"
        r = self.s.post(f"{API}/auth/register", json={"email": self.email, "password": self.pw})
        assert r.status_code == 200

    def test_mfa_full_flow_and_login_gating(self):
        # Setup
        r = self.s.post(f"{API}/auth/mfa/setup")
        assert r.status_code == 200
        j = r.json()
        secret = j["secret"]
        assert j.get("otpauth_uri", "").startswith("otpauth://")

        # Wrong code -> 400
        r = self.s.post(f"{API}/auth/mfa/enable", json={"code": "000000"})
        assert r.status_code == 400

        # Correct code -> enable
        code = pyotp.TOTP(secret).now()
        r = self.s.post(f"{API}/auth/mfa/enable", json={"code": code})
        assert r.status_code == 200
        assert r.json().get("mfa_enabled") is True

        # Logout, then login without mfa_code -> mfa_required
        self.s.post(f"{API}/auth/logout")
        s2 = _session()
        r = s2.post(f"{API}/auth/login", json={"email": self.email, "password": self.pw})
        assert r.status_code == 200
        assert r.json().get("mfa_required") is True
        # No cookies should be issued
        assert "access_token" not in s2.cookies

        # Wrong mfa code -> 401
        r = s2.post(f"{API}/auth/login", json={"email": self.email, "password": self.pw, "mfa_code": "000000"})
        assert r.status_code == 401

        # Valid mfa code -> 200 + cookies
        # sleep briefly if the TOTP code just changed to avoid using stale one
        time.sleep(1)
        good = pyotp.TOTP(secret).now()
        r = s2.post(f"{API}/auth/login", json={"email": self.email, "password": self.pw, "mfa_code": good})
        assert r.status_code == 200, r.text
        assert "access_token" in s2.cookies

        # Disable mfa
        good2 = pyotp.TOTP(secret).now()
        r = s2.post(f"{API}/auth/mfa/disable", json={"code": good2})
        assert r.status_code == 200
        assert r.json().get("mfa_enabled") is False


# =========== VAULT ===========

class TestVault:
    def setup_method(self):
        self.s = _session()
        self.email = _rand_email("vaulttest")
        self.pw = "Passw0rd!23"
        r = self.s.post(f"{API}/auth/register", json={"email": self.email, "password": self.pw})
        assert r.status_code == 200

    def test_add_list_test_revoke_and_audit(self):
        # Add
        payload = {"label": "TEST_key", "broker_code": "delta", "api_key": "FAKE_KEY_ABCD1234WXYZ",
                   "api_secret": "FAKE_SECRET_SHOULD_NEVER_LEAK", "permissions": ["read", "trade"]}
        r = self.s.post(f"{API}/vault/keys", json=payload)
        assert r.status_code in (200, 201), r.text
        j = r.json()
        assert "key" in j
        k = j["key"]
        assert "secret_enc" not in k
        assert "api_secret" not in k
        assert k["label"] == "TEST_key"
        key_id = k.get("id") or k.get("_id")
        assert key_id

        # List: masked, no secret_enc
        r = self.s.get(f"{API}/vault/keys")
        assert r.status_code == 200
        keys = r.json()["keys"]
        found = [x for x in keys if (x.get("id") or x.get("_id")) == key_id]
        assert found
        item = found[0]
        assert "secret_enc" not in item
        assert "api_secret" not in item
        assert "key_masked" in item and "••••" in item["key_masked"]
        # secret plaintext must not appear anywhere in listing
        raw = r.text
        assert "FAKE_SECRET_SHOULD_NEVER_LEAK" not in raw

        # Test connectivity fail-safe with fake key (should NOT 500)
        r = self.s.post(f"{API}/vault/keys/{key_id}/test")
        assert r.status_code == 200, r.text
        tj = r.json()
        assert tj.get("ok") is False
        assert "message" in tj

        # Revoke
        r = self.s.delete(f"{API}/vault/keys/{key_id}")
        assert r.status_code == 200
        # Not in list any more
        r = self.s.get(f"{API}/vault/keys")
        assert all((x.get("id") or x.get("_id")) != key_id for x in r.json()["keys"])
        # Revoking again -> 404
        r = self.s.delete(f"{API}/vault/keys/{key_id}")
        assert r.status_code == 404

        # Audit log has key_added + key_revoked
        r = self.s.get(f"{API}/vault/audit")
        assert r.status_code == 200
        actions = [e.get("action") for e in r.json()["entries"]]
        assert "vault.key_added" in actions
        assert "vault.key_revoked" in actions

    def test_stored_secret_is_aesgcm_envelope(self):
        """Query MongoDB directly to verify secret_enc envelope shape."""
        payload = {"label": "TEST_envcheck", "broker_code": "delta",
                   "api_key": "FAKE_KEY_ENV", "api_secret": "PLAINTEXT_MUST_NOT_PERSIST_XYZ",
                   "permissions": ["read"]}
        r = self.s.post(f"{API}/vault/keys", json=payload)
        assert r.status_code in (200, 201)
        key_id = r.json()["key"].get("id") or r.json()["key"].get("_id")
        # Direct DB inspection
        import asyncio
        import sys
        from dotenv import load_dotenv
        load_dotenv("/app/backend/.env")
        sys.path.insert(0, "/app/backend")
        from db import db
        from bson import ObjectId

        async def _fetch():
            return await db.api_credentials.find_one({"_id": ObjectId(key_id)})
        doc = asyncio.get_event_loop().run_until_complete(_fetch()) if False else asyncio.run(_fetch())
        assert doc is not None
        env = doc.get("secret_enc")
        assert isinstance(env, dict)
        assert env.get("alg") == "AES-256-GCM"
        assert "ciphertext" in env and "nonce" in env
        # Plaintext must NOT appear in the document
        as_str = str(doc)
        assert "PLAINTEXT_MUST_NOT_PERSIST_XYZ" not in as_str
        # cleanup
        self.s.delete(f"{API}/vault/keys/{key_id}")


# =========== PAPER → LIVE FAIL-SAFE GATES ===========

class TestLiveGate:
    def setup_method(self):
        self.s = _session()
        self.email = _rand_email("livegate")
        self.pw = "Passw0rd!23"
        r = self.s.post(f"{API}/auth/register", json={"email": self.email, "password": self.pw})
        assert r.status_code == 200

    def _order(self, mode="live", qty=0.001):
        return {"mode": mode, "symbol": "BTCUSD", "side": "buy",
                "type": "market", "qty": qty}

    def test_live_without_key_returns_400(self):
        r = self.s.post(f"{API}/trading/orders", json=self._order("live"))
        assert r.status_code == 400
        assert "No active Delta API key" in r.text

    def test_live_with_key_but_no_mfa_returns_403(self):
        # Add key
        r = self.s.post(f"{API}/vault/keys", json={"label": "TEST_gate", "broker_code": "delta",
                                                    "api_key": "FAKE_KEY", "api_secret": "FAKE_SECRET"})
        assert r.status_code in (200, 201)
        key_id = r.json()["key"].get("id") or r.json()["key"].get("_id")
        # Order with mode live, no MFA -> 403
        r = self.s.post(f"{API}/trading/orders", json=self._order("live"))
        assert r.status_code == 403, r.text
        assert "MFA" in r.text
        # cleanup
        self.s.delete(f"{API}/vault/keys/{key_id}")

    def test_kill_switch_blocks_live_before_key_check(self):
        # Arm kill-switch
        r = self.s.post(f"{API}/trading/kill-switch", json={"armed": True})
        assert r.status_code in (200, 204), r.text
        # No key, no MFA — but risk check runs FIRST, expect risk gate rejection (not 400/403)
        r = self.s.post(f"{API}/trading/orders", json=self._order("live"))
        # The risk gate should reject before the live-branch key/mfa checks.
        # Accept any 4xx where the message references kill-switch / risk
        assert r.status_code in (400, 403, 409, 422), r.text
        body = r.text.lower()
        assert ("kill" in body or "risk" in body or "switch" in body), body
        # disarm
        self.s.post(f"{API}/trading/kill-switch", json={"armed": False})

    def test_paper_mode_unaffected(self):
        r = self.s.post(f"{API}/trading/orders", json=self._order("paper", qty=0.001))
        assert r.status_code == 200, r.text
        j = r.json()
        assert "order" in j
