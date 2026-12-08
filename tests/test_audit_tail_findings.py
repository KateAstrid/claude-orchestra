"""Tests of the audit tail fixes (review findings A-6, A-12, A-13, A-24, B-17, B-21, B-23).

Each case goes through the same entry point the hook uses, or reads the real file.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks" / "impl"))

import config  # noqa: E402
import presence  # noqa: E402
import self_learning  # noqa: E402
import watchd_install  # noqa: E402


# A-6: only real file writes make a turn "changed files"
@pytest.mark.parametrize("command", [
    "python -m pytest -q 2>&1 | tail -5",
    "ls -la 2>/dev/null",
    'grep -rn "rm" docs/',
    "git status --short",
])
def test_read_only_shell_is_not_a_write(command):
    assert self_learning.shell_writes(command) is False


@pytest.mark.parametrize("command", [
    "echo done > notes.txt",
    "rm -rf build",
    "cp a.txt b.txt",
    "git commit -m x",
    "python -c \"open('x.txt', 'w').write('1')\"",
])
def test_real_writes_are_writes(command):
    assert self_learning.shell_writes(command) is True


# A-24 / B-21: the fallback state folder is per user, never a shared temp folder
def test_state_folder_without_plugin_data_is_under_home(monkeypatch, tmp_path):
    monkeypatch.delenv("CLAUDE_PLUGIN_DATA", raising=False)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmpdir"))
    monkeypatch.setenv("TEMP", str(tmp_path / "temp"))
    path = config.state_dir()
    assert path == Path.home() / ".claude" / "plugins" / "data" / "orchestra-kit"
    assert "tmpdir" not in str(path) and "temp" not in str(path).lower().split("\\")


def test_self_learning_uses_the_same_state_folder(monkeypatch):
    monkeypatch.delenv("CLAUDE_PLUGIN_DATA", raising=False)
    assert self_learning.state_root() == config.state_dir()


# A-12: keys under project. belong to the project and are not errors
def test_project_keys_are_not_errors(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "orchestra.json").write_text(
        '{"project": {"heavy_local": {"remote_markers": ["x"]}}, "nonsense_key": 1}', encoding="utf-8")
    _cfg, errors, _warnings = config.inspect(tmp_path)
    text = " ".join(errors)
    assert "nonsense_key" in text
    assert "project" not in text


# A-13: a long run in bypassPermissions is a deny, not a native ask (which does not stop the command)
def test_long_run_in_bypass_is_denied(monkeypatch, capsys):
    monkeypatch.setattr(presence, "load", lambda: {"mode": "here"})
    monkeypatch.setattr(presence, "long_command", lambda cmd: "queue run, 60 min")
    presence.on_pretool({"tool_name": "Bash", "permission_mode": "bypassPermissions",
                         "tool_input": {"command": "bash scripts/lockq.sh run x q 60 -- pytest"}})
    out = capsys.readouterr().out
    assert '"permissionDecision": "deny"' in out
    assert '"ask"' not in out


# B-17: the scheduler installer never replaces a job that does not run the plugin's launcher
def test_installer_does_not_replace_foreign_job():
    script = watchd_install.INSTALL_PS1
    assert "foreign" in script
    foreign_check = script.index("'foreign'")
    assert foreign_check < script.index("-Force")
    assert "watchd-*.ps1" in script
