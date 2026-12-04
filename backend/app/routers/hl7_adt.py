"""HL7 v2 ADT ingestion route (NFR-4.5.2; parsing and writes in app/integrations/hl7_adt.py).

    POST /ops/hl7/adt   {"messages": ["MSH|^~\\&|...", ...]} (1 to 100 messages, each up to 64 KB), or {"message": "..."}
                        -> {"acks": [{control_id, event, code (AA or AE), text, outcome, ack}], "accepted", "errors"}

Who may call it: the machine token (OPS_TOKEN, as for the other /ops routes) or a signed-in real admin. Demo accounts
and every other role are refused. Off (503) unless HL7_ADT_ENABLED=true. The body is checked here, not by a pydantic
model, so a 400 never echoes message text (which holds patient data) back to the caller.
"""
import hmac
import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request

import app.data.models_hl7  # noqa: F401  (creates hl7_adt_messages at init_db)
from app.integrations import hl7_adt
from app.services.auth import OPS_USER, is_demo_login, require_role, settings
from app.services.rate_limit import client_ip, limiter

router = APIRouter(tags=["integrations"])

MAX_BATCH = 100
MAX_BODY_BYTES = 8 * 1024 * 1024   # 100 messages of 64 KB, JSON-escaped, fit
_admin_only = require_role(["admin"])


async def require_ops_or_admin(authorization: str = Header(None)) -> dict:
    """503 while ingestion is off; the ops token, else a real admin's session (401 or 403 otherwise)."""
    if not hl7_adt.ingestion_enabled():
        raise HTTPException(503, "HL7 ADT ingestion is off: HL7_ADT_ENABLED is not set")
    scheme, _, given = (authorization or "").partition(" ")
    expected = settings.ops_token
    if expected and scheme == "Bearer" and hmac.compare_digest(given.encode(), expected.encode()):
        return dict(OPS_USER)
    user = await _admin_only(authorization)
    if is_demo_login(user["username"]):
        raise HTTPException(403, "Demo accounts cannot ingest HL7 messages")
    return user


def _messages(raw: bytes) -> list[str]:
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(413, "Request body too large")
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "Body must be JSON: {\"messages\": [...]} or {\"message\": \"...\"}") from None
    if isinstance(body, dict) and isinstance(body.get("message"), str) and "messages" not in body:
        messages = [body["message"]]
    elif isinstance(body, dict) and isinstance(body.get("messages"), list):
        messages = body["messages"]
    else:
        raise HTTPException(400, "Body must be JSON: {\"messages\": [...]} or {\"message\": \"...\"}")
    if not 1 <= len(messages) <= MAX_BATCH:
        raise HTTPException(400, f"Send 1 to {MAX_BATCH} messages per request")
    if not all(isinstance(m, str) for m in messages):
        raise HTTPException(400, "Each message must be a string")
    return messages


@router.post("/ops/hl7/adt")
@limiter.limit("30/minute")
async def ingest_adt(request: Request, user=Depends(require_ops_or_admin)):
    """One ACK per message, in order. AA: stored, stale, a duplicate, or an unknown MRN left out; AE: nothing written."""
    if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:   # refused before the body is read
        raise HTTPException(413, "Request body too large")
    messages = _messages(await request.body())
    results = await hl7_adt.ingest_many(messages, user, ip=client_ip(request))
    errors = sum(r.code != "AA" for r in results)
    return {"acks": [r.as_dict() for r in results], "accepted": len(results) - errors, "errors": errors}
