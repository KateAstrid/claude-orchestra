"""Tests of the compact gate: hooks/impl/compact_skill_gate.py and the mark in after_compact.py.

Run as subprocesses of the hook scripts, the way Claude Code runs them (stdin JSON in, stdout JSON out).
The state folder (CLAUDE_PLUGIN_DATA) comes from conftest.py and is isolated per test.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "hooks" / "impl" / "compact_skill_gate.py"
AFTER = ROOT / "hooks" / "impl" / "after_compact.py"
SID = "sess-compact-abc"


def run(script, args, payload):
    proc = subprocess.run([sys.executable, str(script), *args], input=json.dumps(payload).encode("utf-8"),
                          capture_output=True, timeout=60, env=dict(os.environ))
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.decode("utf-8", "replace").strip()


def pre(payload):
    out = run(GATE, ["pre"], payload)
    return json.loads(out) if out else None


def post(payload):
    run(GATE, ["post"], payload)


def transcript(kind):
    """A session transcript (JSONL) of the given kind; None - no transcript file at all."""
    import tempfile
    lines = {
        "orchestrator": [{"type": "user", "message": {"content": "orchestrator, come"}},
                         {"type": "assistant", "message": {"content": [
                             {"type": "tool_use", "name": "Skill", "input": {"skill": "orchestra-kit:orchestrator"}}]}}],
        "ladder": [{"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Agent", "input": {"prompt": "LADDER: task=5 class=docs step=1\nDo it"}}]}}],
        "plain": [{"type": "user", "message": {"content": "tidy the notes"}},
                  {"type": "assistant", "message": {"content": [
                      {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}}],
        "sidechain": [{"type": "assistant", "isSidechain": True, "message": {"content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": "orchestrator"}}]}}],
    }[kind]
    path = Path(tempfile.mkdtemp()) / "session.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in lines) + "\n", encoding="utf-8")
    return str(path)


def compact(session=SID, source="compact", kind="orchestrator"):
    payload = {"session_id": session, "source": source, "hook_event_name": "SessionStart"}
    if kind:
        payload["transcript_path"] = transcript(kind)
    return run(AFTER, [], payload)


def marks(state_root):
    return list(state_root.rglob("compact-gate/*.json"))


def agent(prompt="LADDER: task=102 class=hooks step=1", session=SID, agent_id=None):
    data = {"session_id": session, "tool_name": "Agent", "tool_input": {"prompt": prompt, "model": "haiku",
                                                                       "effort": "low"}}
    if agent_id:
        data["agent_id"] = agent_id
    return data


def send(session=SID, agent_id=None):
    data = {"session_id": session, "tool_name": "SendMessage", "tool_input": {"to": "x", "message": "hi"}}
    if agent_id:
        data["agent_id"] = agent_id
    return data


def skill(name, session=SID):
    return {"session_id": session, "tool_name": "Skill", "tool_input": {"skill": name}}


def read(path, session=SID):
    return {"session_id": session, "tool_name": "Read", "tool_input": {"file_path": path}}


def denied(out):
    return out is not None and out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_compact_sets_mark_with_session_id(state_root):
    compact()
    found = marks(state_root)
    assert len(found) == 1
    assert SID in found[0].name


def test_plain_start_sets_no_mark(state_root):
    compact(source="startup")
    assert marks(state_root) == []


def test_mark_blocks_agent_with_ladder_and_send_message(state_root):
    compact()
    assert denied(pre(agent()))
    assert denied(pre(send()))
    reason = pre(agent())["hookSpecificOutput"]["permissionDecisionReason"]
    assert "re-read the orchestrator skill" in reason


def test_mark_blocks_agent_without_ladder_line_too(state_root):
    compact()
    assert denied(pre(agent(prompt="no ladder line here")))


def test_no_mark_allows_agent_and_send_message(state_root):
    assert pre(agent()) is None
    assert pre(send()) is None


def test_subagent_is_not_blocked(state_root):
    compact()
    assert pre(agent(agent_id="a1b2c3d4e5f60718")) is None
    assert pre(send(agent_id="a1b2c3d4e5f60718")) is None


def test_other_tools_are_not_gated(state_root):
    compact()
    assert pre({"session_id": SID, "tool_name": "Bash", "tool_input": {"command": "ls"}}) is None


def test_skill_orchestrator_releases_mark(state_root):
    compact()
    post(skill("orchestrator"))
    assert marks(state_root) == []
    assert pre(agent()) is None


def test_skill_plugin_qualified_name_releases_mark(state_root):
    compact()
    post(skill("orchestra-kit:orchestrator"))
    assert marks(state_root) == []


def test_read_orchestrator_skill_md_releases_mark(state_root):
    compact()
    post(read(str(ROOT / "skills" / "orchestrator" / "SKILL.md")))
    assert marks(state_root) == []


def test_read_of_a_look_alike_skill_md_keeps_mark(state_root):
    compact()
    post(read("C:\\Users\\x\\claude-orchestra\\skills\\orchestrator\\SKILL.md"))
    assert marks(state_root) != []


def test_other_skill_or_read_keeps_mark(state_root):
    compact()
    post(skill("executor"))
    post(read("C:/Users/x/claude-orchestra/skills/executor/SKILL.md"))
    assert len(marks(state_root)) == 1
    assert denied(pre(agent()))


def test_subagent_cannot_release_mark(state_root):
    compact()
    data = skill("orchestrator")
    data["agent_id"] = "a1b2c3d4e5f60718"
    post(data)
    assert len(marks(state_root)) == 1


def test_broken_input_is_allow(state_root):
    compact()
    for raw in (b"", b"{not json", b"[]", b"null"):
        proc = subprocess.run([sys.executable, str(GATE), "pre"], input=raw, capture_output=True, timeout=60,
                              env=dict(os.environ))
        assert proc.returncode == 0
        assert proc.stdout.strip() == b""
    assert run(GATE, ["post"], {"tool_name": None}) == ""


# ---------- the mark is set only for an orchestrator session ----------

def test_plain_chat_compaction_sets_no_mark(state_root):
    compact(kind="plain")
    assert marks(state_root) == []


def test_compaction_without_transcript_sets_no_mark(state_root):
    compact(kind=None)
    assert marks(state_root) == []


def test_subagent_orchestrator_skill_does_not_count(state_root):
    compact(kind="sidechain")
    assert marks(state_root) == []


def test_ladder_launch_sets_mark(state_root):
    compact(kind="ladder")
    assert len(marks(state_root)) == 1


def test_orchestrator_skill_sets_mark(state_root):
    compact(kind="orchestrator")
    assert len(marks(state_root)) == 1


def test_after_compact_text_has_ladder_and_class_start(state_root):
    out = json.loads(compact())
    text = out["hookSpecificOutput"]["additionalContext"]
    assert "step  | model  | effort" in text
    assert "1-5" in text and "6-10" in text and "11-15" in text
    assert "ladder.class_start" in text
    assert len(text.splitlines()) <= 40
