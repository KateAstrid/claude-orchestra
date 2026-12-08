# LOCAL-OK: лёгкие тесты плагина, vm.sh не синхронизирует claude-orchestra
"""Command guard through its real entry point: JSON on stdin to hooks/impl/guard.py, as Claude Code sends it.

Each case is a command the audit found to pass or to be refused wrongly. Blocked = exit 2 with a JSON
decision on stderr; allowed = exit 0. Also: a 10 000-character command is checked in under one second.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
GUARD = PLUGIN / "hooks" / "impl" / "guard.py"
sys.path.insert(0, str(PLUGIN / "hooks" / "impl"))

import guard  # noqa: E402
from config import load  # noqa: E402

CONFIG = {"hooks": {"model_extensions": ["stl", "obj", "3mf"], "protected_dirs": ["/data/models"]}}


@pytest.fixture()
def proj(tmp_path):
    root = tmp_path / "proj"
    (root / ".claude" / "hooks").mkdir(parents=True)
    (root / ".claude" / "hooks" / "delete-allow.txt").write_text(str(root / "scratch") + "/\n", encoding="utf-8")
    (root / "output" / "orchestrator").mkdir(parents=True)
    (root / ".claude" / "orchestra.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    return root


def run_hook(proj: Path, cmd: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(proj))
    data = json.dumps({"tool_input": {"command": cmd}, "cwd": str(proj)})
    return subprocess.run([sys.executable, str(GUARD)], input=data.encode("utf-8"), capture_output=True,
                          env=env, cwd=str(proj), timeout=60)


BLOCKED = [
    # 1) recursive deletion in every spelling
    "rm -r -f /home/me/project", "rm -r /home/me/project", "rm -R /home/me/project",
    "rm --recursive --force /home/me/project", "rm  -rf /home/me/project", "rm -vrf /home/me/project",
    "rm -f -r /home/me/project", "Remove-Item /home/me/project -r -fo", "Remove-Item /home/me/project -Rec -Fo",
    "cmd /c rd /q /s C:\\Users\\me\\project", "cmd /c del /s /q C:\\Users\\me\\project\\*",
    # 2) hook skipping through wrappers, variables, substitutions, quotes
    'sh -c "git commit --no-verify -m x"', "bash -c 'git commit -n -m x'", 'eval "git commit --no-verify -m x"',
    'pwsh -Command "git commit --no-verify -m x"', 'cmd /c "git commit --no-verify -m x"',
    "X=--no-verify; git commit $X", "git commit $(echo --no-verify)", 'git commit "--no-verify"',
    'git "commit" --no-verify', "(git commit --no-verify -m x)", "git commit --no-verif -m x",
    'git commit -m "x" && sh -c "git push --no-verify"',
    # 3) destructive git: spelling, abbreviations, clusters, aliases, wrappers
    "git.exe reset --hard HEAD~1", '"git" reset --hard', "git reset --har", "git push -fu origin main",
    "git push -uf origin main", "git clean --forc -d -x", "echo ok & git clean -fdx", "git checkout -f",
    "git restore :/", "git switch -f main", "git -c alias.z='reset --hard' z", "git reset --merge",
    "git push \\\n  --force origin main", "git push origin +main", "git branch -fD old", "git push --mirror",
    # 5) model files: other verbs, masks, quotes, variables, `..`, whole folders
    "truncate -s 0 /srv/models/a.stl", "echo x | tee /srv/models/a.stl", 'python -c "import os; os.remove(\'/srv/models/a.stl\')"',
    "rm /srv/models/*", "rm /srv/models/a.s?l", "rm /srv/models/a.s''tl", "E=stl; rm /srv/models/a.$E",
    "rm /srv/models/output/../a.stl", "mv /data/models /data/models_old", "rm -r /data/models", "dd if=/dev/zero of=/srv/models/a.stl count=1",
    "cp /tmp/x.txt /srv/models/a.stl",
    # 15) endless streams
    'sh -c "cat /dev/zero"', "grep x /dev/zero", "xxd /dev/zero", "dd if=/dev/zero of=/tmp/fill.bin",
    "cat /dev/zero > f # head -c 5", "< /dev/zero cat", "tail -f /dev/zero", "yes",
    "yes | tail -n 5",
    # 16) disk and reboot after a separator
    "echo ok & Format-Volume -DriveLetter D", "echo x & mkfs.ext4 /dev/sdb1", "shutdown -h now",
    "dd if=/dev/zero of=/dev/sda bs=1M count=10", "echo x > /dev/sda",
    # 1/3) variables with dangerous flags
    "R=-rf; rm $R /home/me/project", "F=--force; git push $F origin main",
]

ALLOWED = [
    "git rebase --abort", "git rebase --continue", "git status; npm install --force", "git pull --rebase",
    'git commit -m "docs: mention --no-verify and git reset --hard in the guide"',
    "git commit -m \"docs: why git rebase is blocked\"", "grep -rn 'git push --force' docs",
    'echo "git push --force"', "echo reset --hard", "git checkout feature/x", "git branch -d merged",
    "git push -u origin main", "git status --short --branch",
    "rm -rf " + "{scratch}/run1",   # inside the delete-allow root
    "cp /srv/models/a.stl output/copy.stl",  # the model is only read; the destination is exempt
    "cp /srv/models/a.stl /tmp/x.txt",
    "head -c 5 /dev/zero", "dd if=/dev/zero of=x count=1", "echo '/dev/zero'", "yes | pip uninstall somepkg",
    "yes | head -n 3", "ls -la", "cat /srv/models/a.stl",
]


@pytest.mark.parametrize("cmd", BLOCKED)
def test_blocked_through_hook_entry(proj, cmd):
    r = run_hook(proj, cmd)
    assert r.returncode == 2, (cmd, r.stderr.decode("utf-8", "replace"))
    assert json.loads(r.stderr.decode("utf-8"))["decision"] == "block", cmd


@pytest.mark.parametrize("cmd", ALLOWED)
def test_allowed_through_hook_entry(proj, cmd):
    cmd = cmd.replace("{scratch}", str(proj / "scratch"))
    if "rm -rf" in cmd:
        (proj / "scratch" / "run1").mkdir(parents=True)
    r = run_hook(proj, cmd)
    assert r.returncode == 0, (cmd, r.stderr.decode("utf-8", "replace"))


def test_long_line_checked_fast(proj):
    cfg = load(proj)
    start = time.monotonic()
    assert guard.check("echo " + "x" * 10000, cfg) == (True, "")
    assert time.monotonic() - start < 1.0


def test_nested_option_cluster_is_linear(proj):
    cfg = load(proj)
    cmd = ": " + "git -c " * 42 + "x; rm -rf /home/me/project"
    start = time.monotonic()
    ok, _ = guard.check(cmd, cfg)
    assert time.monotonic() - start < 1.0
    assert not ok  # the recursive deletion is still found after the nested git options
