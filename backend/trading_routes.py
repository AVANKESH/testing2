import uuid
from datetime import datetime, timezone, timedelta
from typing import Literal
from bson import ObjectId
from fastapi import APIRouter, Request, HTTPException, Depends
from pydantic import BaseModel, Field, field_validator

import security
import delta
import brokers
import engine
from exchanges.manager import manager
from db import db
from deps import get_current_user, serialize
from audit import write_audit
from market_hub import hub

router = APIRouter(prefix="/api/trading", tags=["trading"])
OPEN = ["PENDING", "ACK", "PARTIAL", "WORKING", "HELD"]


class RiskIn(BaseModel):
    max_order_notional: float | None = None
    max_position_qty: float | None = None
    max_leverage: float | None = None
    max_open_orders: int | None = None
    daily_loss_cap: float | None = None
    max_consecutive_losses: int | None = None
    kill_switch: bool | None = None
    auto_sl: bool | None = None
    auto_sl_pct: float | None = None
    daily_profit_target: float | None = None
    max_drawdown: float | None = None


DEFAULT_RISK = {
    "max_order_notional": 50000, "max_position_qty": 100, "max_leverage": 20,
    "max_open_orders": 20, "daily_loss_cap": 2000, "max_consecutive_losses": 5,
    "kill_switch": False, "auto_sl": False, "auto_sl_pct": 1.0,
    "daily_profit_target": 0, "max_drawdown": 0,
}


class OrderIn(BaseModel):
    symbol: str
    side: str
    type: str = "market"  # market|limit|stop_market|stop_limit|trailing_stop|oco
    qty: float = Field(gt=0)
    price: float | None = None
    trigger_price: float | None = None
    trail_offset: float | None = None
    take_profit: float | None = None
    stop_loss: float | None = None
    leverage: float = 1
    tif: Literal["GTC", "IOC", "FOK"] = "GTC"
    post_only: bool = False
    reduce_only: bool = False
    mode: Literal["paper", "live"] = "paper"
    client_order_id: str | None = None

    @field_validator("side", mode="before")
    @classmethod
    def _norm_side(cls, v):
        v = str(v).strip().lower()
        if v not in ("buy", "sell"):
            raise ValueError("side must be 'buy' or 'sell'")
        return v

    @field_validator("type", mode="before")
    @classmethod
    def _norm_type(cls, v):
        v = str(v).strip().lower()
        allowed = {"market", "limit", "stop_market", "stop_limit", "trailing_stop", "oco"}
        if v not in allowed:
            raise ValueError(f"type must be one of {sorted(allowed)}")
        return v


class ModifyIn(BaseModel):
    price: float | None = None
    trigger_price: float | None = None
    qty: float | None = None


class CalcIn(BaseModel):
    entry: float
    stop: float
    risk_amount: float
    take_profit: float | None = None


def _ip(request):
    return request.headers.get("x-forwarded-for", "unknown").split(",")[0]


async def get_risk(user_id):
    return await db.risk_profiles.find_one({"user_id": user_id}, sort=[("version", -1)])


@router.get("/brokers")
async def broker_list(user=Depends(get_current_user)):
    return {"brokers": brokers.list_adapters()}


@router.get("/risk")
async def read_risk(user=Depends(get_current_user)):
    return {"risk": serialize(await get_risk(user["_id"]))}


@router.put("/risk")
async def update_risk(body: RiskIn, request: Request, user=Depends(get_current_user)):
    prev = await get_risk(user["_id"])
    version = (prev.get("version", 0) if prev else 0) + 1
    # merge partial update over previous profile (or sensible defaults)
    base = {k: (prev.get(k) if prev and prev.get(k) is not None else DEFAULT_RISK[k]) for k in DEFAULT_RISK}
    updates = body.model_dump(exclude_none=True)
    merged = {**base, **updates}
    doc = {"user_id": user["_id"], "version": version, **merged,
           "effective_from": datetime.now(timezone.utc)}
    await db.risk_profiles.insert_one(doc)
    await write_audit(user["_id"], "risk.updated", "risk_profile", None, meta=updates, ip=_ip(request))
    return {"risk": serialize(doc)}


