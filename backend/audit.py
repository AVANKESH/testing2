import hashlib
import json
from datetime import datetime, timezone
from db import db


async def write_audit(actor_id, action, resource_type, resource_id=None,
                      meta=None, ip=None, correlation_id=None):
    """Append-only, hash-chained audit log entry."""
    last = await db.audit_logs.find_one(sort=[("_id", -1)])
    prev_hash = last["entry_hash"] if last else "0" * 64
    ts = datetime.now(timezone.utc)
    body = {
        "actor_id": str(actor_id) if actor_id else None,
        "action": action,
        "resource_type": resource_type,
        "resource_id": str(resource_id) if resource_id else None,
        "meta": meta or {},
        "ip": ip,
        "correlation_id": correlation_id,
        "ts": ts.isoformat(),
    }
    digest = hashlib.sha256((prev_hash + json.dumps(body, sort_keys=True)).encode()).hexdigest()
    doc = {**body, "ts": ts, "prev_hash": prev_hash, "entry_hash": digest}
    await db.audit_logs.insert_one(doc)
    return digest
