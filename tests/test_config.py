import os
import subprocess
import sys

import pytest

import config


def test_import_needs_no_secrets(tmp_path):
    # A clean interpreter with no env vars and no .env must import every module.
    code = (
        "import config, policy, agent, composio_session, webhook, "
        "poll_inbox, run_manual, verify_connections"
    )
    root = os.path.dirname(os.path.abspath(config.__file__))
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env={"PYTHONPATH": root},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_required_key_is_read_lazily(monkeypatch):
    monkeypatch.delenv("SHEET_ID", raising=False)
    with pytest.raises(RuntimeError, match="SHEET_ID"):
        config.SHEET_ID
    monkeypatch.setenv("SHEET_ID", "sheet-123")
    assert config.SHEET_ID == "sheet-123"


def test_unknown_attribute_raises_attribute_error():
    with pytest.raises(AttributeError):
        config.NOT_A_SETTING


def test_validate_lists_every_missing_key(monkeypatch):
    for key in config.REQUIRED:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("USER_ID", "demo")
    with pytest.raises(RuntimeError) as exc:
        config.validate()
    msg = str(exc.value)
    assert "COMPOSIO_API_KEY" in msg and "TELEGRAM_CHAT_ID" in msg
    assert "USER_ID" not in msg


def test_validate_passes_when_all_set(monkeypatch):
    for key in config.REQUIRED:
        monkeypatch.setenv(key, "x")
    config.validate()


def test_optional_falls_back_to_default(monkeypatch):
    monkeypatch.delenv("SOME_OPTIONAL", raising=False)
    assert config.optional("SOME_OPTIONAL", "d") == "d"
    monkeypatch.setenv("SOME_OPTIONAL", "")
    assert config.optional("SOME_OPTIONAL", "d") == "d"