@router.post("/kill-switch")
async def kill_switch(request: Request, user=Depends(get_current_user)):
    prev = await get_risk(user["_id"])
    version = (prev.get("version", 0) if prev else 0) + 1
    base = {k: (prev.get(k) if prev and prev.get(k) is not None else DEFAULT_RISK[k]) for k in DEFAULT_RISK}
    doc = {"user_id": user["_id"], **base, "version": version,
           "kill_switch": True, "effective_from": datetime.now(timezone.utc)}
    await db.risk_profiles.insert_one(doc)
    await db.orders.update_many({"user_id": user["_id"], "status": {"$in": OPEN}},
                                {"$set": {"status": "CANCELLED", "updated_at": datetime.now(timezone.utc)}})
    await write_audit(user["_id"], "risk.kill_switch", "risk_profile", None, ip=_ip(request))
    return {"kill_switch": True, "message": "Kill-switch engaged. Open orders cancelled, new orders blocked."}


@router.post("/calc")
async def position_calc(body: CalcIn, user=Depends(get_current_user)):
    dist = abs(body.entry - body.stop)
    if dist <= 0:
        raise HTTPException(status_code=400, detail="Entry and stop must differ")
    qty = body.risk_amount / dist
    notional = qty * body.entry
    rr = None
    if body.take_profit:
        reward = abs(body.take_profit - body.entry)
        rr = round(reward / dist, 2)
    return {"qty": round(qty, 6), "notional": round(notional, 2), "risk_per_unit": round(dist, 6),
            "r_multiple_target": rr}


async def _run_risk_checks(user, body: OrderIn, ref_price):
    risk = await get_risk(user["_id"])
    if not risk:
        return
    if risk.get("kill_switch"):
        raise HTTPException(status_code=403, detail={"rule": "KILL_SWITCH", "message": "Kill-switch is engaged"})
    if body.reduce_only:
        return
    notional = body.qty * (ref_price or body.price or 0)
    if notional > risk["max_order_notional"]:
        raise HTTPException(status_code=400, detail={"rule": "MAX_NOTIONAL",
            "message": f"Order notional {notional:,.0f} exceeds cap {risk['max_order_notional']:,.0f}"})
    if body.leverage > risk["max_leverage"]:
        raise HTTPException(status_code=400, detail={"rule": "MAX_LEVERAGE",
            "message": f"Leverage {body.leverage}x exceeds max {risk['max_leverage']}x"})
    open_count = await db.orders.count_documents({"user_id": user["_id"], "status": {"$in": OPEN}})
    if open_count >= risk["max_open_orders"]:
        raise HTTPException(status_code=400, detail={"rule": "MAX_OPEN_ORDERS",
            "message": f"Open order limit {risk['max_open_orders']} reached"})
    pos = await db.positions.find_one({"user_id": user["_id"], "symbol": body.symbol, "status": "open"})
    cur_qty = pos["qty"] if pos else 0
    if abs(cur_qty) + body.qty > risk["max_position_qty"]:
        raise HTTPException(status_code=400, detail={"rule": "MAX_POSITION_QTY",
            "message": f"Position qty would exceed {risk['max_position_qty']}"})
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    realized = 0
    async for a in db.fills.aggregate([{"$match": {"user_id": user["_id"], "ts": {"$gte": since}}},
                                       {"$group": {"_id": None, "pnl": {"$sum": "$realized_pnl"}}}]):
        realized = a.get("pnl", 0) or 0
    if realized <= -abs(risk["daily_loss_cap"]):
        raise HTTPException(status_code=403, detail={"rule": "DAILY_LOSS_CAP",
            "message": f"Daily loss cap {risk['daily_loss_cap']:,.0f} hit. Trading halted."})


def _new_order(user_id, body, **over):
    now = datetime.now(timezone.utc)
    d = {
        "user_id": user_id, "symbol": body.symbol, "side": body.side, "type": body.type,
        "qty": body.qty, "price": body.price, "trigger_price": body.trigger_price,
        "trail_offset": body.trail_offset, "trail_anchor": None, "leverage": body.leverage,
        "tif": body.tif, "post_only": body.post_only, "reduce_only": body.reduce_only,
        "role": "standalone", "group_id": None,
        "mode": body.mode, "client_order_id": body.client_order_id or str(uuid.uuid4()),
        "broker_order_id": None, "status": "WORKING", "filled_qty": 0.0, "avg_fill_price": None,
        "created_at": now, "updated_at": now,
    }
    d.update(over)
    return d


