import uuid
from datetime import datetime, timezone
from bson import ObjectId
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from db import db
from deps import get_current_user, serialize
from audit import write_audit

router = APIRouter(prefix="/api/journal", tags=["journal"])


def _oid(v):
    try:
        return ObjectId(v)
    except Exception:
        raise HTTPException(status_code=404, detail="Entry not found")


class EntryIn(BaseModel):
    symbol: str = Field(max_length=30)
    direction: str = "long"          # long | short
    notes: str = Field(default="", max_length=4000)
    tags: list[str] = []
    r_multiple: float | None = None
    pnl: float | None = None
    screenshot_ids: list[str] = []


@router.post("")
async def create_entry(body: EntryIn, user=Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    doc = {"user_id": user["_id"], **body.model_dump(), "created_at": now, "updated_at": now}
    res = await db.journal.insert_one(doc)
    doc["_id"] = res.inserted_id
    await write_audit(user["_id"], "journal.create", "journal", res.inserted_id,
                      meta={"symbol": body.symbol, "attachments": len(body.screenshot_ids)})
    return {"entry": serialize(doc)}


@router.get("")
async def list_entries(user=Depends(get_current_user)):
    cur = db.journal.find({"user_id": user["_id"]}).sort("_id", -1).limit(200)
    entries = [serialize(e) async for e in cur]
    wins = [e for e in entries if (e.get("pnl") or 0) > 0]
    losses = [e for e in entries if (e.get("pnl") or 0) < 0]
    n = len(wins) + len(losses)
    stats = {
        "count": len(entries),
        "win_rate": round(len(wins) / n * 100, 1) if n else 0,
        "avg_r": round(sum((e.get("r_multiple") or 0) for e in entries) / len(entries), 2) if entries else 0,
        "net_pnl": round(sum((e.get("pnl") or 0) for e in entries), 2),
    }
    return {"entries": entries, "stats": stats}


@router.delete("/{entry_id}")
async def delete_entry(entry_id: str, user=Depends(get_current_user)):
    rec = await db.journal.find_one({"_id": _oid(entry_id), "user_id": user["_id"]})
    if not rec:
        raise HTTPException(status_code=404, detail="Entry not found")
    await db.journal.delete_one({"_id": rec["_id"]})
    await write_audit(user["_id"], "journal.delete", "journal", rec["_id"])
    return {"ok": True}
