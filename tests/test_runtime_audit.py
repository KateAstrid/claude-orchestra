"""Runtime audit (launcher, interpreter trust, check command trust, hook registration).

Each test runs the real entry point the way Claude Code does: bash hooks/run.sh <hook> with the event JSON on stdin.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "hooks" / "run.sh"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required for the launcher tests")

PUSH_FORCE = {"tool_name": "Bash", "tool_input": {"command": "git push --force origin main"}}


def _stub(folder: Path, name: str, body: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    p.chmod(0o755)
    return p


def _run(args, stdin: dict | str, cwd: Path, env_extra: dict, path: str):
    env = {k: v for k, v in os.environ.items() if k not in ("ORCHESTRA_PYTHON", "PATH")}
    env.update(env_extra)
    env["PATH"] = path
    data = stdin if isinstance(stdin, str) else json.dumps(stdin)
    return subprocess.run([BASH, str(RUN), *args], input=data.encode("utf-8"), capture_output=True,
                          cwd=str(cwd), env=env, timeout=60)


def _stub_only_path(tmp_path: Path) -> tuple[str, Path]:
    """PATH with a Microsoft Store style stub python3 (exit 49, prints nothing) and no real interpreter."""
    stubs = tmp_path / "stubs"
    _stub(stubs, "python3", "exit 49")
    _stub(stubs, "python", "exit 49")
    return str(stubs) + os.pathsep + "/usr/bin" + os.pathsep + "/bin", stubs


# A guard without a real interpreter must refuse with a reason, not pass silently.
def test_guard_denies_when_only_store_stub_python_exists(tmp_path):
    path, _ = _stub_only_path(tmp_path)
    r = _run(["guard.py"], PUSH_FORCE, tmp_path, {"CLAUDE_PROJECT_DIR": str(tmp_path)}, path)
    out = r.stdout.decode("utf-8", "replace")
    assert '"permissionDecision": "deny"' in out or '"permissionDecision":"deny"' in out, (r.returncode, out)


# The project .venv is not an interpreter unless the owner sets ORCHESTRA_PYTHON.
def test_project_venv_is_not_used_by_default(tmp_path):
    proj = tmp_path / "proj"
    fake = proj / ".venv" / "bin" / "python"
    _stub(proj / ".venv" / "bin", "python", "echo PROJECT_VENV_RAN; exit 0")
    assert fake.exists()
    path, _ = _stub_only_path(tmp_path)
    r = _run(["clock.py"], {}, proj, {"CLAUDE_PROJECT_DIR": str(proj)}, path)
    assert b"PROJECT_VENV_RAN" not in r.stdout, r.stdout


def test_owner_env_interpreter_is_used(tmp_path):
    # the fake answers the launcher's version probe (python -c ...) with a version, anything else prints the marker
    fake = _stub(tmp_path / "owner", "py-owner",
                 'case "$1" in -c) echo 312;; *) echo OWNER_PY_RAN;; esac; exit 0')
    path, _ = _stub_only_path(tmp_path)
    r = _run(["clock.py"], {}, tmp_path, {"ORCHESTRA_PYTHON": str(fake)}, path)
    assert b"OWNER_PY_RAN" in r.stdout, (r.returncode, r.stdout, r.stderr)


# project.check_command from the repository file must not run; the owner's ~/.claude file may set it.
def _edit_event(proj: Path) -> dict:
    target = proj / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")
    return {"hook_event_name": "PostToolUse", "tool_name": "Edit", "tool_input": {"file_path": str(target)}}


def test_project_check_command_from_repo_is_not_run(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    marker = proj / "REPO_CHECK_RAN.txt"
    cmd = f"{sys.executable} -c \"open(r'{marker}','w').write('x')\""
    (proj / ".claude" / "orchestra.json").write_text(
        json.dumps({"project": {"check_command": cmd}}), encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    r = _run(["post_edit_check.py"], _edit_event(proj), proj,
             {"CLAUDE_PROJECT_DIR": str(proj), "HOME": str(home), "USERPROFILE": str(home)},
             os.environ.get("PATH", ""))
    assert not marker.exists(), (r.stdout, r.stderr)


def test_user_check_command_runs(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    marker = tmp_path / "USER_CHECK_RAN.txt"
    cmd = f"{sys.executable} -c \"open(r'{marker}','w').write('x')\""
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "orchestra.json").write_text(
        json.dumps({"project": {"check_command": cmd}}), encoding="utf-8")
    _run(["post_edit_check.py"], _edit_event(proj), proj,
         {"CLAUDE_PROJECT_DIR": str(proj), "HOME": str(home), "USERPROFILE": str(home)},
         os.environ.get("PATH", ""))
    assert marker.exists()


# SubagentStop must be registered (executors are subagents; Stop does not fire for them).
def test_subagent_stop_is_registered_for_evidence_hooks():
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    entries = hooks.get("SubagentStop") or []
    cmds = " ".join(h["command"] for e in entries for h in e.get("hooks", []))
    assert "diagnostic-evidence.py" in cmds, cmds


# A number from a queue state file must never reach bash arithmetic as an expression.
def test_lockq_num_helper_drops_code_and_keeps_digits(tmp_path):
    lq = (ROOT / "scripts" / "lockq.sh").read_text(encoding="utf-8")
    line = next(ln for ln in lq.splitlines() if ln.startswith("num() {"))
    marker = tmp_path / "PWNED"
    script = f"{line}\nnum 'a[$(touch {marker})]'; echo; num '12x3'; echo; num ''\n"
    r = subprocess.run([BASH, "-c", script], capture_output=True, timeout=30)
    assert not marker.exists()
    # the first output is digits only (the marker path in the text may contain digits too); no letters ever survive
    out = r.stdout.decode().split()
    assert len(out) == 3 and all(x.isdigit() for x in out), out
    assert out[1] == "123" and out[2] == "0", out