def _oid(v):
    try:
        return ObjectId(v)
    except Exception:
        raise HTTPException(status_code=404, detail="Order not found")


async def _smart_validate(user, body: OrderIn, mark):
    """Reject structurally-wrong orders before they can be sent (fat-finger guard)."""
    if body.qty <= 0:
        raise HTTPException(status_code=400, detail={"rule": "VALIDATION", "message": "Quantity must be positive"})
    if body.type in ("limit", "stop_limit", "oco") and (body.price is None or body.price <= 0):
        raise HTTPException(status_code=400, detail={"rule": "VALIDATION", "message": "A valid limit price is required"})
    if body.type in ("stop_market", "stop_limit", "oco") and (body.trigger_price is None or body.trigger_price <= 0):
        raise HTTPException(status_code=400, detail={"rule": "VALIDATION", "message": "A valid trigger price is required"})
    if body.type == "trailing_stop" and (not body.trail_offset or body.trail_offset <= 0):
        raise HTTPException(status_code=400, detail={"rule": "VALIDATION", "message": "Trail offset must be positive"})
    if not mark:
        return
    # fat-finger: any working price wildly away from mark
    for px in (body.price, body.trigger_price):
        if px and (px > mark * 3 or px < mark / 3):
            raise HTTPException(status_code=400, detail={"rule": "FAT_FINGER",
                "message": f"Price {px:g} is >3x away from mark {mark:g}. Blocked."})
    # entry stop direction sanity (non-reduce): buy-stop above, sell-stop below
    if body.type == "stop_market" and not body.reduce_only and body.trigger_price:
        if body.side == "buy" and body.trigger_price < mark:
            raise HTTPException(status_code=400, detail={"rule": "SMART_VALIDATION",
                "message": "Buy-stop trigger must be ABOVE market (else use a limit)"})
        if body.side == "sell" and body.trigger_price > mark:
            raise HTTPException(status_code=400, detail={"rule": "SMART_VALIDATION",
                "message": "Sell-stop trigger must be BELOW market (else use a limit)"})
    # bracket sanity
    if body.take_profit or body.stop_loss:
        ref = body.price if body.type == "limit" and body.price else mark
        if body.side == "buy":
            if body.take_profit and body.take_profit <= ref:
                raise HTTPException(status_code=400, detail={"rule": "SMART_VALIDATION", "message": "Long TP must be above entry"})
            if body.stop_loss and body.stop_loss >= ref:
                raise HTTPException(status_code=400, detail={"rule": "SMART_VALIDATION", "message": "Long SL must be below entry"})
        else:
            if body.take_profit and body.take_profit >= ref:
                raise HTTPException(status_code=400, detail={"rule": "SMART_VALIDATION", "message": "Short TP must be below entry"})
            if body.stop_loss and body.stop_loss <= ref:
                raise HTTPException(status_code=400, detail={"rule": "SMART_VALIDATION", "message": "Short SL must be above entry"})
    # reduce-only sanity
    if body.reduce_only:
        pos = await db.positions.find_one({"user_id": user["_id"], "symbol": body.symbol, "status": "open"})
        if not pos:
            raise HTTPException(status_code=400, detail={"rule": "REDUCE_ONLY", "message": "No open position to reduce"})
        if (pos["signed_qty"] > 0) == (body.side == "buy"):
            raise HTTPException(status_code=400, detail={"rule": "REDUCE_ONLY", "message": "Reduce-only must be opposite to position side"})


