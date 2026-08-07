"""WebSocket gateway. Clients authenticate via the access-token cookie,
then subscribe to (exchange, symbol) pairs; market data is delivered from the
shared hub over Redis Pub/Sub (or in-process fallback).

Subscribe message: {"action":"subscribe", "symbols":[...], "exchange":"bybit"}
`exchange` is optional and defaults to "delta" for backward compatibility."""
import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

import security
from market_hub import hub

logger = logging.getLogger("quantdesk.ws")
router = APIRouter()
DEFAULT_EXCHANGE = "delta"


@router.websocket("/api/ws")
async def market_ws(websocket: WebSocket):
    token = websocket.cookies.get("access_token")
    payload = security.decode_token(token) if token else None
    if not payload or payload.get("type") != "access":
        await websocket.close(code=4401)
        return
    await websocket.accept()

    keys = set()  # subscribed composite keys "exchange:symbol"
    queue = asyncio.Queue(maxsize=2000)
    pubsub = hub.redis.pubsub() if hub.redis else None
    fwd = None

    async def forward_redis():
        while True:
            try:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            except Exception:
                await asyncio.sleep(0.1)
                continue
            if msg and msg.get("type") == "message":
                try:
                    await websocket.send_text(msg["data"])
                except Exception:
                    return
            else:
                await asyncio.sleep(0.005)

    async def forward_local():
        while True:
            data = await queue.get()
            try:
                await websocket.send_text(data)
            except Exception:
                return

    def ensure_forward():
        nonlocal fwd
        if fwd is None:
            fwd = asyncio.create_task(forward_redis() if pubsub else forward_local())

    async def subscribe(sym, exchange):
        key = f"{exchange}:{sym}"
        if key in keys:
            return
        keys.add(key)
        hub.ensure(sym, exchange)
        if pubsub:
            await pubsub.subscribe(f"md:{key}")
        else:
            hub.add_local(key, queue)
        ensure_forward()
        snap = await hub.snapshot(sym, exchange)
        if snap:
            await websocket.send_text(json.dumps({"type": "snapshot", "exchange": exchange, "symbol": sym, "data": snap}))

    async def unsubscribe(sym, exchange):
        key = f"{exchange}:{sym}"
        if key not in keys:
            return
        keys.discard(key)
        hub.release(sym, exchange)
        if pubsub:
            await pubsub.unsubscribe(f"md:{key}")
        else:
            hub.remove_local(key, queue)

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            action = msg.get("action")
            exchange = msg.get("exchange") or DEFAULT_EXCHANGE
            syms = msg.get("symbols") or ([msg["symbol"]] if msg.get("symbol") else [])
            if action == "subscribe":
                for s in syms:
                    await subscribe(s, exchange)
            elif action == "unsubscribe":
                for s in syms:
                    await unsubscribe(s, exchange)
            elif action == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.debug("ws error %s", e)
    finally:
        if fwd:
            fwd.cancel()
        for key in list(keys):
            ex, _, sym = key.partition(":")
            hub.release(sym, ex)
            if pubsub:
                try:
                    await pubsub.unsubscribe(f"md:{key}")
                except Exception:
                    pass
            else:
                hub.remove_local(key, queue)
        if pubsub:
            try:
                await pubsub.close()
            except Exception:
                pass
