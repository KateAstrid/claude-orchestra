"""scripts/orphans.py (0.4.3): the root is the PROJECT folder (CLAUDE_PROJECT_DIR / cwd), not the plugin folder.
An idle project branch must reach the report; a run from the plugin folder would see only the plugin."""
import datetime
import os
import subprocess
import sys
from pathlib import Path

ORPHANS = Path(__file__).resolve().parents[1] / "scripts" / "orphans.py"
GIT_ID = ["-c", "user.name=test", "-c", "user.email=test@example.invalid"]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *GIT_ID, *args], check=True, capture_output=True)


def test_orphans_reports_project_branch_not_plugin(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    _git(proj, "init", "-q", "-b", "main")
    _git(proj, "commit", "-q", "--allow-empty", "-m", "init")
    _git(proj, "checkout", "-q", "-b", "feat-orphan-test")
    _git(proj, "commit", "-q", "--allow-empty", "-m", "work")
    _git(proj, "checkout", "-q", "main")
    remote = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, capture_output=True)
    _git(proj, "remote", "add", "origin", str(remote))
    _git(proj, "push", "-q", "origin", "main", "feat-orphan-test")  # origin/main - the base for "not merged"
    later = (datetime.datetime.now() + datetime.timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
    env = {k: v for k, v in os.environ.items() if k not in ("ORPHANS_MAIN",)}
    env.update({"CLAUDE_PROJECT_DIR": str(proj), "ORPHANS_NOW": later})
    r = subprocess.run([sys.executable, str(ORPHANS), "--all", "--no-state"], cwd=str(proj), env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    assert "feat-orphan-test" in r.stdout
    assert str(ORPHANS.parents[1]) not in r.stdout
