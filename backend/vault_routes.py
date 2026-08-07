from datetime import datetime, timezone
import asyncio
import logging
import os
from bson import ObjectId
from fastapi import APIRouter, Request, HTTPException, Depends
from pydantic import BaseModel, Field

import security
import delta
from db import db
from deps import get_current_user, serialize
from audit import write_audit
from exchanges.manager import manager

router = APIRouter(prefix="/api/vault", tags=["vault"])
logger = logging.getLogger("quantdesk.vault")

# background auto re-validation interval (seconds)
HEALTH_INTERVAL = int(os.environ.get("VAULT_HEALTH_INTERVAL", "300"))


class KeyIn(BaseModel):
    label: str = Field(max_length=60)
    broker_code: str = "delta"
    env: str = "live"
    api_key: str
    api_secret: str
    permissions: list[str] = ["read", "trade"]


class RotateIn(BaseModel):
    api_key: str | None = None
    api_secret: str
    label: str | None = Field(default=None, max_length=60)
    permissions: list[str] | None = None


def _ip(request):
    return request.headers.get("x-forwarded-for", "unknown").split(",")[0]


async def _run_and_store_test(k):
    """Re-test one credential's connectivity and persist the result. Never raises upward."""
    secret = security.decrypt_secret(k["secret_enc"])
    ok, msg = await manager.test_connectivity(k.get("broker_code", "delta"), k["key_id"], secret)
    await db.api_credentials.update_one(
        {"_id": k["_id"]},
        {"$set": {"last_test_ok": ok, "last_test_msg": msg,
                  "last_tested_at": datetime.now(timezone.utc)}})
    return ok, msg


async def health_check_loop():
    """Periodically re-validate all active broker credentials so the security strip
    reflects live connection health. Pure metadata updates — never touches orders,
    positions or balances, so paper trading is unaffected."""
    while True:
        try:
            cur = db.api_credentials.find({"status": "active"})
            async for k in cur:
                try:
                    await _run_and_store_test(k)
                except Exception as e:
                    logger.warning("health check failed for key %s: %s", k.get("_id"), e)
        except Exception as e:
            logger.error("vault health loop error: %s", e)
        await asyncio.sleep(HEALTH_INTERVAL)


@router.get("/keys")
async def list_keys(user=Depends(get_current_user)):
    cur = db.api_credentials.find({"user_id": user["_id"]})
    out = []
    async for k in cur:
        s = serialize(k)
        s.pop("secret_enc", None)
        s["key_masked"] = (k.get("key_id", "")[:4] + "••••" + k.get("key_id", "")[-4:]) if k.get("key_id") else "••••"
        out.append(s)
    return {"keys": out}


@router.post("/keys")
async def add_key(body: KeyIn, request: Request, user=Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    doc = {
        "user_id": user["_id"], "broker_code": body.broker_code, "label": body.label,
        "env": body.env, "key_id": body.api_key,
        "secret_enc": security.encrypt_secret(body.api_secret),
        "permissions": body.permissions, "status": "active",
        "created_at": now, "rotated_at": now,
    }
    res = await db.api_credentials.insert_one(doc)
    await write_audit(user["_id"], "vault.key_added", "api_credential", res.inserted_id,
                      meta={"label": body.label, "broker": body.broker_code}, ip=_ip(request))
    doc["_id"] = res.inserted_id
    s = serialize(doc)
    s.pop("secret_enc", None)
    return {"key": s}


@router.post("/keys/{key_id}/test")
async def test_key(key_id: str, user=Depends(get_current_user)):
    k = await db.api_credentials.find_one({"_id": ObjectId(key_id), "user_id": user["_id"]})
    if not k:
        raise HTTPException(status_code=404, detail="Key not found")
    ok, msg = await _run_and_store_test(k)
    return {"ok": ok, "message": msg}


@router.post("/keys/health-check")
async def health_check_all(user=Depends(get_current_user)):
    """On-demand re-validation of all active keys for the current user."""
    out = []
    cur = db.api_credentials.find({"user_id": user["_id"], "status": "active"})
    async for k in cur:
        try:
            ok, msg = await _run_and_store_test(k)
        except Exception as e:
            ok, msg = False, f"error: {e}"
        out.append({"id": str(k["_id"]), "label": k.get("label"), "ok": ok, "message": msg})
    return {"checked": len(out), "results": out}


@router.post("/keys/{key_id}/rotate")
async def rotate_key(key_id: str, body: RotateIn, request: Request, user=Depends(get_current_user)):
    k = await db.api_credentials.find_one({"_id": ObjectId(key_id), "user_id": user["_id"]})
    if not k:
        raise HTTPException(status_code=404, detail="Key not found")
    now = datetime.now(timezone.utc)
    upd = {
        "secret_enc": security.encrypt_secret(body.api_secret),
        "rotated_at": now,
        # secret changed -> previous verification is stale
        "last_test_ok": None, "last_test_msg": None, "last_tested_at": None,
    }
    if body.api_key:
        upd["key_id"] = body.api_key
    if body.label:
        upd["label"] = body.label
    if body.permissions is not None:
        upd["permissions"] = body.permissions
    await db.api_credentials.update_one({"_id": k["_id"]}, {"$set": upd})
    await write_audit(user["_id"], "vault.key_rotated", "api_credential", k["_id"],
                      meta={"label": upd.get("label", k.get("label"))}, ip=_ip(request))
    # auto re-test the freshly rotated credential
    new_key_id = upd.get("key_id", k["key_id"])
    ok, msg = await manager.test_connectivity(k.get("broker_code", "delta"), new_key_id, body.api_secret)
    await db.api_credentials.update_one({"_id": k["_id"]},
                                        {"$set": {"last_test_ok": ok, "last_test_msg": msg,
                                                  "last_tested_at": datetime.now(timezone.utc)}})
    fresh = await db.api_credentials.find_one({"_id": k["_id"]})
    s = serialize(fresh)
    s.pop("secret_enc", None)
    s["key_masked"] = (new_key_id[:4] + "••••" + new_key_id[-4:]) if new_key_id else "••••"
    return {"key": s, "test": {"ok": ok, "message": msg}}


@router.delete("/keys/{key_id}")
async def revoke_key(key_id: str, request: Request, user=Depends(get_current_user)):
    k = await db.api_credentials.find_one({"_id": ObjectId(key_id), "user_id": user["_id"]})
    if not k:
        raise HTTPException(status_code=404, detail="Key not found")
    await db.api_credentials.delete_one({"_id": k["_id"]})
    await write_audit(user["_id"], "vault.key_revoked", "api_credential", k["_id"],
                      meta={"label": k.get("label")}, ip=_ip(request))
    return {"ok": True}


@router.get("/audit")
async def audit_log(user=Depends(get_current_user), limit: int = 100):
    cur = db.audit_logs.find({"actor_id": str(user["_id"])}).sort("_id", -1).limit(min(limit, 300))
    return {"entries": [serialize(e) async for e in cur]}
