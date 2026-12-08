# ruff: noqa: E501
"""Tests of the stale-version warning: hooks/impl/plugin_stale.py - once per session, fail-open."""
import importlib.util
import json
from pathlib import Path

import pytest

IMPL = Path(__file__).resolve().parents[1] / "hooks" / "impl"
_spec = importlib.util.spec_from_file_location("plugin_stale", IMPL / "plugin_stale.py")
stale = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stale)


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "plugin"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "0.10.1"}), encoding="utf-8")
    cache = tmp_path / "cache"
    for ver in ("0.10.0", "0.10.1"):
        (cache / "claude-orchestra" / "orchestra-kit" / ver).mkdir(parents=True)
    monkeypatch.setattr(stale, "PLUGIN_ROOT", root)
    monkeypatch.setattr(stale, "CACHE", cache)
    return tmp_path


def test_stale_warns_once_per_session(env):
    (env / "cache" / "claude-orchestra" / "orchestra-kit" / "0.10.2").mkdir()
    (env / "plugin" / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "0.10.1"}), encoding="utf-8")
    first = stale.check({"session_id": "s1"})
    assert first and "0.10.1" in first and "0.10.2" in first
    assert stale.check({"session_id": "s1"}) is None
    assert stale.check({"session_id": "s2"}) is not None  # another session warns again


def test_current_version_silent(env):
    assert stale.check({"session_id": "s3"}) is None


def test_newer_own_version_silent(env):
    (env / "plugin" / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "0.11.0"}), encoding="utf-8")
    assert stale.check({"session_id": "s4"}) is None


def test_version_compare_is_numeric(env):
    (env / "cache" / "claude-orchestra" / "orchestra-kit" / "0.10.10").mkdir()
    assert "0.10.10" in stale.check({"session_id": "s5"})


def test_no_cache_silent(env, monkeypatch):
    monkeypatch.setattr(stale, "CACHE", env / "missing")
    assert stale.check({"session_id": "s6"}) is None
