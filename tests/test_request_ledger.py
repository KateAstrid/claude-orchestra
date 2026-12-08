"""Tests of the request ledger (0.10.7): hooks/impl/request_ledger.py and scripts/ledger.sh.

Run as subprocesses, the way Claude Code runs the hooks (stdin JSON in, stdout JSON out). The project folder is a
temporary one (CLAUDE_PROJECT_DIR); the state folder comes from conftest.py.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "hooks" / "impl" / "request_ledger.py"
SH = ROOT / "scripts" / "ledger.sh"
SID = "sess-ledger"
sys.path.insert(0, str(ROOT / "scripts"))
import gitbash  # noqa: E402


def orchestrator_transcript(tmp_path):
    path = tmp_path / "session.jsonl"
    lines = [{"type": "user", "message": {"content": "orchestrator, come"}},
             {"type": "assistant", "message": {"content": [
                 {"type": "tool_use", "name": "Skill", "input": {"skill": "orchestra-kit:orchestrator"}}]}}]
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return str(path)


def plain_transcript(tmp_path):
    path = tmp_path / "plain.jsonl"
    path.write_text(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n", encoding="utf-8")
    return str(path)


@pytest.fixture
def project(tmp_path):
    proj = tmp_path / "project"
    (proj / ".claude").mkdir(parents=True)
    return proj


def run(project, args, payload=None, raw=None, env_extra=None):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(project))
    env.update(env_extra or {})
    data = raw if raw is not None else json.dumps(payload or {})
    proc = subprocess.run([sys.executable, str(LEDGER), *args], input=data.encode("utf-8"),
                          capture_output=True, timeout=60, env=env)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    return proc.stdout.decode("utf-8", "replace").strip()


def ledger(project):
    return project / "output" / "orchestrator" / "requests.jsonl"


def rows(project):
    path = ledger(project)
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def prompt(project, text, transcript):
    return run(project, ["prompt"], {"hook_event_name": "UserPromptSubmit", "session_id": SID,
                                     "prompt": text, "transcript_path": transcript})


def test_request_is_recorded_as_open(project, tmp_path):
    t = orchestrator_transcript(tmp_path)
    prompt(project, "Запусти поддержки для модели и проверь остров", t)
    prompt(project, "Which model did you launch?", t)
    got = rows(project)
    assert len(got) == 2
    assert all(r["status"] == "open" and r["session_id"] == SID and r["ts"] > 0 for r in got)
    assert got[0]["text"].startswith("Запусти")
    assert len(got[0]["text"]) <= 200


def test_noise_and_short_replies_are_not_recorded(project, tmp_path):
    t = orchestrator_transcript(tmp_path)
    prompt(project, "ок", t)
    prompt(project, "да", t)
    prompt(project, "спасибо", t)
    prompt(project, "<task-notification><task-id>a</task-id></task-notification> Agent completed", t)
    prompt(project, "<system-reminder>check the ledger?</system-reminder>", t)
    prompt(project, "> Я запущу агента, когда освободится?\n> Да, сделаю", t)
    assert rows(project) == []


def test_long_text_is_cut_and_flattened(project, tmp_path):
    t = orchestrator_transcript(tmp_path)
    prompt(project, "сделай это\nи ещё " + "x" * 400, t)
    got = rows(project)
    assert len(got) == 1
    assert "\n" not in got[0]["text"] and len(got[0]["text"]) == 200


def test_close_and_list(project, tmp_path):
    t = orchestrator_transcript(tmp_path)
    prompt(project, "Проверь модель на острова", t)
    rid = rows(project)[0]["id"]
    assert "no open" not in run(project, ["list"])
    assert run(project, ["close", rid, "--task", "77", "--agent", "fix-agent"]).startswith("closed")
    state = [r for r in rows(project) if r["id"] == rid][-1]
    assert state["status"] == "closed" and state["resolution"] == "task 77" and state["agent"] == "fix-agent"
    assert run(project, ["list"]) == "no open requests"


def test_close_declined_needs_reason(project, tmp_path):
    t = orchestrator_transcript(tmp_path)
    prompt(project, "Сделай красиво?", t)
    rid = rows(project)[0]["id"]
    bad = subprocess.run([sys.executable, str(LEDGER), "close", rid, "--declined"], capture_output=True,
                         env=dict(os.environ, CLAUDE_PROJECT_DIR=str(project)), timeout=60)
    assert bad.returncode == 2
    assert run(project, ["close", rid, "--declined", "no such model in the library"]).startswith("closed")
    assert rows(project)[-1]["resolution"] == "declined: no such model in the library"


def test_stop_blocks_on_old_open_row(project, tmp_path):
    t = orchestrator_transcript(tmp_path)
    old = time.time() - 3600
    ledger(project).parent.mkdir(parents=True)
    ledger(project).write_text(json.dumps({"id": "abc123", "ts": old, "session_id": SID, "text": "Запусти опус",
                                           "status": "open"}) + "\n", encoding="utf-8")
    out = run(project, ["stop"], {"hook_event_name": "Stop", "session_id": SID, "transcript_path": t,
                                  "stop_hook_active": False})
    res = json.loads(out)
    assert res["decision"] == "block"
    assert "abc123" in res["reason"] and "ledger.sh" in res["reason"]
    assert "close" in res["reason"]


def test_stop_is_silent_when_closed_fresh_or_looping(project, tmp_path):
    t = orchestrator_transcript(tmp_path)
    old = time.time() - 3600
    ledger(project).parent.mkdir(parents=True)
    ledger(project).write_text(
        json.dumps({"id": "old1", "ts": old, "session_id": SID, "text": "x?", "status": "open"}) + "\n"
        + json.dumps({"id": "old1", "ts": time.time(), "status": "closed", "resolution": "answered"}) + "\n"
        + json.dumps({"id": "new1", "ts": time.time(), "session_id": SID, "text": "y?", "status": "open"}) + "\n",
        encoding="utf-8")
    base = {"hook_event_name": "Stop", "session_id": SID, "transcript_path": t}
    assert run(project, ["stop"], dict(base, stop_hook_active=False)) == ""
    ledger(project).write_text(json.dumps({"id": "old2", "ts": old, "session_id": SID, "text": "z?",
                                           "status": "open"}) + "\n", encoding="utf-8")
    # no own block in this turn yet: the ledger checks the repeat Stop and blocks
    assert run(project, ["stop"], dict(base, stop_hook_active=True)).startswith('{"decision": "block"')


def test_not_orchestrator_session_is_silent(project, tmp_path):
    plain = plain_transcript(tmp_path)
    prompt(project, "Сделай что-нибудь?", plain)
    assert rows(project) == []
    ledger(project).parent.mkdir(parents=True)
    ledger(project).write_text(json.dumps({"id": "o1", "ts": time.time() - 3600, "session_id": SID, "text": "q?",
                                           "status": "open"}) + "\n", encoding="utf-8")
    assert run(project, ["stop"], {"session_id": SID, "transcript_path": plain, "stop_hook_active": False}) == ""
    assert run(project, ["start"], {"source": "compact", "session_id": SID, "transcript_path": plain}) == ""


def test_start_lists_open_rows_after_compact(project, tmp_path):
    t = orchestrator_transcript(tmp_path)
    ledger(project).parent.mkdir(parents=True)
    ledger(project).write_text(json.dumps({"id": "open7", "ts": time.time(), "session_id": SID, "text": "Проверь?",
                                           "status": "open"}) + "\n", encoding="utf-8")
    raw = run(project, ["start"], {"source": "compact", "session_id": SID, "transcript_path": t})
    # diagnostics for CI: an empty answer means the orchestrator check or the row read failed
    assert raw, ("empty start", os.path.isfile(t), ledger(project).is_file(), ledger(project).read_text("utf-8"))
    out = json.loads(raw)
    text = out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "open7" in text
    assert run(project, ["start"], {"source": "resume", "session_id": SID, "transcript_path": t}) == ""


def test_config_switch_off_is_silent(project, tmp_path):
    (project / ".claude" / "orchestra.json").write_text(json.dumps({"ledger": {"enabled": False}}), encoding="utf-8")
    t = orchestrator_transcript(tmp_path)
    prompt(project, "Проверь всё?", t)
    assert rows(project) == []


def test_fail_open_on_broken_input_and_file(project, tmp_path):
    assert run(project, ["stop"], raw="{broken") == ""
    assert run(project, ["prompt"], raw="") == ""
    t = orchestrator_transcript(tmp_path)
    ledger(project).parent.mkdir(parents=True)
    ledger(project).write_text("not json\n[1,2]\n", encoding="utf-8")
    assert run(project, ["stop"], {"session_id": SID, "transcript_path": t, "stop_hook_active": False}) == ""
    assert run(project, ["start"], {"source": "compact", "transcript_path": "/no/such/file"}) == ""


def test_ledger_sh_wrapper_lists(project, tmp_path):
    t = orchestrator_transcript(tmp_path)
    prompt(project, "Сверь номера?", t)
    bash = gitbash.find_bash()  # on Windows a bare "bash" can be the WSL launcher; scripts need Git Bash
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(project))
    if os.name == "nt":  # the script calls "bash" itself: put Git Bash first on PATH
        env["PATH"] = os.path.dirname(bash) + os.pathsep + env.get("PATH", "")
    proc = subprocess.run([bash, str(SH), "list"], capture_output=True, timeout=60, env=env)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    assert "Сверь" in proc.stdout.decode("utf-8", "replace")
