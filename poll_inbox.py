"""Phase 3 (recommended): autonomous inbox poller — no ngrok, no realtime, no 15-min wait.

Uses the Composio GMAIL_FETCH_EMAILS tool to watch the inbox. On startup it seeds the
set of existing message IDs (so it ignores your backlog), then every few seconds it
checks for NEW mail and runs any receipt-looking message straight through the pipeline
with no human in the loop. Each run appends a line to logs/execution_trace.jsonl with
source="gmail_poll".

    python poll_inbox.py        # leave running, then send a receipt email

Why this instead of composio.triggers.subscribe(): on this account the realtime
credentials endpoint returns 401 (realtime delivery isn't enabled for the key), and
the managed Gmail trigger only delivers via an HTTP webhook (see webhook.py + ngrok).
Polling the Gmail tool ourselves is the most demo-robust autonomous path.
"""
import json
import os
import re
import time
from pathlib import Path
from datetime import datetime, timezone

import config  # loads .env + utf-8 stdout
from composio_session import GMAIL_FETCH, execute
from agent import process_receipt

SEEN_PATH = "logs/seen_ids.json"
FAILED_RECEIPTS_PATH = "logs/failed_receipts.jsonl"
POLL_SECONDS = 15
# Cheap pre-filter so we don't run non-receipts (security alerts, newsletters) through Gemini.
_RECEIPT_KEYWORD = re.compile(
    r"\b(?:receipt|invoice|order|payment|total|amount|charged|billing)\b",
    re.IGNORECASE,
)
_CURRENCY_AMOUNT = re.compile(r"\$\s?\d")


def _fetch_recent(max_results: int = 25) -> list[dict]:
    r = execute(GMAIL_FETCH, {"max_results": max_results, "verbose": True,
                              "query": "in:inbox newer_than:1d"})
    if not r.get("successful"):
        print("  (gmail fetch error:", r.get("error"), ")")
        return []
    return (r.get("data") or {}).get("messages") or []


def _looks_like_receipt(m: dict) -> bool:
    blob = f"{m.get('subject', '')} {m.get('messageText', '')}"
    return bool(_RECEIPT_KEYWORD.search(blob) and _CURRENCY_AMOUNT.search(blob))


def _record_failed_receipt(path: str | os.PathLike, message: dict, error: Exception) -> None:
    """Append one failed receipt record for later manual replay."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "messageId": message.get("messageId"),
        "subject": message.get("subject", "(no subject)"),
        # Kept so the receipt can be re-run with run_manual.py (logs/ is gitignored).
        "messageText": message.get("messageText", ""),
        "error": str(error),
    }
    with destination.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _load_seen() -> set:
    if os.path.exists(SEEN_PATH):
        with open(SEEN_PATH, encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def _save_seen(seen: set) -> None:
    with open(SEEN_PATH, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f)


def main() -> None:
    config.validate()
    seen = _load_seen()
    if not seen:
        for m in _fetch_recent():
            seen.add(m["messageId"])
        _save_seen(seen)
        print(f"Seeded {len(seen)} existing inbox messages (ignored as backlog).")

    print(f"Polling inbox every {POLL_SECONDS}s — send a receipt email now. (Ctrl+C to stop)")
    while True:
        for m in _fetch_recent():
            mid = m["messageId"]
            if mid in seen:
                continue
            seen.add(mid)
            _save_seen(seen)
            subject = m.get("subject", "(no subject)")
            if not _looks_like_receipt(m):
                print(f"  · skip non-receipt: {subject!r}")
                continue
            print(f"\n📨 New receipt email: {subject!r} from {m.get('sender')}")
            try:
                res = process_receipt(m.get("messageText", ""), source="gmail_poll", case=subject)
                print(f"  -> {res['decision']} via {' -> '.join(res['tools_called'])}")
            except Exception as e:  # keep the loop alive across a bad email
                print("  pipeline error:", e)
                _record_failed_receipt(FAILED_RECEIPTS_PATH, m, e)
                print(
                    f"  recorded in {FAILED_RECEIPTS_PATH}; "
                    "re-run the message with run_manual.py"
                )
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
