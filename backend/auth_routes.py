from datetime import datetime, timezone, timedelta
from bson import ObjectId
from fastapi import APIRouter, Request, Response, HTTPException, Depends
from pydantic import BaseModel, EmailStr, Field

import security
from db import db
from deps import get_current_user, serialize
from audit import write_audit

router = APIRouter(prefix="/api/auth", tags=["auth"])

LOCK_THRESHOLD = 5
LOCK_MINUTES = 15


def _is_locked(attempt) -> bool:
    lu = attempt.get("locked_until") if attempt else None
    if not lu:
        return False
    if lu.tzinfo is None:  # Motor reads BSON datetimes tz-naive by default
        lu = lu.replace(tzinfo=timezone.utc)
    return lu > datetime.now(timezone.utc)


async def _register_failed_attempt(ident, attempt):
    count = (attempt.get("count", 0) if attempt else 0) + 1
    upd = {"count": count}
    if count >= LOCK_THRESHOLD:
        upd["locked_until"] = datetime.now(timezone.utc) + timedelta(minutes=LOCK_MINUTES)
    await db.login_attempts.update_one({"identifier": ident}, {"$set": upd}, upsert=True)


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    name: str = Field(default="Trader", max_length=80)


class LoginIn(BaseModel):
    email: EmailStr
    password: str
    mfa_code: str | None = None


class MfaCodeIn(BaseModel):
    code: str


def _set_cookies(response: Response, user):
    access = security.create_access_token(str(user["_id"]), user["email"], user.get("role", "owner"))
    refresh = security.create_refresh_token(str(user["_id"]))
    response.set_cookie("access_token", access, httponly=True, secure=True,
                        samesite="none", max_age=900, path="/")
    response.set_cookie("refresh_token", refresh, httponly=True, secure=True,
                        samesite="none", max_age=604800, path="/")


def _client_ip(request: Request):
    return request.headers.get("x-forwarded-for", request.client.host if request.client else "unknown").split(",")[0]


@router.post("/register")
async def register(body: RegisterIn, request: Request, response: Response):
    email = body.email.lower()
    if await db.users.find_one({"email": email}):
        raise HTTPException(status_code=400, detail="Email already registered")
    now = datetime.now(timezone.utc)
    doc = {
        "email": email, "password_hash": security.hash_password(body.password),
        "name": body.name, "role": "trader", "status": "active",
        "mfa_enabled": False, "mfa_secret_enc": None, "created_at": now,
    }
    res = await db.users.insert_one(doc)
    doc["_id"] = res.inserted_id
    await db.risk_profiles.insert_one({
        "user_id": res.inserted_id, "version": 1, "max_order_notional": 50000,
        "max_position_qty": 100, "max_leverage": 20, "max_open_orders": 20,
        "daily_loss_cap": 2000, "max_consecutive_losses": 5, "kill_switch": False,
        "effective_from": now,
    })
    await db.balances.insert_one({"user_id": res.inserted_id, "asset": "USD",
                                  "available": 100000.0, "locked": 0.0, "ts": now})
    _set_cookies(response, doc)
    await write_audit(res.inserted_id, "user.register", "user", res.inserted_id, ip=_client_ip(request))
    return {"user": serialize(doc)}


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response):
    email = body.email.lower()
    ip = _client_ip(request)
    ident = f"{ip}:{email}"
    attempt = await db.login_attempts.find_one({"identifier": ident})
    if _is_locked(attempt):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")

    user = await db.users.find_one({"email": email})
    if not user or not security.verify_password(body.password, user["password_hash"]):
        await _register_failed_attempt(ident, attempt)
        await write_audit(user["_id"] if user else None, "auth.login_failed", "user",
                          user["_id"] if user else None, ip=ip)
        raise HTTPException(status_code=401, detail="Invalid email or password")

    if user.get("mfa_enabled"):
        if not body.mfa_code:
            return {"mfa_required": True}
        secret = security.decrypt_secret(user["mfa_secret_enc"])
        if not security.verify_totp(secret, body.mfa_code):
            await _register_failed_attempt(ident, attempt)
            await write_audit(user["_id"], "auth.mfa_failed", "user", user["_id"], ip=ip)
            raise HTTPException(status_code=401, detail="Invalid MFA code")

    await db.login_attempts.delete_one({"identifier": ident})
    _set_cookies(response, user)
    await write_audit(user["_id"], "auth.login", "user", user["_id"], ip=ip)
    return {"user": serialize(user)}


@router.post("/refresh")
async def refresh(request: Request, response: Response):
    token = request.cookies.get("refresh_token")
    payload = security.decode_token(token) if token else None
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    user = await db.users.find_one({"_id": ObjectId(payload["sub"])})
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    _set_cookies(response, user)
    return {"user": serialize(user)}


@router.post("/logout")
async def logout(response: Response, user=Depends(get_current_user)):
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("refresh_token", path="/")
    return {"ok": True}


@router.get("/me")
async def me(user=Depends(get_current_user)):
    return {"user": serialize(user)}


@router.post("/mfa/setup")
async def mfa_setup(user=Depends(get_current_user)):
    secret = security.generate_totp_secret()
    enc = security.encrypt_secret(secret)
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"mfa_pending_enc": enc}})
    return {"secret": secret, "otpauth_uri": security.totp_provisioning_uri(secret, user["email"])}


@router.post("/mfa/enable")
async def mfa_enable(body: MfaCodeIn, request: Request, user=Depends(get_current_user)):
    pending = user.get("mfa_pending_enc")
    if not pending:
        raise HTTPException(status_code=400, detail="Start MFA setup first")
    secret = security.decrypt_secret(pending)
    if not security.verify_totp(secret, body.code):
        raise HTTPException(status_code=400, detail="Invalid code")
    await db.users.update_one({"_id": user["_id"]}, {
        "$set": {"mfa_enabled": True, "mfa_secret_enc": pending},
        "$unset": {"mfa_pending_enc": ""}})
    await write_audit(user["_id"], "auth.mfa_enabled", "user", user["_id"], ip=_client_ip(request))
    return {"mfa_enabled": True}


@router.post("/mfa/disable")
async def mfa_disable(body: MfaCodeIn, request: Request, user=Depends(get_current_user)):
    if not user.get("mfa_enabled"):
        raise HTTPException(status_code=400, detail="MFA not enabled")
    secret = security.decrypt_secret(user["mfa_secret_enc"])
    if not security.verify_totp(secret, body.code):
        raise HTTPException(status_code=400, detail="Invalid code")
    await db.users.update_one({"_id": user["_id"]},
                              {"$set": {"mfa_enabled": False, "mfa_secret_enc": None}})
    await write_audit(user["_id"], "auth.mfa_disabled", "user", user["_id"], ip=_client_ip(request))
    return {"mfa_enabled": False}
