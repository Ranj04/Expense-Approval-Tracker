"""Phase 3 (HTTP path): FastAPI endpoint that Composio POSTs Gmail trigger events to.

    uvicorn webhook:app --port 8000
    ngrok http 8000            # then set the forwarding URL as the webhook in Composio

Most demos should prefer poll_inbox.py (no ngrok). This exists to match the
documented HTTP-POST delivery path. Both routes call the same process_receipt.

Every POST must carry a valid Composio webhook signature (webhook-id,
webhook-timestamp, webhook-signature headers, HMAC-SHA256 with
COMPOSIO_WEBHOOK_SECRET). Without that secret configured the endpoint rejects every
request with 503 (fails closed). Accepted receipts are processed in the background.
"""
import base64
from collections import OrderedDict
import hashlib
import hmac
import json
import logging
import threading
import time

import config  # loads .env + utf-8 stdout
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

from agent import process_receipt

GMAIL_TRIGGER = "GMAIL_NEW_GMAIL_MESSAGE"
MAX_BODY_BYTES = 256 * 1024
MAX_DELIVERY_IDS = 1000
_delivery_ids: OrderedDict[str, None] = OrderedDict()
_delivery_ids_lock = threading.Lock()
_logger = logging.getLogger(__name__)
app = FastAPI()


def _find(obj, key):
    """Depth-first search for the first value of `key` in a nested dict/list payload."""
    if isinstance(obj, dict):
        if key in obj and obj[key] not in (None, ""):
            return obj[key]
        for v in obj.values():
            found = _find(v, key)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find(v, key)
            if found is not None:
                return found
    return None


def _verify_signature(request: Request, raw_body: bytes, secret: str) -> str:
    """Verify a Composio webhook signature and return its delivery id."""
    webhook_id = request.headers.get("webhook-id")
    timestamp = request.headers.get("webhook-timestamp")
    signatures = request.headers.get("webhook-signature")
    if not webhook_id or not timestamp or not signatures:
        raise HTTPException(status_code=401, detail="invalid webhook signature")

    try:
        timestamp_value = int(timestamp)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="invalid webhook signature") from exc
    if abs(int(time.time()) - timestamp_value) > 300:
        raise HTTPException(status_code=401, detail="invalid webhook signature")

    try:
        raw_body_str = raw_body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="request body must be UTF-8") from exc

    signed = f"{webhook_id}.{timestamp}.{raw_body_str}"
    digest = hmac.new(
        secret.encode("utf-8"), signed.encode("utf-8"), hashlib.sha256
    ).digest()
    expected = base64.b64encode(digest).decode("ascii")
    if not any(
        entry.startswith("v1,")
        and hmac.compare_digest(entry[3:], expected)
        for entry in signatures.split()
    ):
        raise HTTPException(status_code=401, detail="invalid webhook signature")
    return webhook_id


def _is_duplicate(webhook_id: str) -> bool:
    """Atomically remember a bounded set of verified delivery ids."""
    with _delivery_ids_lock:
        if webhook_id in _delivery_ids:
            return True
        _delivery_ids[webhook_id] = None
        if len(_delivery_ids) > MAX_DELIVERY_IDS:
            _delivery_ids.popitem(last=False)
        return False


def _process_receipt_background(text: str, subject: str) -> None:
    try:
        process_receipt(text, source="gmail_trigger", case=subject)
    except Exception:
        _logger.exception("Webhook receipt processing failed")


@app.get("/")
def health():
    return {"status": "expense-agent webhook up"}


@app.post("/webhook")
async def webhook(request: Request, background_tasks: BackgroundTasks):
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail="request body too large")
        except ValueError:
            pass

    # Read the body in chunks and stop at the cap, so a chunked request with no
    # Content-Length can't make us buffer an unbounded body before the check.
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="request body too large")
        chunks.append(chunk)
    raw_body = b"".join(chunks)

    secret = config.optional("COMPOSIO_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(status_code=503, detail="webhook secret not configured")
    webhook_id = _verify_signature(request, raw_body, secret)

    try:
        body = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc

    if _is_duplicate(webhook_id):
        return {"ok": True, "skipped": "duplicate delivery"}

    slug = _find(body, "trigger_slug") or _find(body, "triggerSlug") or ""
    if GMAIL_TRIGGER not in str(slug):
        return {"ok": True, "skipped": f"unhandled slug: {slug}"}

    text = _find(body, "message_text") or ""
    subject = _find(body, "subject") or "(no subject)"
    if not str(text).strip():
        return {"ok": True, "skipped": "empty message body"}

    background_tasks.add_task(_process_receipt_background, str(text), str(subject))
    return {"ok": True, "queued": True}
