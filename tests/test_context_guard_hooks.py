"""Tests for the agent context hooks (0.7.7): hooks/impl/context_guard.py, part_done_nudge.py, transcript.py.

Transcripts are synthetic: `agent-<id>.jsonl` with assistant records and usage in a temporary folder (PROJECTS_DIR is replaced).
"""

import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMPL = ROOT / "hooks" / "impl"
sys.path.insert(0, str(IMPL))

import config  # noqa: E402
import transcript  # noqa: E402


def _load(name):
    spec = importlib.util.spec_from_file_location(name, IMPL / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


guard = _load("context_guard")
nudge = _load("part_done_nudge")

PUSH_OK = {"stdout": "", "stderr": "To https://github.com/Reactobus/claude-orchestra.git\n   1a2b3c4..5d6e7f8  main -> main"}


@pytest.fixture
def proj(tmp_path, monkeypatch):
    """A project with an empty config (default values) and a replaced transcript folder."""
    project = tmp_path / "proj"
    project.mkdir()
    (project / ".claude").mkdir()
    (project / ".claude" / "orchestra.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    monkeypatch.setattr(transcript, "PROJECTS_DIR", tmp_path / "projects")
    return project


def _journal(proj: Path, agent_id: str, ctx_values: list[int], session: str = "sess") -> Path:
    path = proj.parent / "projects" / "proj" / session / "subagents" / f"agent-{agent_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"type": "user", "message": {"role": "user", "content": "старт"}}]
    for i, ctx in enumerate(ctx_values):
        rows.append({"type": "assistant", "message": {"id": f"m{i}", "usage": {
            "input_tokens": 2, "cache_read_input_tokens": ctx - 2, "cache_creation_input_tokens": 0,
            "output_tokens": 50}}})
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


def _cfg(proj: Path, **ladder):
    return config.load(proj)


def _send(to: str, message: str, **extra) -> dict:
    data = {"tool_name": "SendMessage", "tool_input": {"to": to, "message": message}}
    data.update(extra)
    return data


def _bash(cmd: str, resp, agent_id: str | None = "p1", **extra) -> dict:
    data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "tool_response": resp}
    if agent_id:
        data["agent_id"] = agent_id
    data.update(extra)
    return data


def _reason(out):
    return out["hookSpecificOutput"]["permissionDecisionReason"]


# ---------- transcript: context size ----------

def test_last_context_is_last_request_not_sum(proj):
    path = _journal(proj, "t1", [100_000, 200_000, 150_000])
    assert transcript.last_context_tokens(path) == 150_000


def test_last_context_none_without_usage(proj):
    path = proj.parent / "empty.jsonl"
    path.write_text(json.dumps({"type": "user", "message": {"content": "x"}}) + "\n", encoding="utf-8")
    assert transcript.last_context_tokens(path) is None
    assert transcript.last_context_tokens(None) is None


def test_find_subagent_transcript_by_id(proj):
    path = _journal(proj, "t2", [1000])
    assert transcript.find_subagent_transcript("t2") == path
    assert transcript.find_subagent_transcript("нет") is None
    assert transcript.find_subagent_transcript(None) is None


# ---------- context_guard ----------

def test_guard_denies_over_threshold(proj):
    _journal(proj, "g1", [100_000, 350_000])
    out = guard.decide(_send("g1", "продолжай"), _cfg(proj))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "agent context 350k" in _reason(out)
    assert "Where we stopped" in _reason(out) and "same agent" in _reason(out)


def test_guard_allows_under_threshold(proj):
    _journal(proj, "g2", [299_000])
    assert guard.decide(_send("g2", "продолжай"), _cfg(proj)) is None


def test_guard_threshold_from_config(proj):
    _journal(proj, "g3", [120_000])
    (proj / ".claude" / "orchestra.json").write_text(
        json.dumps({"ladder": {"context_warn_tokens": 100000}}), encoding="utf-8")
    assert guard.decide(_send("g3", "дальше"), _cfg(proj)) is not None


def test_guard_waiver_allows_and_logs(proj):
    _journal(proj, "g4", [400_000])
    owner = "тот же агент: правка одной строки, новый агент потеряет контекст теста\nдальше"
    assert guard.record_owner_waiver({"session_id": "w4", "prompt": owner}) is True
    assert guard.decide(_send("g4", "продолжай", session_id="w4"), _cfg(proj)) is None
    log = (proj / "output" / "orchestrator" / "context_guard.log").read_text(encoding="utf-8")
    row = json.loads(log.strip().splitlines()[-1])
    assert row["action"] == "allow_same_agent" and row["to"] == "g4" and row["ctx"] == 400_000


def test_guard_waiver_english_allows(proj):
    _journal(proj, "g4e", [400_000])
    guard.record_owner_waiver({"session_id": "w4e", "prompt": "same agent: one-line fix, a new agent would lose the test context"})
    assert guard.decide(_send("g4e", "next", session_id="w4e"), _cfg(proj)) is None


def test_guard_waiver_in_model_message_does_not_count(proj):
    _journal(proj, "g4m", [400_000])
    out = guard.decide(_send("g4m", "same agent: I decide this myself", session_id="w4m"), _cfg(proj))
    assert out is not None and out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_guard_waiver_needs_reason(proj):
    _journal(proj, "g5", [400_000])
    out = guard.decide(_send("g5", "тот же агент:"), _cfg(proj))
    assert out is not None and out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_guard_silent_for_subagent(proj):
    _journal(proj, "g6", [400_000])
    assert guard.decide(_send("g6", "продолжай", agent_id="x"), _cfg(proj)) is None


def test_guard_silent_for_unknown_target_and_other_tools(proj):
    assert guard.decide(_send("нет-такого", "x"), _cfg(proj)) is None
    assert guard.decide({"tool_name": "Bash", "tool_input": {"command": "ls"}}, _cfg(proj)) is None


def test_guard_off_by_default_and_on_by_switch(proj, monkeypatch, capsys):
    _journal(proj, "g7", [400_000])
    data = json.dumps(_send("g7", "x"))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode("utf-8"))))
    assert guard.main() == 0 and capsys.readouterr().out == ""  # off by default
    (proj / ".claude" / "orchestra.json").write_text(
        json.dumps({"hooks": {"context_guard": True}}), encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode("utf-8"))))
    assert guard.main() == 0
    assert "permissionDecision" in capsys.readouterr().out


