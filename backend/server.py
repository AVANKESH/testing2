import os
import logging
from dotenv import load_dotenv
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from datetime import datetime, timezone

import security
from db import db, client
import auth_routes
import vault_routes
import market_routes
import trading_routes
import media_routes
import journal_routes
import ws_gateway
import engine
import storage
from market_hub import hub

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("quantdesk")

app = FastAPI(title="QuantDesk API")

app.include_router(auth_routes.router)
app.include_router(vault_routes.router)
app.include_router(market_routes.router)
app.include_router(trading_routes.router)
app.include_router(media_routes.router)
app.include_router(journal_routes.router)
app.include_router(ws_gateway.router)


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "quantdesk", "ts": datetime.now(timezone.utc).isoformat()}


origins = [o for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o]
frontend = os.environ.get("FRONTEND_URL")
if frontend and frontend not in origins:
    origins.append(frontend)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=origins if origins != ["*"] else ["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


async def seed_and_index():
    await db.users.create_index("email", unique=True)
    await db.password_reset_tokens.create_index("expires_at", expireAfterSeconds=0)
    await db.login_attempts.create_index("identifier")
    await db.orders.create_index([("user_id", 1), ("status", 1), ("_id", -1)])
    await db.orders.create_index([("user_id", 1), ("client_order_id", 1)], unique=True)
    await db.audit_logs.create_index([("actor_id", 1), ("_id", -1)])

    admin_email = os.environ.get("ADMIN_EMAIL", "owner@quantdesk.io").lower()
    admin_password = os.environ.get("ADMIN_PASSWORD", "QuantDesk!2026")
    existing = await db.users.find_one({"email": admin_email})
    now = datetime.now(timezone.utc)
    if existing is None:
        res = await db.users.insert_one({
            "email": admin_email, "password_hash": security.hash_password(admin_password),
            "name": "Owner", "role": "owner", "status": "active",
            "mfa_enabled": False, "mfa_secret_enc": None, "created_at": now})
        uid = res.inserted_id
        await db.risk_profiles.insert_one({
            "user_id": uid, "version": 1, "max_order_notional": 50000, "max_position_qty": 100,
            "max_leverage": 20, "max_open_orders": 20, "daily_loss_cap": 2000,
            "max_consecutive_losses": 5, "kill_switch": False, "effective_from": now})
        await db.balances.insert_one({"user_id": uid, "asset": "USD",
                                      "available": 100000.0, "locked": 0.0, "ts": now})
        logger.info("Seeded owner account %s", admin_email)
    elif not security.verify_password(admin_password, existing["password_hash"]):
        await db.users.update_one({"email": admin_email},
                                  {"$set": {"password_hash": security.hash_password(admin_password)}})


@app.on_event("startup")
async def on_startup():
    import asyncio
    try:
        await seed_and_index()
    except Exception as e:
        logger.error("Startup seed error: %s", e)
    try:
        await hub.start()
        asyncio.create_task(engine.run_engine())
        asyncio.create_task(vault_routes.health_check_loop())
        await storage.startup_init()
    except Exception as e:
        logger.error("Hub/engine start error: %s", e)


@app.on_event("shutdown")
async def on_shutdown():
    await hub.stop()
    client.close()
