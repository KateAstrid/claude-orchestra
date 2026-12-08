"""Templates of irreversible actions moved into guard.py (package 0.6.0): block the dangerous, pass the safe."""
import os
import sys

import pytest

IMPL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "impl")
sys.path.insert(0, IMPL)
import guard  # noqa: E402

BLOCKED = [
    "git push --force origin main",
    "git push origin +main",
    "git -C repo reset --hard",
    "git checkout .",
    "git restore .",
    "git clean -fd",
    "git branch -D old",
    "git stash drop",
    "git rebase main",
    "git filter-repo --path x",
    "shutdown /r /t 0",
    "Restart-Computer -Force",
    "ssh web1 'systemctl restart nginx'",
    "ssh web1 'docker compose down'",
    "ssh db 'psql -c \"DROP TABLE users\"'",
    "Get-ChildItem build | Remove-Item",
    "find . -name '*.log' -delete",
]

ALLOWED = [
    "git status",
    "git push origin main",
    "git rebase --abort",
    "git checkout feature/x",
    "git branch -d merged",
    "echo reset --hard",
    "grep -n 'git push --force' docs/notes.md",
    "ssh web1 'systemctl status nginx'",
    "Get-ChildItem build",
]


@pytest.mark.parametrize("cmd", BLOCKED)
def test_destructive_is_found(cmd):
    assert guard.destructive_findings(cmd), cmd


@pytest.mark.parametrize("cmd", ALLOWED)
def test_safe_is_not_found(cmd):
    assert guard.destructive_findings(cmd) == [], cmd


def test_heredoc_text_written_to_file_is_not_checked(tmp_path):
    from config import load
    cmd = "cat > notes.md <<'EOF'\ngit reset --hard is dangerous\nEOF"
    assert guard.check(cmd, load(tmp_path))[0] is True


def test_heredoc_then_real_command_still_checked(tmp_path):
    from config import load
    cmd = "cat > notes.md <<'EOF'\ntext\nEOF\ngit reset --hard"
    assert guard.check(cmd, load(tmp_path))[0] is False


def test_recursive_delete_blocked_when_secret_file_inside(tmp_path):
    from config import load
    folder = tmp_path / "scratch"
    folder.mkdir()
    (folder / "vendor-creds.txt").write_text("x", encoding="utf-8")
    cmd = f'rm -rf "{folder.as_posix()}"'
    assert guard.check(cmd, load(tmp_path))[0] is False
    assert guard.secret_files_in_targets(cmd)


def test_secret_name_mentioned_in_command_is_not_flagged(tmp_path):
    folder = tmp_path / "scratch2"
    folder.mkdir()
    (folder / "vendor-creds.txt").write_text("x", encoding="utf-8")
    cmd = f'rm -rf "{folder.as_posix()}/vendor-creds.txt"'
    assert guard.secret_files_in_targets(cmd) == [] or "aff-creds" in cmd


def test_owner_approved_bypass_is_off_by_default(tmp_path):
    # the marker is ignored unless the project switches the key on (tests/test_owner_approval.py covers the evidence)
    from config import load
    cfg = load(tmp_path)
    assert cfg.get("guard.owner_approved_bypass") is False
    assert cfg.get("guard.owner_approval_minutes") == 30
    assert guard.check("git reset --hard # owner-approved", cfg)[0] is False


def test_hard_deny_stays_with_marker_even_when_key_on(tmp_path, monkeypatch):
    from config import load
    monkeypatch.setenv("ORCHESTRA_GUARD_OWNER_APPROVED_BYPASS", "true")
    cfg = load(tmp_path)
    assert guard.check("git reset --hard # owner-approved", cfg)[0] is False
    assert guard.check("git reset --hard", cfg)[0] is False


def test_secret_folder_delete_stays_blocked_with_marker(tmp_path, monkeypatch):
    from config import load
    monkeypatch.setenv("ORCHESTRA_GUARD_OWNER_APPROVED_BYPASS", "true")
    folder = tmp_path / "scratch3"
    folder.mkdir()
    (folder / "vendor-creds.txt").write_text("x", encoding="utf-8")
    cmd = f'rm -rf "{folder.as_posix()}" # owner-approved'
    assert guard.check(cmd, load(tmp_path))[0] is False


def test_secret_file_guard_off_by_default():
    import config
    assert config.DEFAULTS["hooks.secret_file_dump_guard"] is False
