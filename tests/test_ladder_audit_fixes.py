# ruff: noqa: E501  (long lines here are JSON texts of the hook data)
"""Tests of the audit fixes. Every case enters a hook the way Claude Code does: a script run as a
subprocess with the JSON of the event on stdin, in a synthetic project folder under tmp_path.

Parallel PostToolUse[Agent] keep every record, no temp files left.
A-4: one broken line of the journal is skipped (with a warning), the rest is read.
A-3: a flat `ladder.class_start` key and a broken old orchestra.json do not disable the class start guard.
Edit/Write of the protected files (orchestra.json, delete-allow.txt, own-test-files.txt, presence.json) is `ask`.
The allow-list of recursive deletion does not accept `.\\.` segments.
A-10: the close command in the stop block points at a file that exists in the plugin.
"""
import json
import pytest
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMPL = ROOT / "hooks" / "impl"
sys.path.insert(0, str(IMPL))


def make_env(proj: Path) -> dict:
    env = dict(os.environ)
    env.update({
        "CLAUDE_PROJECT_DIR": str(proj),
        "LADDER_ROOT": str(proj),
        "LADDER_DIR": str(proj / "ladder"),
        "LADDER_STATE": str(proj / "state"),
        "LADDER_LIVE": str(proj / "state" / "ladder"),
        "LADDER_BOARD": str(proj / "board.md"),
        "LADDER_PROJECTS": str(proj / "projects"),
        "LADDER_ORCH_DIR": str(proj / "projects" / "orch"),
        "CLAUDE_PLUGIN_DATA": str(proj / "plugin-data"),
    })
    env.pop("TMPDIR", None)
    return env


def run_hook(script: str, args: list, payload: dict, env: dict):
    return subprocess.run([sys.executable, str(IMPL / script), *args],
                          input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                          env=env, capture_output=True, timeout=120)


def post_payload(i: int) -> dict:
    return {"tool_name": "Agent",
            "tool_input": {"prompt": f"LADDER: task=103 class=hooks step=1\nWork {i}", "model": "haiku",
                           "effort": "low", "subagent_type": "general-purpose"},
            "tool_response": {"agentId": f"{i + 1:012x}"}}


def live_rows(live: Path) -> list:
    path = live / "attempts.jsonl"
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass  # a broken line is for the hook to skip; the test reads what is valid
    return rows


