"""Phase 0 smoke test: one real action per connected app.

Run:  python verify_connections.py

Passes when it prints a fetched Gmail subject, appends a row to the Sheet,
and sends a Telegram message — proving all three Composio connections work.
"""
import time

import config
from composio_session import (
    GMAIL_FETCH,
    SHEETS_APPEND,
    TELEGRAM_SEND,
    execute,
)


def _data(result: dict) -> dict:
    """Composio execute() returns {successful, error, data}. Surface failures loudly."""
    if not result.get("successful", False):
        raise RuntimeError(f"Composio call failed: {result.get('error')}")
    return result.get("data") or {}


def check_gmail() -> None:
    print("→ Gmail: fetching latest message...")
    data = _data(execute(GMAIL_FETCH, {"max_results": 1, "verbose": True}))
    messages = data.get("messages") or []
    if not messages:
        print("  (no messages returned — inbox empty or filtered, but the call succeeded)")
        return
    subject = messages[0].get("subject") or "(no subject)"
    print(f"  ✅ Latest email subject: {subject!r}")


def check_sheets() -> None:
    print("→ Google Sheets: appending smoke-test row...")
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    _data(
        execute(
            SHEETS_APPEND,
            {
                "spreadsheetId": config.SHEET_ID,
                "range": "Sheet1!A1",
                "valueInputOption": "RAW",
                "values": [["smoke test", ts]],
            },
        )
    )
    print(f"  ✅ Appended row: ['smoke test', '{ts}']")


def check_telegram() -> None:
    print("→ Telegram: sending smoke-test message...")
    _data(
        execute(
            TELEGRAM_SEND,
            {
                "chat_id": config.TELEGRAM_CHAT_ID,
                "text": "Composio smoke test ✅",
            },
        )
    )
    print("  ✅ Sent 'Composio smoke test ✅'")


if __name__ == "__main__":
    # Gemini isn't used here, so don't require its key.
    config.validate(("COMPOSIO_API_KEY", "USER_ID", "SHEET_ID", "TELEGRAM_CHAT_ID"))
    print(f"Running smoke test as user_id={config.USER_ID}\n")
    check_gmail()
    check_sheets()
    check_telegram()
    print("\nAll three connections exercised. Confirm the Sheet row and Telegram message visually.")
