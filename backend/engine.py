"""Order execution engine (paper): fills, position/P&L settlement, and the
background monitor that triggers Stop, Stop-Limit, Trailing, Bracket (SL/TP)
and OCO orders against the live market price from the hub.
"""
import asyncio
import logging
import uuid
from datetime import datetime, timezone

from bson import ObjectId

import delta
from db import db
from audit import write_audit
from market_hub import hub

logger = logging.getLogger("quantdesk.engine")

OPEN_STATES = ["PENDING", "ACK", "PARTIAL", "WORKING", "HELD"]
LOOP_INTERVAL = 0.6
FEE_RATE = 0.0005


async def _settle(user_id, symbol, side, qty, price, leverage=1):
    """Update position + realized P&L; returns realized pnl for this fill."""
    now = datetime.now(timezone.utc)
    signed = qty if side == "buy" else -qty
    pos = await db.positions.find_one({"user_id": user_id, "symbol": symbol, "status": "open"})
    realized = 0.0
    if not pos:
        await db.positions.insert_one({
            "user_id": user_id, "symbol": symbol,
            "side": "long" if signed > 0 else "short", "qty": abs(signed),
            "signed_qty": signed, "avg_entry": price, "leverage": leverage,
            "realized_pnl": 0.0, "status": "open", "opened_at": now, "updated_at": now})
    else:
        cur = pos["signed_qty"]
        new_signed = cur + signed
        if cur != 0 and (cur > 0) != (signed > 0):
            closing = min(abs(signed), abs(cur))
            direction = 1 if cur > 0 else -1
            realized = (price - pos["avg_entry"]) * closing * direction
        if abs(new_signed) < 1e-12:
            await db.positions.update_one({"_id": pos["_id"]}, {"$set": {
                "status": "closed", "qty": 0, "signed_qty": 0,
                "realized_pnl": pos["realized_pnl"] + realized, "closed_at": now, "updated_at": now}})
        else:
            if (cur >= 0) == (signed >= 0):
                avg = (pos["avg_entry"] * abs(cur) + price * abs(signed)) / abs(new_signed)
            else:
                avg = pos["avg_entry"]
            await db.positions.update_one({"_id": pos["_id"]}, {"$set": {
                "signed_qty": new_signed, "qty": abs(new_signed),
                "side": "long" if new_signed > 0 else "short", "avg_entry": avg,
                "realized_pnl": pos["realized_pnl"] + realized, "updated_at": now}})
    return realized


async def fill_order(order, price):
    now = datetime.now(timezone.utc)
    # atomic claim: only one filler may transition this order to FILLED
    claim = await db.orders.update_one(
        {"_id": order["_id"], "status": {"$in": ["WORKING", "HELD", "PENDING", "ACK", "PARTIAL"]}},
        {"$set": {"status": "FILLED", "filled_qty": order["qty"],
                  "avg_fill_price": price, "updated_at": now}})
    if claim.modified_count == 0:
        return 0.0  # already handled by another path
    realized = await _settle(order["user_id"], order["symbol"], order["side"],
                             order["qty"], price, order.get("leverage", 1))
    fee = order["qty"] * price * FEE_RATE
    await db.fills.insert_one({
        "user_id": order["user_id"], "order_id": order["_id"], "symbol": order["symbol"],
        "exec_id": str(uuid.uuid4()), "qty": order["qty"], "price": price,
        "fee": fee, "side": order["side"], "realized_pnl": realized, "ts": now})
    await db.balances.update_one({"user_id": order["user_id"], "asset": "USD"},
                                 {"$inc": {"available": realized - fee}})
    order["status"] = "FILLED"
    await _handle_group(order)
    await _maybe_auto_sl(order, price)
    return realized


