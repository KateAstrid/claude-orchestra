# LOCAL-OK: лёгкие тесты плагина, vm.sh не синхронизирует claude-orchestra
"""Interpreter writes into tracked git files (heredoc, node -e, pwsh -c) get an "ask" decision, through the hook entry.

The rule is on by default and does not need guard.shell_repo_writes: an interpreter that writes a tracked file is a
write around Edit/Write. The deny rule (guard.shell_repo_writes) is a separate, stricter switch.
Allowed: reads, writes to scratch/output folders, untracked (new) files, and text that only looks like code.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
GUARD = PLUGIN / "hooks" / "impl" / "guard.py"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture()
def proj(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@example.invalid")
    git(root, "config", "user.name", "t")
    (root / "README.md").write_text("a\n", encoding="utf-8")
    (root / "notes.txt").write_text("b\n", encoding="utf-8")
    git(root, "add", "README.md", "notes.txt")
    git(root, "commit", "-q", "-m", "init")
    (root / "output").mkdir()
    (root / ".claude").mkdir()
    return root


def run_hook(proj: Path, cmd: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(proj))
    data = json.dumps({"tool_input": {"command": cmd}, "cwd": str(proj)})
    return subprocess.run([sys.executable, str(GUARD)], input=data.encode("utf-8"), capture_output=True,
                          env=env, cwd=str(proj), timeout=60)


def decision(done: subprocess.CompletedProcess) -> str | None:
    """permissionDecision from the hook output, or None when the hook stays silent (allowed)."""
    assert done.returncode == 0, done.stderr
    out = done.stdout.decode("utf-8").strip()
    if not out:
        return None
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"]


ASK = [
    "python - <<'EOF'\nfrom pathlib import Path\nPath('README.md').write_text('x')\nEOF",
    "python3 - <<'EOF'\nopen('README.md', 'w').write('x')\nEOF",
    "py -c \"open('notes.txt','a').write('x')\"",
    "python -c \"from pathlib import Path; Path('README.md').write_bytes(b'x')\"",
    "node -e \"require('fs').writeFileSync('README.md', 'x')\"",
    "node -e \"fs.appendFileSync('notes.txt', 'x')\"",
    "pwsh -c \"Set-Content -Path README.md -Value x\"",
    "powershell -Command \"Out-File -FilePath notes.txt\"",
]

ALLOWED = [
    # reads only
    "python - <<'EOF'\nfrom pathlib import Path\nprint(Path('README.md').read_text())\nEOF",
    "node -e \"console.log(require('fs').readFileSync('README.md', 'utf8'))\"",
    # writes into exempt folders
    "python - <<'EOF'\nopen('output/run.txt', 'w').write('x')\nEOF",
    # a new file, not tracked by git
    "python - <<'EOF'\nopen('new_file.md', 'w').write('x')\nEOF",
    # a heredoc that is only data for cat, no interpreter runs it
    "cat > README.md <<'EOF'\nopen('notes.txt', 'w')\nEOF",
    # no interpreter in the command
    "grep \"open('README.md', 'w')\" notes.txt",
]


@pytest.mark.parametrize("cmd", ASK)
def test_interpreter_write_to_tracked_file_asks(proj, cmd):
    assert decision(run_hook(proj, cmd)) == "ask"


@pytest.mark.parametrize("cmd", ALLOWED)
def test_reads_and_untracked_or_exempt_writes_stay_silent(proj, cmd):
    assert decision(run_hook(proj, cmd)) is None


def cfg_interpreter_writes(proj: Path, value: bool) -> None:
    (proj / ".claude").mkdir(exist_ok=True)
    (proj / ".claude" / "orchestra.json").write_text(
        json.dumps({"guard": {"interpreter_writes": value}}), encoding="utf-8")


@pytest.mark.parametrize("cmd", ASK)
def test_interpreter_writes_key_true_asks(proj, cmd):
    cfg_interpreter_writes(proj, True)
    assert decision(run_hook(proj, cmd)) == "ask"


@pytest.mark.parametrize("cmd", ASK)
def test_interpreter_writes_key_false_is_silent(proj, cmd):
    cfg_interpreter_writes(proj, False)
    assert decision(run_hook(proj, cmd)) is None
