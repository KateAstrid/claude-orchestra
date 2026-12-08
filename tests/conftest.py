"""Shared test isolation: every test gets its own state_root.

Hooks without CLAUDE_PLUGIN_DATA used to write their state into a shared `/tmp/orchestra-kit`: a repeated run with the
same session_id saw old marks and failed falsely. Now each test gets its own folder in tmp_path:
CLAUDE_PLUGIN_DATA (hook state - `<data>/state`) and TMPDIR/TEMP/TMP (the hooks' fallback path and tempfile).
Subprocesses inherit the environment, so they get the isolated folder too. A test that sets its own
CLAUDE_PLUGIN_DATA explicitly overrides the fixture value.
"""
import os
import tempfile

import pytest

# Most ladder tests exercise the enforced ladder (the refusals); a new user's default is off (test_ladder_enforce.py).
os.environ.setdefault("ORCHESTRA_LADDER_ENFORCE", "1")


@pytest.fixture(autouse=True)
def state_root(tmp_path, monkeypatch):
    root = tmp_path / "state_root"
    data = root / "plugin-data"
    tmp = root / "tmp"
    data.mkdir(parents=True)
    tmp.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(data))
    monkeypatch.setenv("TMPDIR", str(tmp))
    monkeypatch.setenv("TEMP", str(tmp))
    monkeypatch.setenv("TMP", str(tmp))
    # tempfile caches the folder at the first call (pytest makes it before this fixture): without this, an in-process
    # {tmp} exemption would point to the system temp, which contains tmp_path itself (Linux/macOS: /tmp, /var/folders)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    return root
