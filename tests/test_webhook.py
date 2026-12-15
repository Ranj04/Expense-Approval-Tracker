import base64
import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

import webhook


SECRET = "test-webhook-secret"


def _payload(slug=webhook.GMAIL_TRIGGER):
    return {
        "event": {
            "trigger_slug": slug,
            "data": {
                "subject": "Coffee receipt",
                "message_text": "Coffee total: $12.03",
            },
        }
    }


def _signed_headers(raw_body, webhook_id="delivery-1", timestamp=None, secret=SECRET):
    timestamp = str(int(time.time()) if timestamp is None else timestamp)
    signed = f"{webhook_id}.{timestamp}.{raw_body.decode('utf-8')}"
    signature = base64.b64encode(
        hmac.new(secret.encode(), signed.encode(), hashlib.sha256).digest()
    ).decode()
    return {
        "webhook-id": webhook_id,
        "webhook-timestamp": timestamp,
        "webhook-signature": f"v1,{signature}",
        "content-type": "application/json",
    }


@pytest.fixture(autouse=True)
def _reset_webhook_state(monkeypatch):
    monkeypatch.setenv("COMPOSIO_WEBHOOK_SECRET", SECRET)
    with webhook._delivery_ids_lock:
        webhook._delivery_ids.clear()


@pytest.fixture
def client_and_calls(monkeypatch):
    calls = []

    def fake_process_receipt(text, source, case):
        calls.append({"text": text, "source": source, "case": case})
        return {"decision": "APPROVED", "tools_called": []}

    monkeypatch.setattr(webhook, "process_receipt", fake_process_receipt)
    with TestClient(webhook.app) as client:
        yield client, calls


def _post(client, payload, webhook_id="delivery-1"):
    raw = json.dumps(payload).encode()
    return client.post(
        "/webhook",
        content=raw,
        headers=_signed_headers(raw, webhook_id=webhook_id),
    )


def test_valid_signature_queues_receipt(client_and_calls):
    client, calls = client_and_calls

    response = _post(client, _payload())

    assert response.status_code == 200
    assert response.json() == {"ok": True, "queued": True}
    assert calls == [
        {
            "text": "Coffee total: $12.03",
            "source": "gmail_trigger",
            "case": "Coffee receipt",
        }
    ]


def test_wrong_signature_is_rejected(client_and_calls):
    client, calls = client_and_calls
    raw = json.dumps(_payload()).encode()
    headers = _signed_headers(raw)
    headers["webhook-signature"] = "v1,definitely-wrong"

    response = client.post("/webhook", content=raw, headers=headers)

    assert response.status_code == 401
    assert calls == []


def test_missing_signature_headers_are_rejected(client_and_calls):
    client, calls = client_and_calls

    response = client.post("/webhook", json=_payload())

    assert response.status_code == 401
    assert calls == []


def test_stale_timestamp_is_rejected(client_and_calls):
    client, calls = client_and_calls
    raw = json.dumps(_payload()).encode()
    stale = int(time.time()) - 301

    response = client.post(
        "/webhook", content=raw, headers=_signed_headers(raw, timestamp=stale)
    )

    assert response.status_code == 401
    assert calls == []


def test_unset_secret_fails_closed(client_and_calls, monkeypatch):
    client, calls = client_and_calls
    monkeypatch.delenv("COMPOSIO_WEBHOOK_SECRET", raising=False)

    response = client.post("/webhook", json=_payload())

    assert response.status_code == 503
    assert response.json() == {"detail": "webhook secret not configured"}
    assert calls == []


def test_oversized_body_is_rejected(client_and_calls):
    client, calls = client_and_calls
    raw = b"x" * (webhook.MAX_BODY_BYTES + 1)

    response = client.post("/webhook", content=raw)

    assert response.status_code == 413
    assert calls == []


def test_invalid_json_with_valid_signature_is_rejected(client_and_calls):
    client, calls = client_and_calls
    raw = b"not-json"

    response = client.post("/webhook", content=raw, headers=_signed_headers(raw))

    assert response.status_code == 400
    assert calls == []


def test_duplicate_webhook_id_is_processed_once(client_and_calls):
    client, calls = client_and_calls

    first = _post(client, _payload(), webhook_id="same-delivery")
    second = _post(client, _payload(), webhook_id="same-delivery")

    assert first.json() == {"ok": True, "queued": True}
    assert second.json() == {"ok": True, "skipped": "duplicate delivery"}
    assert len(calls) == 1


def test_non_gmail_trigger_is_skipped(client_and_calls):
    client, calls = client_and_calls

    response = _post(client, _payload("SLACK_NEW_MESSAGE"))

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "skipped": "unhandled slug: SLACK_NEW_MESSAGE",
    }
    assert calls == []


def test_second_signature_entry_may_match(client_and_calls):
    client, calls = client_and_calls
    raw = json.dumps(_payload()).encode()
    headers = _signed_headers(raw)
    headers["webhook-signature"] = f"v1,bad {headers['webhook-signature']}"

    response = client.post("/webhook", content=raw, headers=headers)

    assert response.status_code == 200
    assert response.json() == {"ok": True, "queued": True}
    assert len(calls) == 1


def test_find_searches_nested_dicts_and_lists():
    payload = {"outer": [{"ignored": 1}, {"inner": {"wanted": "value"}}]}

    assert webhook._find(payload, "wanted") == "value"
    assert webhook._find(payload, "missing") is None


def test_oversized_chunked_body_without_length_is_rejected(client_and_calls):
    client, calls = client_and_calls

    def chunks():
        for _ in range(5):
            yield b"x" * (webhook.MAX_BODY_BYTES // 4)

    response = client.post("/webhook", content=chunks())

    assert response.status_code == 413
    assert calls == []
