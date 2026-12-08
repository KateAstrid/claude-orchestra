"""Hook behaviour through the hook's own input (JSON on stdin), each run as a subprocess.

A-11  SendMessage addressed by agent name is checked against the context of that agent (name -> id via the journal).
A-15  the orchestrator-session mark is kept in a state file, so a big journal does not hide the Skill call.
The `same agent:` waiver comes from the owner's prompt (UserPromptSubmit), not from the model's own message.
The LADDER-OVERRIDE reason counts only in the owner's last message.
A-21  DISABLE_AUTOUPDATER is named in the auto-update hint.
memguard.ps1 kills only processes under the queue and masks command-line values (static check).
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMPL = ROOT / "hooks" / "impl"


def _run(script: str, args: list[str], payload: dict, env: dict) -> subprocess.CompletedProcess:
    full_env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCHESTRA_", "CLAUDE_PLUGIN_", "LADDER_"))}
    full_env.update(env)
    return subprocess.run([sys.executable, str(IMPL / script), *args], input=json.dumps(payload, ensure_ascii=False),
                          text=True, capture_output=True, env=full_env, timeout=120)


def _decision(proc) -> str | None:
    if not proc.stdout.strip():
        return None
    return json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"]


@pytest.fixture
def env(tmp_path):
    project = tmp_path / "proj"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "orchestra.json").write_text(
        json.dumps({"hooks": {"context_guard": True}}), encoding="utf-8")
    return {"CLAUDE_PROJECT_DIR": str(project), "CLAUDE_PLUGIN_DATA": str(tmp_path / "data"),
            "LADDER_PROJECTS": str(tmp_path / "projects")}


def _write_lines(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def _main_session(tmp_path: Path, name: str, agent_id: str, session: str = "sess") -> Path:
    """Main session journal: an Agent launch with `name`, its result carries agentId (as the real journal does)."""
    main = tmp_path / "projects" / "proj" / f"{session}.jsonl"
    _write_lines(main, [
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "tu1", "name": "Agent", "input": {"name": name, "description": "d", "prompt": "p"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1",
                                                  "content": "Async agent launched"}]},
         "toolUseResult": {"isAsync": True, "status": "async_launched", "agentId": agent_id}},
    ])
    return main


def _subagent_journal(tmp_path: Path, agent_id: str, ctx: int, session: str = "sess") -> None:
    rows = [{"type": "user", "message": {"role": "user", "content": "start"}},
            {"type": "assistant", "message": {"id": "m1", "usage": {
                "input_tokens": 2, "cache_read_input_tokens": ctx - 2, "cache_creation_input_tokens": 0,
                "output_tokens": 5}}}]
    _write_lines(tmp_path / "projects" / "proj" / session / "subagents" / f"agent-{agent_id}.jsonl", rows)


def _send(to: str, message: str, main: Path, session: str = "sess") -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": "SendMessage", "session_id": session,
            "transcript_path": str(main), "tool_input": {"to": to, "message": message}}


# ---------- A-11 ----------

def test_a11_send_by_agent_name_is_checked_against_its_context(tmp_path, env):
    main = _main_session(tmp_path, "reviewer", "t9")
    _subagent_journal(tmp_path, "t9", 400000)
    proc = _run("context_guard.py", [], _send("reviewer", "continue", main), env)
    assert _decision(proc) == "deny"


def test_a11_send_by_agent_name_under_limit_is_silent(tmp_path, env):
    main = _main_session(tmp_path, "reviewer", "t9")
    _subagent_journal(tmp_path, "t9", 120000)
    assert _decision(_run("context_guard.py", [], _send("reviewer", "continue", main), env)) is None


# ---------- owner-only waiver ----------

def test_b22_same_agent_line_in_model_message_is_not_a_waiver(tmp_path, env):
    main = _main_session(tmp_path, "reviewer", "t9")
    _subagent_journal(tmp_path, "t9", 400000)
    msg = "same agent: I decide this myself"
    assert _decision(_run("context_guard.py", [], _send("t9", msg, main), env)) == "deny"


def test_b22_same_agent_line_in_owner_prompt_allows_next_send_once(tmp_path, env):
    main = _main_session(tmp_path, "reviewer", "t9")
    _subagent_journal(tmp_path, "t9", 400000)
    owner = {"hook_event_name": "UserPromptSubmit", "session_id": "sess", "prompt": "same agent: owner decided"}
    _run("context_guard.py", ["prompt"], owner, env)
    assert _decision(_run("context_guard.py", [], _send("t9", "continue", main), env)) is None
    assert _decision(_run("context_guard.py", [], _send("t9", "again", main), env)) == "deny"


# ---------- A-15: mark in a state file ----------

def test_a15_skill_mark_survives_a_big_journal(tmp_path, env):
    skill = {"hook_event_name": "PostToolUse", "tool_name": "Skill", "session_id": "S",
             "tool_input": {"skill": "orchestrator"}}
    _run("compact_skill_gate.py", ["post"], skill, env)  # Skill call recorded in the state file
    big = tmp_path / "big.jsonl"
    filler = {"type": "assistant", "message": {"content": [{"type": "text", "text": "x" * 4000}]}}
    rows = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Skill",
                                                           "input": {"skill": "orchestrator"}}]}}]
    rows += [filler] * 1200  # about 4.8 MB: the Skill call is out of the 4 MB tail
    _write_lines(big, rows)
    _run("after_compact.py", [], {"source": "compact", "session_id": "S", "transcript_path": str(big)}, env)
    mark = Path(env["CLAUDE_PLUGIN_DATA"]) / "state" / "compact-gate" / "S.json"
    assert mark.is_file()


# ---------- LADDER-OVERRIDE only from the owner's message ----------

def _load_ladder():
    spec = importlib.util.spec_from_file_location("ladder_part8", IMPL / "ladder.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_b22_ladder_override_from_model_prompt_is_ignored(tmp_path, env, monkeypatch):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    ladder = _load_ladder()
    transcript = tmp_path / "owner.jsonl"
    _write_lines(transcript, [{"type": "user", "message": {"role": "user", "content": "start the work"}}])
    data = {"transcript_path": str(transcript)}
    assert ladder.owner_override_reason(data) is None


def test_b22_ladder_override_in_owner_message_counts(tmp_path, env, monkeypatch):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    ladder = _load_ladder()
    transcript = tmp_path / "owner.jsonl"
    _write_lines(transcript, [{"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content":
                                "LADDER-OVERRIDE: the owner asked for a faster start here"}}])
    assert ladder.owner_override_reason({"transcript_path": str(transcript)}) == \
        "the owner asked for a faster start here"


# ---------- A-21: DISABLE_AUTOUPDATER ----------

def test_a21_disable_autoupdater_is_named_in_hint(tmp_path, monkeypatch):
    monkeypatch.setenv("DISABLE_AUTOUPDATER", "1")
    monkeypatch.delenv("FORCE_AUTOUPDATE_PLUGINS", raising=False)
    spec = importlib.util.spec_from_file_location("doctor_part8", IMPL / "doctor.py")
    doctor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(doctor)
    plugin_root = tmp_path / "plugins" / "cache" / "mkt" / "orchestra-kit" / "0.10.20"
    plugin_root.mkdir(parents=True)
    project = tmp_path / "proj"
    project.mkdir()
    hint = doctor.autoupdate_hint(plugin_root, project, tmp_path / "no-settings.json")
    assert hint is not None and "DISABLE_AUTOUPDATER" in hint


# ---------- memguard (static: no PowerShell runtime in CI) ----------

def test_b20_memguard_scopes_kills_to_queue_and_masks_command_line():
    text = (ROOT / "scripts" / "memguard.ps1").read_text(encoding="utf-8")
    assert "ParentProcessId" in text
    assert "***" in text