def test_parallel_post_keeps_every_record(tmp_path):
    env = make_env(tmp_path)
    live = tmp_path / "state" / "ladder"
    procs = [subprocess.Popen([sys.executable, str(IMPL / "ladder.py"), "hook-post"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) for _ in range(8)]
    for i, p in enumerate(procs):
        p.stdin.write(json.dumps(post_payload(i)).encode("utf-8"))
        p.stdin.close()
    for p in procs:
        p.wait(timeout=120)
    rows = live_rows(live)
    assert len(rows) == 8, f"8 parallel launches must give 8 records, got {len(rows)}"
    assert sorted(r["attempt"] for r in rows) == sorted(f"{i + 1:012x}" for i in range(8))
    assert not list(live.glob("*.tmp")), "no temp files may be left in the journal folder"


def test_broken_journal_line_is_skipped_not_fatal(tmp_path):
    env = make_env(tmp_path)
    live = tmp_path / "state" / "ladder"
    live.mkdir(parents=True)
    good = {"schema": 1, "attempt": "aaaaaaaaaaaa", "task": "1", "class": "hooks", "step": 1, "outcome": "accepted"}
    (live / "attempts.jsonl").write_text("{broken\n" + json.dumps(good) + "\n", encoding="utf-8")
    res = run_hook("ladder.py", ["hook-post"], post_payload(0), env)
    assert res.returncode == 0
    attempts = [r["attempt"] for r in live_rows(live)]
    assert "aaaaaaaaaaaa" in attempts, "the valid line must survive"
    assert f"{1:012x}" in attempts, "the launch after a broken line must be recorded"
    assert b"broken" in res.stderr or b"skip" in res.stderr.lower(), "the skipped line must be reported on stderr"


def _config_payload(path: Path, content: str, tool: str = "Write") -> dict:
    return {"tool_name": tool, "tool_input": {"file_path": str(path), "content": content}}


def _seed_config(proj: Path, text: str) -> Path:
    cfg = proj / ".claude" / "orchestra.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(text, encoding="utf-8")
    return cfg


def _decision(res) -> str:
    """Decision of a protected config write: ask (deny in bypassPermissions); the class-start reason is in the text."""
    out = res.stdout.decode("utf-8")
    assert out, "expected a decision on stdout, got silence"
    hook = json.loads(out)["hookSpecificOutput"]
    reason = hook["permissionDecisionReason"]
    assert "ladder.class_start" in reason or "protected setting" in reason
    return hook["permissionDecision"]


def test_flat_class_start_key_is_guarded(tmp_path):
    env = make_env(tmp_path)
    cfg = _seed_config(tmp_path, json.dumps({"ladder": {"class_start": {"hooks": 1}}}))
    new = json.dumps({"ladder": {"class_start": {"hooks": 1}}, "ladder.class_start": {"hooks": 13, "newcl": 2}})
    res = run_hook("class_start_guard.py", [], _config_payload(cfg, new), env)
    assert _decision(res) == "ask"


def test_broken_old_config_does_not_disable_guard(tmp_path):
    env = make_env(tmp_path)
    cfg = _seed_config(tmp_path, "{broken")
    res = run_hook("class_start_guard.py", [], _config_payload(cfg, json.dumps({"ladder": {"class_start": {"hooks": 3}}})), env)
    assert _decision(res) == "ask"


def test_config_path_case_is_guarded(tmp_path):
    env = make_env(tmp_path)
    path = tmp_path / ".claude" / "Orchestra.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    res = run_hook("class_start_guard.py", [], _config_payload(path, json.dumps({"ladder": {"class_start": {"hooks": 13}}})), env)
    assert _decision(res) == "ask"


def test_protected_files_are_ask(tmp_path):
    env = make_env(tmp_path)
    for name in ("delete-allow.txt", "own-test-files.txt", "presence.json"):
        path = tmp_path / ".claude" / "hooks" / name
        res = run_hook("class_start_guard.py", [], _config_payload(path, "x\n", tool="Edit"), env)
        assert _decision(res) == "ask", name


def test_recursive_delete_refuses_dot_backslash_segments(tmp_path):
    env = make_env(tmp_path)
    allow = tmp_path / ".claude" / "hooks" / "delete-allow.txt"
    allow.parent.mkdir(parents=True, exist_ok=True)
    allow.write_text("/a/b/\n", encoding="utf-8")
    payload = {"tool_name": "Bash", "tool_input": {"command": "rm -rf /a/b/.\\./.\\./c"}}
    res = run_hook("guard.py", [], payload, env)
    assert res.returncode == 2, res.stderr.decode("utf-8", "replace")
    assert "recursive deletion" in res.stderr.decode("utf-8", "replace")


def test_stop_close_command_uses_plugin_path():
    import ladder
    cmd = ladder.close_command()
    assert "py.sh" not in cmd
    assert (IMPL.parent / "run.sh").as_posix() in cmd
    assert Path(IMPL.parent / "run.sh").is_file()


def _check_direct(tmp_path, monkeypatch, old_text: str, new_text: str):
    """The guard's decision text (check) on a Write of the project's orchestra.json; the live journal is empty."""
    import class_start_guard as guard
    import ladder
    monkeypatch.setattr(ladder, "LIVE_DIR", tmp_path / "state" / "ladder")
    cfg = _seed_config(tmp_path, old_text)
    return guard.check(_config_payload(cfg, new_text))


def test_check_counts_flat_key(tmp_path, monkeypatch):
    new = json.dumps({"ladder": {"class_start": {"hooks": 1}}, "ladder.class_start": {"hooks": 13}})
    assert "hooks" in (_check_direct(tmp_path, monkeypatch, json.dumps({"ladder": {"class_start": {"hooks": 1}}}), new) or "")


def test_check_broken_old_is_empty_start(tmp_path, monkeypatch):
    reason = _check_direct(tmp_path, monkeypatch, "{broken", json.dumps({"ladder": {"class_start": {"hooks": 3}}}))
    assert reason and "new class 'hooks'" in reason


def test_check_broken_new_is_denied(tmp_path, monkeypatch):
    reason = _check_direct(tmp_path, monkeypatch, json.dumps({"ladder": {"class_start": {"hooks": 1}}}), "{broken")
    assert reason and "valid JSON" in reason


@pytest.mark.parametrize("command, blocked", [
    ("echo x >> .claude/hooks/delete-allow.txt", True),
    ("sed -i 's/a/b/' .claude/orchestra.json", True),
    ("cat .claude/hooks/delete-allow.txt", False),
    ("grep own .claude/hooks/own-test-files.txt 2>&1", False),
])
def test_shell_writes_to_protected_files(tmp_path, command, blocked):
    env = make_env(tmp_path)
    res = run_hook("guard.py", [], {"tool_name": "Bash", "tool_input": {"command": command}}, env)
    assert (res.returncode == 2) is blocked, res.stderr.decode("utf-8", "replace")


def test_rollback_reads_installed_record_not_folders(tmp_path, monkeypatch):
    """audit A-20: after a rollback the record names the version in use; the old folder of a newer version stays."""
    import plugin_stale as ps
    cache = tmp_path / "plugins" / "cache"
    (cache / "mk" / "orchestra-kit" / "0.10.9").mkdir(parents=True)
    (tmp_path / "plugins" / "installed_plugins.json").write_text(
        json.dumps({"version": 2, "plugins": {"orchestra-kit@mk": [{"version": "0.10.7"}]}}), encoding="utf-8")
    monkeypatch.setattr(ps, "CACHE", cache)
    assert ps.newest_installed() == "0.10.7"


def test_stale_hint_says_reload_not_restart():
    """The stale-version hint names /reload-plugins; a window restart is not needed (owner's correction)."""
    src = (IMPL / "plugin_stale.py").read_text(encoding="utf-8")
    assert "/reload-plugins" in src
    assert "restart the window" not in src.lower()