@router.post("/orders")
async def place_order(body: OrderIn, request: Request, user=Depends(get_current_user)):
    coid = body.client_order_id or str(uuid.uuid4())
    body.client_order_id = coid
    if await db.orders.find_one({"user_id": user["_id"], "client_order_id": coid}):
        raise HTTPException(status_code=409, detail="Duplicate client_order_id")
    price = hub.price(body.symbol)
    if price is None:
        tk = await manager.ticker("delta", body.symbol)
        price = tk.get("mark_price") or tk.get("price")
    await _smart_validate(user, body, price)
    await _run_risk_checks(user, body, price)

    # ---- live mode ----
    if body.mode == "live":
        cred = await db.api_credentials.find_one({"user_id": user["_id"], "broker_code": "delta", "status": "active"})
        if not cred:
            raise HTTPException(status_code=400, detail="No active Delta API key in vault. Add one first.")
        if not user.get("mfa_enabled"):
            raise HTTPException(status_code=403, detail="MFA must be enabled for live trading")
        secret = security.decrypt_secret(cred["secret_enc"])
        payload = {"product_symbol": body.symbol, "size": body.qty, "side": body.side,
                   "order_type": "market_order" if body.type == "market" else "limit_order",
                   "client_order_id": coid}
        if body.type != "market" and body.price:
            payload["limit_price"] = str(body.price)
        adapter = brokers.get_adapter("delta")
        code, data = await adapter.place_order(cred["key_id"], secret, payload)
        ok = code == 200 and data.get("success", False)
        d = _new_order(user["_id"], body, status="ACK" if ok else "REJECTED",
                       broker_order_id=(data.get("result") or {}).get("id"),
                       reject_reason=None if ok else str(data.get("error") or data))
        res = await db.orders.insert_one(d)
        await write_audit(user["_id"], "order.live_submit", "order", res.inserted_id,
                          meta={"symbol": body.symbol, "side": body.side, "qty": body.qty, "ok": ok}, ip=_ip(request))
        if not ok:
            raise HTTPException(status_code=400, detail=f"Broker rejected: {data.get('error') or data}")
        return {"order": serialize(await db.orders.find_one({"_id": res.inserted_id}))}

    # ---- paper mode ----
    is_bracket = body.take_profit is not None or body.stop_loss is not None
    gid = str(uuid.uuid4()) if (is_bracket or body.type == "oco") else None
    exit_side = "sell" if body.side == "buy" else "buy"

    if body.type == "oco":
        # entry OCO: a limit + a stop_market, first fill cancels the other
        limit_o = _new_order(user["_id"], body, type="limit", role="oco", group_id=gid,
                             client_order_id=str(uuid.uuid4()))
        stop_o = _new_order(user["_id"], body, type="stop_market", role="oco", group_id=gid,
                            client_order_id=str(uuid.uuid4()))
        await db.orders.insert_many([limit_o, stop_o])
        await write_audit(user["_id"], "order.oco_placed", "order", None,
                          meta={"symbol": body.symbol, "qty": body.qty}, ip=_ip(request))
        return {"order": serialize(await db.orders.find_one({"_id": limit_o["_id"]})),
                "group": gid}

    # entry order (possibly bracket parent)
    entry = _new_order(user["_id"], body, role="entry" if is_bracket else "standalone", group_id=gid)
    res = await db.orders.insert_one(entry)
    entry["_id"] = res.inserted_id

    if is_bracket:
        if body.take_profit:
            tp = _new_order(user["_id"], body, type="limit", side=exit_side, price=body.take_profit,
                            trigger_price=None, reduce_only=True, role="tp", group_id=gid,
                            status="HELD", client_order_id=str(uuid.uuid4()))
            await db.orders.insert_one(tp)
        if body.stop_loss:
            sl = _new_order(user["_id"], body, type="stop_market", side=exit_side, price=None,
                            trigger_price=body.stop_loss, reduce_only=True, role="sl", group_id=gid,
                            status="HELD", client_order_id=str(uuid.uuid4()))
            await db.orders.insert_one(sl)

    # determine immediate fill
    fill_px = None
    if body.type == "market":
        fill_px = price
    elif body.type == "limit" and body.price is not None and engine._limit_marketable(body.side, body.price, price):
        fill_px = body.price

    # post-only: a limit that would cross is rejected (never takes liquidity)
    if body.post_only and body.type == "limit" and fill_px is not None and not is_bracket:
        await db.orders.update_one({"_id": res.inserted_id}, {"$set": {
            "status": "REJECTED", "reject_reason": "post_only would cross the book"}})
        raise HTTPException(status_code=400, detail={"rule": "POST_ONLY",
            "message": "Post-only order would cross the book and take liquidity"})

    if fill_px is not None:
        await engine.fill_order(entry, fill_px)
        await write_audit(user["_id"], "order.paper_filled", "order", res.inserted_id,
                          meta={"symbol": body.symbol, "side": body.side, "qty": body.qty, "price": fill_px}, ip=_ip(request))
    else:
        # IOC / FOK never rest: cancel immediately if not fillable
        if body.tif in ("IOC", "FOK") and not is_bracket:
            await db.orders.update_one({"_id": res.inserted_id}, {"$set": {
                "status": "CANCELLED", "reject_reason": f"{body.tif} not immediately fillable",
                "updated_at": datetime.now(timezone.utc)}})
        else:
            await write_audit(user["_id"], "order.paper_resting", "order", res.inserted_id,
                              meta={"symbol": body.symbol, "type": body.type}, ip=_ip(request))
    return {"order": serialize(await db.orders.find_one({"_id": res.inserted_id})), "group": gid}


