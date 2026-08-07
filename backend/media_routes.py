import uuid
from datetime import datetime, timezone
from bson import ObjectId
from fastapi import APIRouter, UploadFile, File, HTTPException, Depends, Response

import storage
from db import db
from deps import get_current_user, serialize
from audit import write_audit


def _oid(v):
    try:
        return ObjectId(v)
    except Exception:
        raise HTTPException(status_code=404, detail="Not found")

router = APIRouter(prefix="/api/media", tags=["media"])

MIME = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif",
    "webp": "image/webp", "pdf": "application/pdf", "csv": "text/csv", "txt": "text/plain",
    "mp4": "video/mp4", "webm": "video/webm",
}
ALLOWED = set(MIME.keys())
MAX_BYTES = 20 * 1024 * 1024


@router.post("/upload")
async def upload(file: UploadFile = File(...), user=Depends(get_current_user)):
    ext = (file.filename.rsplit(".", 1)[-1] if "." in file.filename else "bin").lower()
    if ext not in ALLOWED:
        raise HTTPException(status_code=400, detail=f"Unsupported type .{ext}. Allowed: {', '.join(sorted(ALLOWED))}")
    data = await file.read()
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 20MB limit")
    content_type = file.content_type or MIME.get(ext, "application/octet-stream")
    path = f"{storage.APP_NAME}/uploads/{user['_id']}/{uuid.uuid4()}.{ext}"
    try:
        result = await storage.put_object(path, data, content_type)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Storage upload failed: {e}")
    doc = {
        "user_id": user["_id"], "storage_path": result["path"],
        "original_filename": file.filename, "content_type": content_type,
        "size": result.get("size", len(data)), "is_deleted": False,
        "created_at": datetime.now(timezone.utc),
    }
    res = await db.files.insert_one(doc)
    doc["_id"] = res.inserted_id
    await write_audit(user["_id"], "media.upload", "file", res.inserted_id,
                      meta={"name": file.filename, "size": doc["size"]})
    return {"file": serialize(doc)}


@router.get("")
async def list_media(user=Depends(get_current_user)):
    cur = db.files.find({"user_id": user["_id"], "is_deleted": False}).sort("_id", -1).limit(200)
    return {"files": [serialize(f) async for f in cur]}


@router.get("/files/{file_id}")
async def download(file_id: str, user=Depends(get_current_user)):
    rec = await db.files.find_one({"_id": _oid(file_id), "user_id": user["_id"], "is_deleted": False})
    if not rec:
        raise HTTPException(status_code=404, detail="File not found")
    try:
        data, ct = await storage.get_object(rec["storage_path"])
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Storage read failed: {e}")
    return Response(content=data, media_type=rec.get("content_type", ct),
                    headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/{file_id}")
async def soft_delete(file_id: str, user=Depends(get_current_user)):
    rec = await db.files.find_one({"_id": _oid(file_id), "user_id": user["_id"]})
    if not rec:
        raise HTTPException(status_code=404, detail="File not found")
    await db.files.update_one({"_id": rec["_id"]}, {"$set": {"is_deleted": True}})
    await write_audit(user["_id"], "media.delete", "file", rec["_id"])
    return {"ok": True}