async def _handle_group(order):
    gid = order.get("group_id")
    if not gid:
        return
    if order.get("role") == "entry":
        # activate protective children
        await db.orders.update_many(
            {"group_id": gid, "role": {"$in": ["tp", "sl"]}, "status": "HELD"},
            {"$set": {"status": "WORKING", "updated_at": datetime.now(timezone.utc)}})
    else:
        # exit / OCO leg filled -> cancel the linked siblings
        await db.orders.update_many(
            {"group_id": gid, "_id": {"$ne": order["_id"]}, "status": {"$in": ["WORKING", "HELD"]}},
            {"$set": {"status": "CANCELLED", "updated_at": datetime.now(timezone.utc),
                      "reject_reason": "OCO sibling filled"}})


async def _maybe_auto_sl(order, price):
    if order.get("reduce_only") or order.get("role") in ("tp", "sl"):
        return
    risk = await db.risk_profiles.find_one({"user_id": order["user_id"]}, sort=[("version", -1)])
    if not risk or not risk.get("auto_sl"):
        return
    pct = float(risk.get("auto_sl_pct", 1.0)) / 100.0
    exit_side = "sell" if order["side"] == "buy" else "buy"
    trig = price * (1 - pct) if order["side"] == "buy" else price * (1 + pct)
    await db.orders.insert_one({
        "user_id": order["user_id"], "symbol": order["symbol"], "side": exit_side,
        "type": "stop_market", "qty": order["qty"], "price": None, "trigger_price": round(trig, 6),
        "trail_offset": None, "trail_anchor": None, "leverage": order.get("leverage", 1),
        "reduce_only": True, "role": "sl", "group_id": None, "mode": "paper",
        "client_order_id": str(uuid.uuid4()), "status": "WORKING", "auto": True,
        "filled_qty": 0.0, "avg_fill_price": None,
        "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc)})


def _limit_marketable(side, limit, price):
    return (side == "buy" and price <= limit) or (side == "sell" and price >= limit)


def _stop_triggered(side, trigger, price):
    # buy stop triggers when price rises to trigger; sell stop when price falls to trigger
    return (side == "buy" and price >= trigger) or (side == "sell" and price <= trigger)


async def evaluate_symbol(symbol, price):
    orders = await db.orders.find(
        {"symbol": symbol, "status": "WORKING", "mode": "paper"}).to_list(500)
    for o in orders:
        cur = await db.orders.find_one({"_id": o["_id"]})
        if not cur or cur["status"] != "WORKING":
            continue
        o = cur
        t = o["type"]
        try:
            if t == "limit":
                if o.get("price") and _limit_marketable(o["side"], o["price"], price):
                    await fill_order(o, o["price"])
            elif t == "stop_market":
                if o.get("trigger_price") and _stop_triggered(o["side"], o["trigger_price"], price):
                    await fill_order(o, price)
            elif t == "stop_limit":
                if o.get("trigger_price") and _stop_triggered(o["side"], o["trigger_price"], price):
                    await db.orders.update_one({"_id": o["_id"]}, {"$set": {
                        "type": "limit", "updated_at": datetime.now(timezone.utc)}})
            elif t == "trailing_stop":
                off = o.get("trail_offset") or 0
                anchor = o.get("trail_anchor")
                if o["side"] == "sell":  # protect long
                    anchor = price if anchor is None else max(anchor, price)
                    triggered = price <= anchor - off
                else:  # protect short
                    anchor = price if anchor is None else min(anchor, price)
                    triggered = price >= anchor + off
                await db.orders.update_one({"_id": o["_id"]}, {"$set": {"trail_anchor": anchor}})
                if triggered:
                    o["trail_anchor"] = anchor
                    await fill_order(o, price)
        except Exception as e:
            logger.debug("evaluate order %s error %s", o.get("_id"), e)


async def run_engine():
    logger.info("order engine started")
    while True:
        try:
            symbols = await db.orders.distinct("symbol", {"status": "WORKING", "mode": "paper"})
            for sym in symbols:
                price = hub.price(sym)
                if price is None:
                    tk = await delta.get_ticker(sym)
                    price = tk.get("mark_price") or tk.get("price")
                if price:
                    await evaluate_symbol(sym, price)
        except Exception as e:
            logger.debug("engine loop error %s", e)
        await asyncio.sleep(LOOP_INTERVAL)