@router.patch("/orders/{order_id}")
async def modify_order(order_id: str, body: ModifyIn, request: Request, user=Depends(get_current_user)):
    o = await db.orders.find_one({"_id": _oid(order_id), "user_id": user["_id"]})
    if not o:
        raise HTTPException(status_code=404, detail="Order not found")
    if o["status"] not in ("WORKING", "HELD", "ACK", "PENDING", "PARTIAL"):
        raise HTTPException(status_code=400, detail="Order not modifiable")
    mark = hub.price(o["symbol"])
    if mark is None:  # hub cache cold (e.g. no active WS producer) — fall back to REST ticker
        tk = await delta.get_ticker(o["symbol"])
        mark = tk.get("mark_price") or tk.get("price")
    upd = {"updated_at": datetime.now(timezone.utc)}
    if body.qty is not None:
        if body.qty <= 0:
            raise HTTPException(status_code=400, detail={"rule": "VALIDATION", "message": "Qty must be positive"})
        filled = o.get("filled_qty") or 0.0
        if body.qty < filled:
            raise HTTPException(status_code=400, detail={"rule": "VALIDATION",
                "message": f"Qty cannot be below already-filled {filled}"})
        upd["qty"] = body.qty
    if body.price is not None:
        if mark and (body.price > mark * 3 or body.price < mark / 3):
            raise HTTPException(status_code=400, detail={"rule": "FAT_FINGER", "message": "Modified price >3x from mark"})
        upd["price"] = body.price
    if body.trigger_price is not None:
        if mark and (body.trigger_price > mark * 3 or body.trigger_price < mark / 3):
            raise HTTPException(status_code=400, detail={"rule": "FAT_FINGER", "message": "Modified trigger >3x from mark"})
        upd["trigger_price"] = body.trigger_price
        upd["trail_anchor"] = None
    await db.orders.update_one({"_id": o["_id"]}, {"$set": upd})
    meta = {k: v for k, v in upd.items() if k != "updated_at"}
    await write_audit(user["_id"], "order.modify", "order", o["_id"], meta=meta, ip=_ip(request))
    return {"order": serialize(await db.orders.find_one({"_id": o["_id"]}))}


@router.get("/orders")
async def list_orders(status: str | None = None, user=Depends(get_current_user)):
    q = {"user_id": user["_id"]}
    if status == "open":
        q["status"] = {"$in": OPEN}
    elif status:
        q["status"] = status.upper()
    cur = db.orders.find(q).sort("_id", -1).limit(150)
    return {"orders": [serialize(o) async for o in cur]}


@router.delete("/orders/{order_id}")
async def cancel_order(order_id: str, request: Request, user=Depends(get_current_user)):
    o = await db.orders.find_one({"_id": _oid(order_id), "user_id": user["_id"]})
    if not o:
        raise HTTPException(status_code=404, detail="Order not found")
    if o["status"] not in OPEN:
        raise HTTPException(status_code=400, detail="Order not cancellable")
    upd = {"status": "CANCELLED", "updated_at": datetime.now(timezone.utc)}
    await db.orders.update_one({"_id": o["_id"]}, {"$set": upd})
    if o.get("group_id"):
        await db.orders.update_many(
            {"group_id": o["group_id"], "_id": {"$ne": o["_id"]}, "status": {"$in": OPEN}},
            {"$set": upd})
    await write_audit(user["_id"], "order.cancel", "order", o["_id"], ip=_ip(request))
    return {"ok": True}


