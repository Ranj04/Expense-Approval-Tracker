"""Loads environment config from .env. Imported by everything that needs secrets.

Values are read lazily: importing this module never raises, so the code can be
imported by tests and tooling without real secrets. `config.SHEET_ID` (and the other
required keys) still works as an attribute and raises a clear error the first time
it is read while unset. Entry scripts call `validate()` at start-up to fail fast.
"""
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

REQUIRED = ("COMPOSIO_API_KEY", "GEMINI_API_KEY", "USER_ID", "SHEET_ID", "TELEGRAM_CHAT_ID")


def require(key: str) -> str:
    """Return the env var `key`, or raise if it is missing or empty."""
    val = os.environ.get(key)
    if not val:
        raise RuntimeError(
            f"Missing required env var {key}. Copy .env.example to .env and fill it in."
        )
    return val


def optional(key: str, default: str | None = None) -> str | None:
    """Return the env var `key`, or `default` if it is missing or empty."""
    return os.environ.get(key) or default


def validate(keys: tuple[str, ...] = REQUIRED) -> None:
    """Raise one error listing every missing key. Call this at entry-script start."""
    missing = [k for k in keys if not os.environ.get(k)]
    if missing:
        raise RuntimeError(
            f"Missing required env vars: {', '.join(missing)}. "
            "Copy .env.example to .env and fill them in."
        )


def __getattr__(name: str) -> str:
    # PEP 562: `config.SHEET_ID` etc. are resolved at access time, not import time.
    if name in REQUIRED:
        return require(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
