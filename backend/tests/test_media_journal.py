"""Media (object storage) + Trade Journal backend tests.
Run with: pytest backend/tests/test_media_journal.py -o addopts=""
(these tests share module-level state via pytest.<attr> so must not be split across xdist workers)
"""
import io
import os
import uuid
import struct
import zlib
import pytest
import requests

BASE_URL = None
try:
    with open("/app/frontend/.env") as f:
        for line in f:
            if line.startswith("REACT_APP_BACKEND_URL"):
                BASE_URL = line.split("=", 1)[1].strip().rstrip("/")
except Exception:
    pass
BASE_URL = BASE_URL or os.environ["REACT_APP_BACKEND_URL"].rstrip("/")

OWNER_EMAIL = "owner@quantdesk.io"
OWNER_PASSWORD = "QuantDesk!2026"


def _tiny_png() -> bytes:
    """Build a minimal valid 1x1 red PNG in-memory."""
    sig = b"\x89PNG\r\n\x1a\n"
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    raw = b"\x00\xff\x00\x00"  # filter byte + RGB
    idat = chunk(b"IDAT", zlib.compress(raw))
    iend = chunk(b"IEND", b"")
    return sig + ihdr + idat + iend


def _sess():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def owner():
    s = _sess()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
    assert r.status_code == 200, r.text
    return s


@pytest.fixture(scope="module")
def other_user():
    s = _sess()
    email = f"media_{uuid.uuid4().hex[:10]}@quantdesk.io"
    r = s.post(f"{BASE_URL}/api/auth/register",
               json={"email": email, "password": "TestPass!2026", "name": "Media Other"})
    assert r.status_code == 200, r.text
    return s


class TestMediaUpload:
    def test_upload_png(self, owner):
        png = _tiny_png()
        files = {"file": ("TEST_pixel.png", png, "image/png")}
        # multipart => must not send Content-Type: application/json
        s = requests.Session()
        s.cookies.update(owner.cookies)
        r = s.post(f"{BASE_URL}/api/media/upload", files=files)
        assert r.status_code == 200, r.text
        j = r.json()["file"]
        assert j["original_filename"] == "TEST_pixel.png"
        assert j["content_type"] == "image/png"
        assert j["size"] == len(png)
        assert "id" in j
        pytest.png_id = j["id"]
        pytest.png_bytes = png

    def test_upload_txt(self, owner):
        s = requests.Session(); s.cookies.update(owner.cookies)
        r = s.post(f"{BASE_URL}/api/media/upload",
                   files={"file": ("TEST_note.txt", b"hello world", "text/plain")})
        assert r.status_code == 200, r.text
        pytest.txt_id = r.json()["file"]["id"]

    def test_upload_unsupported_ext(self, owner):
        s = requests.Session(); s.cookies.update(owner.cookies)
        r = s.post(f"{BASE_URL}/api/media/upload",
                   files={"file": ("evil.exe", b"MZ\x00", "application/octet-stream")})
        assert r.status_code == 400, r.text
        assert "Unsupported" in r.json()["detail"] or "exe" in r.json()["detail"].lower()


class TestMediaListDownload:
    def test_list_contains_uploads(self, owner):
        r = owner.get(f"{BASE_URL}/api/media")
        assert r.status_code == 200
        ids = [f["id"] for f in r.json()["files"]]
        assert pytest.png_id in ids
        assert pytest.txt_id in ids
        # most-recent first: txt was uploaded after png
        assert ids.index(pytest.txt_id) < ids.index(pytest.png_id)

    def test_download_returns_exact_bytes(self, owner):
        r = owner.get(f"{BASE_URL}/api/media/files/{pytest.png_id}")
        assert r.status_code == 200
        assert r.headers.get("Content-Type", "").startswith("image/png")
        assert r.content == pytest.png_bytes

    def test_other_user_cannot_access(self, other_user):
        r = other_user.get(f"{BASE_URL}/api/media/files/{pytest.png_id}")
        assert r.status_code == 404


