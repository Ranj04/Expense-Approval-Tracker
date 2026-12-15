import json
from pathlib import Path

import pytest

import poll_inbox


@pytest.mark.parametrize(
    ("subject", "fixture_name"),
    [
        ("Your Blue Bottle Coffee receipt", "coffee.txt"),
        ("Figma payment receipt", "software.txt"),
        ("Your Apple Store order confirmation", "laptop.txt"),
    ],
)
def test_fixture_style_messages_look_like_receipts(subject, fixture_name):
    fixture_path = Path(__file__).parents[1] / "fixtures" / fixture_name
    message = {"subject": subject, "messageText": fixture_path.read_text(encoding="utf-8")}

    assert poll_inbox._looks_like_receipt(message)


@pytest.mark.parametrize(
    "message",
    [
        {
            "subject": "Security alert",
            "messageText": "A new device signed in to your account.",
        },
        {
            "subject": "The monthly billing newsletter",
            "messageText": "Product news and tips from our team.",
        },
        {
            "subject": "A dollar sign is not enough",
            "messageText": "Save $ when you subscribe to our newsletter.",
        },
    ],
)
def test_non_receipts_without_currency_amount_are_rejected(message):
    assert not poll_inbox._looks_like_receipt(message)


def test_fetch_recent_defaults_to_25(monkeypatch):
    calls = []

    def fake_execute(slug, arguments):
        calls.append((slug, arguments))
        return {"successful": True, "data": {"messages": []}}

    monkeypatch.setattr(poll_inbox, "execute", fake_execute)

    assert poll_inbox._fetch_recent() == []
    assert calls[0][1]["max_results"] == 25


def test_record_failed_receipt_appends_json_line(tmp_path):
    destination = tmp_path / "nested" / "failed_receipts.jsonl"
    message = {"messageId": "message-123", "subject": "Laptop order",
               "messageText": "Order total: $900.00"}

    poll_inbox._record_failed_receipt(destination, message, RuntimeError("Gemini failed"))

    lines = destination.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["timestamp"]
    assert record["messageId"] == "message-123"
    assert record["subject"] == "Laptop order"
    assert record["error"] == "Gemini failed"
    assert record["messageText"] == "Order total: $900.00"