@router.post("/orders/cancel-all")
async def cancel_all(request: Request, symbol: str | None = None, user=Depends(get_current_user)):
    q = {"user_id": user["_id"], "status": {"$in": OPEN}}
    if symbol:
        q["symbol"] = symbol
    r = await db.orders.update_many(q, {"$set": {"status": "CANCELLED", "updated_at": datetime.now(timezone.utc)}})
    await write_audit(user["_id"], "order.cancel_all", "order", None, meta={"symbol": symbol}, ip=_ip(request))
    return {"cancelled": r.modified_count}


@router.post("/positions/{symbol}/reverse")
async def reverse_position(symbol: str, request: Request, user=Depends(get_current_user)):
    pos = await db.positions.find_one({"user_id": user["_id"], "symbol": symbol, "status": "open"})
    if not pos:
        raise HTTPException(status_code=404, detail="No open position")
    qty = pos["qty"]
    new_side = "sell" if pos["signed_qty"] > 0 else "buy"
    lev = pos.get("leverage", 1)
    price = hub.price(symbol) or (await manager.ticker("delta", symbol)).get("price")
    # flatten
    flat = _new_order(user["_id"], OrderIn(symbol=symbol, side=new_side, type="market", qty=qty,
                      reduce_only=True, mode="paper"), role="standalone", status="WORKING")
    fr = await db.orders.insert_one(flat); flat["_id"] = fr.inserted_id
    await engine.fill_order(flat, price)
    # open opposite
    opp = _new_order(user["_id"], OrderIn(symbol=symbol, side=new_side, type="market", qty=qty,
                     leverage=lev, mode="paper"), role="standalone", status="WORKING")
    orr = await db.orders.insert_one(opp); opp["_id"] = orr.inserted_id
    await engine.fill_order(opp, price)
    await write_audit(user["_id"], "position.reverse", "position", pos["_id"],
                      meta={"symbol": symbol, "new_side": new_side, "qty": qty}, ip=_ip(request))
    return {"ok": True, "new_side": new_side, "qty": qty}


@router.post("/positions/{symbol}/close")
async def close_position(symbol: str, request: Request, fraction: float = 1.0, user=Depends(get_current_user)):
    pos = await db.positions.find_one({"user_id": user["_id"], "symbol": symbol, "status": "open"})
    if not pos:
        raise HTTPException(status_code=404, detail="No open position")
    fraction = max(0.01, min(1.0, fraction))
    qty = round(pos["qty"] * fraction, 8)
    price = hub.price(symbol) or (await manager.ticker("delta", symbol)).get("price")
    o = _new_order(user["_id"], OrderIn(symbol=symbol, side="sell" if pos["signed_qty"] > 0 else "buy",
                   type="market", qty=qty, reduce_only=True, mode="paper"),
                   role="standalone", status="WORKING")
    res = await db.orders.insert_one(o)
    o["_id"] = res.inserted_id
    await engine.fill_order(o, price)
    await write_audit(user["_id"], "position.close", "position", pos["_id"],
                      meta={"symbol": symbol, "fraction": fraction}, ip=_ip(request))
    return {"ok": True, "closed_qty": qty}


@router.get("/positions")
async def positions(user=Depends(get_current_user)):
    cur = db.positions.find({"user_id": user["_id"], "status": "open"})
    out = []
    async for p in cur:
        s = serialize(p)
        mark = hub.price(p["symbol"]) or (await delta.get_ticker(p["symbol"])).get("price")
        s["mark_price"] = mark
        s["unrealized_pnl"] = round((mark - p["avg_entry"]) * p["signed_qty"], 2)
        s["notional"] = round(abs(p["signed_qty"]) * mark, 2)
        out.append(s)
    return {"positions": out}


@router.get("/account")
async def account(user=Depends(get_current_user)):
    bal = await db.balances.find_one({"user_id": user["_id"], "asset": "USD"})
    open_pos = await db.positions.count_documents({"user_id": user["_id"], "status": "open"})
    realized, fees = 0.0, 0.0
    async for a in db.fills.aggregate([{"$match": {"user_id": user["_id"]}},
                                       {"$group": {"_id": None, "pnl": {"$sum": "$realized_pnl"},
                                                   "fees": {"$sum": "$fee"}}}]):
        realized = a.get("pnl", 0) or 0
        fees = a.get("fees", 0) or 0
    return {"balance": serialize(bal), "open_positions": open_pos,
            "realized_pnl": round(realized, 2), "total_fees": round(fees, 2)}
