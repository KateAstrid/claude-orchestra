"""guard_decision.py and the three guards that ask the owner (env_dump_guard, secret_file_dump_guard,
api_secret_echo_guard).

In bypassPermissions mode a hook "ask" does not stop the command, so such guards answer deny until the command has
`# owner-approved` (the agent adds the mark only after the owner's explicit "yes" in chat).
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

import pytest

IMPL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "impl")
sys.path.insert(0, IMPL)
import guard_decision  # noqa: E402

GUARDS = [
    ("env_dump_guard.py", "Bash", "printenv"),
    ("secret_file_dump_guard.py", "Bash", "cat bot.config.json"),
    ("api_secret_echo_guard.py", "Bash",
     'curl -s -H "Authorization: token $T" https://forgejo.local/api/v1/user -o /tmp/r.json; cat /tmp/r.json'),
]


def run(hook, tool, command, mode, transcript=None):
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": command}}
    if mode:
        payload["permission_mode"] = mode
    if transcript:
        payload["transcript_path"] = str(transcript)
    # secret_file_dump_guard is off by default - to check the modes, switch it on with an environment key
    env = dict(os.environ, ORCHESTRA_HOOKS_SECRET_FILE_DUMP_GUARD="true",
               ORCHESTRA_GUARD_OWNER_APPROVED_BYPASS="true")
    out = subprocess.run([sys.executable, os.path.join(IMPL, hook)], input=json.dumps(payload).encode("utf-8"),
                         capture_output=True, env=env)
    assert out.returncode == 0, out.stderr
    text = out.stdout.decode("utf-8", "replace").strip()
    return json.loads(text)["hookSpecificOutput"]["permissionDecision"] if text else None


@pytest.mark.parametrize("hook,tool,command", GUARDS)
def test_default_mode_asks(hook, tool, command):
    assert run(hook, tool, command, "default") == "ask"
    assert run(hook, tool, command, None) == "ask"


@pytest.mark.parametrize("hook,tool,command", GUARDS)
def test_bypass_mode_denies(hook, tool, command):
    assert run(hook, tool, command, "bypassPermissions") == "deny"


@pytest.mark.parametrize("hook,tool,command", GUARDS)
def test_bypass_with_marker_needs_owner_evidence(hook, tool, command, tmp_path):
    # 0.10.23: the marker alone (no transcript) stays a deny; the owner's recent yes naming the command passes
    assert run(hook, tool, command + " # owner-approved", "bypassPermissions") == "deny"
    evidence = transcript(tmp_path, "да, выполняй: " + command)
    assert run(hook, tool, command + " # owner-approved", "bypassPermissions", evidence) is None


def transcript(tmp_path, owner_text):
    path = tmp_path / "session.jsonl"
    stamp = datetime.now(timezone.utc).isoformat()
    entry = {"type": "user", "timestamp": stamp, "origin": {"kind": "human"}, "message": {"content": owner_text}}
    path.write_text(json.dumps(entry) + "\n",
                    encoding="utf-8")
    return path


def test_verdict_shapes(monkeypatch, tmp_path):
    ask = guard_decision.verdict({"permission_mode": "default"}, "reason")
    assert ask["hookSpecificOutput"]["permissionDecision"] == "ask"
    deny = guard_decision.verdict({"permission_mode": "bypassPermissions", "tool_input": {"command": "x"}}, "reason")
    assert deny["hookSpecificOutput"]["permissionDecision"] == "deny"
    marked = {"permission_mode": "bypassPermissions", "tool_input": {"command": "printenv # owner-approved"}}
    monkeypatch.setenv("ORCHESTRA_GUARD_OWNER_APPROVED_BYPASS", "true")
    assert guard_decision.verdict(marked, "p")["hookSpecificOutput"]["permissionDecision"] == "deny"
    # a bare yes does not name the command: no lift
    marked["transcript_path"] = str(transcript(tmp_path, "да"))
    assert guard_decision.verdict(marked, "p")["hookSpecificOutput"]["permissionDecision"] == "deny"
    marked["transcript_path"] = str(transcript(tmp_path, "да, printenv"))
    assert guard_decision.verdict(marked, "p") is None
    monkeypatch.setenv("ORCHESTRA_GUARD_OWNER_APPROVED_BYPASS", "false")
    assert guard_decision.verdict(marked, "p")["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_marker_ignored_when_bypass_key_off():
    env = dict(os.environ, ORCHESTRA_GUARD_OWNER_APPROVED_BYPASS="false")
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
               "tool_input": {"command": "printenv # owner-approved"}, "permission_mode": "bypassPermissions"}
    out = subprocess.run([sys.executable, os.path.join(IMPL, "env_dump_guard.py")],
                         input=json.dumps(payload).encode("utf-8"), capture_output=True, env=env)
    assert json.loads(out.stdout.decode())["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_safe_env_grep_passes():
    assert run("env_dump_guard.py", "Bash", "printenv | grep -E '^(POSTGRES_HOST|APP_URL)='", "default") is None
