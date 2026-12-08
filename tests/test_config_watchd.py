"""Tests of the config parser and the watchdog installer (without registering a real job)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "hooks" / "impl"))

import config  # noqa: E402


def write_cfg(proj: Path, data) -> None:
    (proj / ".claude").mkdir(parents=True, exist_ok=True)
    (proj / ".claude" / "orchestra.json").write_text(json.dumps(data), encoding="utf-8")


def test_defaults_without_file(tmp_path, monkeypatch):
    monkeypatch.delenv("ORCHESTRA_QUEUE_SLOTS_CPU_MAX_PCT", raising=False)
    cfg = config.load(tmp_path)
    assert cfg.get("queue.slots.cpu_max_pct") == 80
    assert cfg.source == "defaults"


def test_nested_file_values(tmp_path, monkeypatch):
    monkeypatch.delenv("ORCHESTRA_QUEUE_SLOTS_CPU_MAX_PCT", raising=False)
    write_cfg(tmp_path, {"queue": {"slots": {"cpu_max_pct": 75}}, "project": {"main_copy": "demo"}})
    cfg = config.load(tmp_path)
    assert cfg.get("queue.slots.cpu_max_pct") == 75
    assert cfg.get("project.main_copy") == "demo"


def test_unknown_key_warns_and_is_ignored(tmp_path, capsys, monkeypatch):
    # 0.7.3: an unknown key - one warning line on stderr, the hooks work with the other values
    monkeypatch.delenv("ORCHESTRA_QUEUE_SLOTS_CPU_MAX_PCT", raising=False)
    write_cfg(tmp_path, {"zzz_unknown": 1, "queue": {"slots": {"cpu_max_pct": 75}}})
    cfg = config.load(tmp_path)
    assert cfg.get("queue.slots.cpu_max_pct") == 75
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "unknown keys zzz_unknown" in err


def test_unknown_key_strict_raises(tmp_path):
    write_cfg(tmp_path, {"queue": {"slot_check": 1}})
    with pytest.raises(config.ConfigError, match="unknown keys"):
        config.load(tmp_path, strict=True)


def test_wrong_type_falls_back_to_default(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ORCHESTRA_QUEUE_SLOTS_CPU_MAX_PCT", raising=False)
    write_cfg(tmp_path, {"queue": {"slots": {"cpu_max_pct": "80", "mem_max_pct": 60}}})
    cfg = config.load(tmp_path)
    assert cfg.get("queue.slots.cpu_max_pct") == 80  # the default value for this key
    assert cfg.get("queue.slots.mem_max_pct") == 60  # neighbouring keys - from the file
    assert "queue.slots.cpu_max_pct" in capsys.readouterr().err
    with pytest.raises(config.ConfigError, match="integer"):
        config.load(tmp_path, strict=True)


def test_broken_json_falls_back_to_all_defaults(tmp_path, capsys):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "orchestra.json").write_text("{not json", encoding="utf-8")
    cfg = config.load(tmp_path)
    assert cfg.get("queue.slots.cpu_max_pct") == 80
    assert "broken JSON" in capsys.readouterr().err
    with pytest.raises(config.ConfigError, match="broken JSON"):
        config.load(tmp_path, strict=True)


def test_env_overrides_file(tmp_path, monkeypatch):
    write_cfg(tmp_path, {"queue": {"slots": {"cpu_max_pct": 75}}})
    monkeypatch.setenv("ORCHESTRA_QUEUE_SLOTS_CPU_MAX_PCT", "60")
    assert config.load(tmp_path).get("queue.slots.cpu_max_pct") == 60


def test_template_is_valid_and_complete(tmp_path):
    tpl = PLUGIN / "templates" / "orchestra.json.example"
    write_cfg(tmp_path, json.loads(tpl.read_text(encoding="utf-8")))
    cfg = config.load(tmp_path)
    assert cfg.get("queue.slots.cpu_max_pct")
    flat = set(config.DEFAULTS)
    assert len(flat) >= 25


@pytest.mark.skipif(os.name != "nt", reason="the job is installed only on Windows")
def test_watchd_dryrun_writes_launcher_without_registering(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    write_cfg(proj, {"queue": {"watchdog_task": "demo queue watchdog"}})
    data = tmp_path / "data"
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(data))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(proj))
    monkeypatch.setenv("ORCH_WATCHD_DRYRUN", "1")
    r = subprocess.run([sys.executable, str(PLUGIN / "hooks" / "impl" / "watchd_install.py")],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0
    launcher = Path(r.stdout.strip().splitlines()[-1])
    text = launcher.read_text(encoding="utf-8-sig")
    assert str(proj).replace("\\", "\\") in text
    assert "orchestra-kit" in text and "lockq.sh" in text
    assert (data / "install-watchd.ps1").is_file()
