# LOCAL-OK: light plugin tests of helper scripts, claude-orchestra is not synced by vm.sh
"""Regression tests for helper scripts: default branch, non-ASCII file names, TTS cleanup marker, limit wake-up state."""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))
sys.path.insert(0, str(PLUGIN / "hooks" / "impl"))

import limitwake  # noqa: E402
import orphans  # noqa: E402
import tts_cleanup  # noqa: E402

GIT_ID = ["-c", "user.name=test", "-c", "user.email=test@example.invalid"]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *GIT_ID, *args], check=True, capture_output=True)


def _repo(tmp_path: Path, branch: str) -> Path:
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", branch)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    return repo


def test_default_base_follows_remote_head(tmp_path):
    repo = _repo(tmp_path, "master")
    assert orphans.default_base(repo) == "origin/main"  # no origin/HEAD yet: the old default
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master")
    assert orphans.default_base(repo) == "origin/master"


def test_worktree_status_counts_non_ascii_file(tmp_path):
    repo = _repo(tmp_path, "main")
    (repo / "заметка.txt").write_text("x", encoding="utf-8")
    ctx = orphans.Ctx(repo, datetime.now())
    info = orphans.inspect_worktree(ctx, {"worktree": str(repo), "branch": "refs/heads/main"})
    assert info["dirty"] == 1
    assert info["last"] > 0  # the file's mtime is read: the name was not written as octal escapes


def test_tts_marker_is_kept_when_removal_fails(tmp_path):
    def refuses_delete(args):
        refused = "/Delete" in args or "delete" in args
        return 1 if refused else 0  # the task and the rule exist, every delete is refused (no rights)

    assert tts_cleanup.cleanup(run=refuses_delete, data=tmp_path, is_windows=True) == []
    assert not (tmp_path / tts_cleanup.MARK_NAME).exists()


def test_tts_marker_is_written_after_successful_removal(tmp_path):
    def removes_all(args):
        return 1 if args[0] == "netsh" and "show" in args else 0  # the task removed, no firewall rule left

    done = tts_cleanup.cleanup(run=removes_all, data=tmp_path, is_windows=True)
    assert done == ["task removed"]
    assert (tmp_path / tts_cleanup.MARK_NAME).exists()


def test_limitwake_survives_damaged_state(tmp_path, monkeypatch):
    state = tmp_path / "limits.json"
    state.write_text("{cut off", encoding="utf-8")
    monkeypatch.setattr(limitwake, "ENABLED", True)
    monkeypatch.setattr(limitwake, "STATE", state)
    monkeypatch.setattr(limitwake, "LOG", tmp_path / "run.log")
    monkeypatch.setattr(limitwake, "ALERTS", tmp_path / "alerts.log")
    monkeypatch.setattr(limitwake, "stuck_sessions", lambda now: [])

    assert limitwake.main() == 0
    assert json.loads(state.read_text(encoding="utf-8"))["stuck"] == []
    assert not (tmp_path / "limits.tmp").exists()  # the temporary file was replaced, not left behind