class TestMediaSoftDelete:
    def test_soft_delete_removes_from_list_and_download(self, owner):
        r = owner.delete(f"{BASE_URL}/api/media/{pytest.txt_id}")
        assert r.status_code == 200
        # not in list
        lst = owner.get(f"{BASE_URL}/api/media").json()["files"]
        assert not any(f["id"] == pytest.txt_id for f in lst)
        # download 404
        r = owner.get(f"{BASE_URL}/api/media/files/{pytest.txt_id}")
        assert r.status_code == 404


# -------- Journal --------
class TestJournal:
    def test_create_entry_with_screenshot(self, owner):
        payload = {
            "symbol": "BTCUSD", "direction": "long",
            "notes": "TEST winning trade", "tags": ["breakout", "TEST"],
            "pnl": 250.5, "r_multiple": 2.5, "screenshot_ids": [pytest.png_id],
        }
        r = owner.post(f"{BASE_URL}/api/journal", json=payload)
        assert r.status_code == 200, r.text
        e = r.json()["entry"]
        assert e["symbol"] == "BTCUSD"
        assert e["screenshot_ids"] == [pytest.png_id]
        assert e["pnl"] == 250.5
        pytest.win_id = e["id"]

    def test_create_losing_entry(self, owner):
        r = owner.post(f"{BASE_URL}/api/journal", json={
            "symbol": "ETHUSD", "direction": "short",
            "notes": "TEST losing", "tags": ["TEST"],
            "pnl": -75.0, "r_multiple": -1.0, "screenshot_ids": [],
        })
        assert r.status_code == 200, r.text
        pytest.loss_id = r.json()["entry"]["id"]

    def test_list_and_stats(self, owner):
        r = owner.get(f"{BASE_URL}/api/journal")
        assert r.status_code == 200
        j = r.json()
        ids = [e["id"] for e in j["entries"]]
        assert pytest.win_id in ids and pytest.loss_id in ids
        stats = j["stats"]
        # There may be other entries; verify math holistically
        assert "count" in stats and "win_rate" in stats and "avg_r" in stats and "net_pnl" in stats
        # Sanity: if only these two present, win_rate == 50
        entries = j["entries"]
        wins = [e for e in entries if (e.get("pnl") or 0) > 0]
        losses = [e for e in entries if (e.get("pnl") or 0) < 0]
        n = len(wins) + len(losses)
        expected_wr = round(len(wins) / n * 100, 1) if n else 0
        assert stats["win_rate"] == expected_wr

    def test_delete_entry(self, owner):
        r = owner.delete(f"{BASE_URL}/api/journal/{pytest.win_id}")
        assert r.status_code == 200
        r = owner.delete(f"{BASE_URL}/api/journal/{pytest.loss_id}")
        assert r.status_code == 200
        # gone
        j = owner.get(f"{BASE_URL}/api/journal").json()
        ids = [e["id"] for e in j["entries"]]
        assert pytest.win_id not in ids and pytest.loss_id not in ids


class TestWinRateIsolated:
    """Isolated user to verify exact 50% win rate math."""
    def test_exact_50_percent(self):
        s = _sess()
        email = f"wr_{uuid.uuid4().hex[:8]}@quantdesk.io"
        r = s.post(f"{BASE_URL}/api/auth/register",
                   json={"email": email, "password": "TestPass!2026", "name": "WR"})
        assert r.status_code == 200
        s.post(f"{BASE_URL}/api/journal", json={"symbol": "BTCUSD", "direction": "long",
                                                 "pnl": 100.0, "r_multiple": 2.0})
        s.post(f"{BASE_URL}/api/journal", json={"symbol": "BTCUSD", "direction": "short",
                                                 "pnl": -50.0, "r_multiple": -1.0})
        j = s.get(f"{BASE_URL}/api/journal").json()
        assert j["stats"]["count"] == 2
        assert j["stats"]["win_rate"] == 50.0
        assert j["stats"]["net_pnl"] == 50.0
        assert j["stats"]["avg_r"] == 0.5
