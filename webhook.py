"""Phase 3 (HTTP path): FastAPI endpoint that Composio POSTs Gmail trigger events to.

    uvicorn webhook:app --port 8000
    ngrok http 8000            # then set the forwarding URL as the webhook in Composio

Most demos should prefer poll_inbox.py (no ngrok). This exists to match the
documented HTTP-POST delivery path. Both routes call the same process_receipt.
"""
import config  # noqa: F401  (loads .env + utf-8 stdout)
from fastapi import FastAPI, Request

from agent import process_receipt

GMAIL_TRIGGER = "GMAIL_NEW_GMAIL_MESSAGE"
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


@app.get("/")
def health():
    return {"status": "expense-agent webhook up"}


@app.post("/webhook")
async def webhook(request: Request):
    body = await request.json()
    slug = _find(body, "trigger_slug") or _find(body, "triggerSlug") or ""
    if GMAIL_TRIGGER not in str(slug):
        return {"ok": True, "skipped": f"unhandled slug: {slug}"}

    text = _find(body, "message_text") or ""
    subject = _find(body, "subject") or "(no subject)"
    if not str(text).strip():
        return {"ok": True, "skipped": "empty message body"}

    result = process_receipt(str(text), source="gmail_trigger", case=str(subject))
    return {"ok": True, "decision": result["decision"], "tools": result["tools_called"]}