def test_guard_fail_open_on_bad_json(proj, monkeypatch, capsys):
    (proj / ".claude" / "orchestra.json").write_text(json.dumps({"hooks": {"context_guard": True}}), encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"\xff\xfe not json")))
    assert guard.main() == 0 and capsys.readouterr().out == ""


# ---------- part_done_nudge ----------

def test_nudge_after_push_over_threshold(proj):
    _journal(proj, "p1", [310_000])
    out = nudge.decide(_bash("git push origin main", PUSH_OK), _cfg(proj))
    text = out["hookSpecificOutput"]["additionalContext"]
    assert "context 310k" in text and "Where we stopped" in text and "do not start" in text


def test_nudge_silent_under_threshold(proj):
    _journal(proj, "p2", [200_000])
    assert nudge.decide(_bash("git push origin main", PUSH_OK, agent_id="p2"), _cfg(proj)) is None


def test_nudge_silent_for_main_session_and_non_main_push(proj):
    _journal(proj, "p3", [400_000])
    assert nudge.decide(_bash("git push origin main", PUSH_OK, agent_id=None), _cfg(proj)) is None
    assert nudge.decide(_bash("git push origin feat/x", PUSH_OK, agent_id="p3"), _cfg(proj)) is None
    assert nudge.decide(_bash("git status", PUSH_OK, agent_id="p3"), _cfg(proj)) is None


def test_nudge_silent_on_rejected_push(proj):
    _journal(proj, "p4", [400_000])
    rejected = {"stdout": "", "stderr": "! [rejected] main -> main (fetch first)"}
    assert nudge.decide(_bash("git push origin main", rejected, agent_id="p4"), _cfg(proj)) is None


def test_nudge_uses_transcript_path_of_agent(proj):
    path = _journal(proj, "p5", [330_000], session="other")
    out = nudge.decide(_bash("git push origin main", PUSH_OK, agent_id="p5", transcript_path=str(path)), _cfg(proj))
    assert out is not None


def test_nudge_off_by_default(proj, monkeypatch, capsys):
    _journal(proj, "p6", [400_000])
    data = json.dumps(_bash("git push origin main", PUSH_OK, agent_id="p6"))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode("utf-8"))))
    assert nudge.main() == 0 and capsys.readouterr().out == ""


# ---------- after_compact: "agents" block (0.7.7) ----------

ac = _load("after_compact")


def _attempts(proj: Path, rows: list[dict]) -> None:
    path = proj / "output" / "orchestrator" / "ladder" / "attempts.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def _arow(attempt: str, task: str = "201", outcome: str = "running", ended: str | None = None) -> dict:
    return {"schema": 1, "attempt": attempt, "task": task, "outcome": outcome, "ended": ended}


def test_after_compact_reports_finished_but_not_reviewed(proj):
    _attempts(proj, [_arow("a1", "201", ended="2026-12-04T01:09:00Z")])
    assert ac.agent_lines(config.load(proj)) == ["agent finished, not processed: a1, task 201"]


def test_after_compact_reports_silent_agent_by_threshold(proj):
    import os
    import time
    path = _journal(proj, "s1", [1000])
    old = time.time() - 40 * 60
    os.utime(path, (old, old))
    _attempts(proj, [_arow("s1", "202")])
    lines = ac.agent_lines(config.load(proj))
    assert lines == ["agent silent for 40 min: s1, task 202"]
    (proj / ".claude" / "orchestra.json").write_text(
        json.dumps({"after_compact": {"silent_minutes": 60}}), encoding="utf-8")
    assert ac.agent_lines(config.load(proj)) == []


def test_after_compact_quiet_for_fresh_finished_or_last_row_accepted(proj):
    _journal(proj, "f1", [1000])
    _attempts(proj, [_arow("f1"), _arow("f2", outcome="accepted", ended="x"),
                     _arow("f3"), _arow("f3", outcome="accepted", ended="x")])
    assert ac.agent_lines(config.load(proj)) == []


def test_after_compact_caps_lines_at_twelve(proj):
    _attempts(proj, [_arow(f"e{i}", ended="x") for i in range(20)])
    assert len(ac.agent_lines(config.load(proj))) == 12


def test_after_compact_main_block_and_fail_open(proj, monkeypatch, capsys):
    _attempts(proj, [_arow("m1", "203", ended="2026-12-04T01:09:00Z")])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"source": "compact"}')))
    ac.main()
    out = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "agent finished, not processed: m1, task 203" in out
    # broken attempts file - recovery steps exit without a block and without a crash
    (proj / "output" / "orchestrator" / "ladder" / "attempts.jsonl").write_text("{broken\n", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"source": "compact"}')))
    ac.main()
    out2 = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert out2.startswith("CONTEXT WAS JUST COMPACTED") and "AGENTS (" not in out2
