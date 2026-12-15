import pytest

import agent
import policy
from composio_session import SHEETS_APPEND, TELEGRAM_SEND


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SHEET_ID", "sheet-123")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")


def test_record_row_uses_raw_input():
    slug, args = agent._build_call("record_expense_row", {
        "date": "2026-06-03", "vendor": "=IMPORTXML(\"http://x\",\"//a\")", "amount": 12.03,
        "category": "Meals", "decision": policy.AUTO_APPROVED, "justification": "ok",
    })
    assert slug == SHEETS_APPEND
    assert args["valueInputOption"] == "RAW"
    assert args["spreadsheetId"] == "sheet-123"
    assert args["values"][0][1].startswith("=IMPORTXML")


def test_notify_maps_to_telegram():
    slug, args = agent._build_call("notify_finance_flag", {"message": "too big"})
    assert slug == TELEGRAM_SEND
    assert args["chat_id"] == "42"
    assert "Flag Finance" in args["text"] and "too big" in args["text"]


def test_unknown_tool_raises():
    with pytest.raises(ValueError):
        agent._build_call("delete_everything", {})
