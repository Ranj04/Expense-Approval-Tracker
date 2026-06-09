"""Loads environment config from .env. Imported by everything that needs secrets."""
import os
import sys

from dotenv import load_dotenv

# Windows consoles default to cp1252 and crash on emoji/arrows in our output.
# Force UTF-8 so prints work everywhere. (Imported by every entry script.)
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

load_dotenv()


def _require(key: str) -> str:
    val = os.environ.get(key)
    if not val:
        raise RuntimeError(
            f"Missing required env var {key}. Copy .env.example to .env and fill it in."
        )
    return val


COMPOSIO_API_KEY = _require("COMPOSIO_API_KEY")
GEMINI_API_KEY = _require("GEMINI_API_KEY")
USER_ID = _require("USER_ID")
SHEET_ID = _require("SHEET_ID")
TELEGRAM_CHAT_ID = _require("TELEGRAM_CHAT_ID")
