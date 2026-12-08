#!/usr/bin/env python
"""Compact gate: after context compaction the orchestrator re-reads its skill before it launches agents.

The skill text does not come back after compaction, and an orchestrator that only received the reminder of
after_compact.py went on choosing models by eye, outside the ladder. This gate makes the re-read a precondition.

- Mark: after_compact.py (SessionStart, source compact) writes `<state_dir>/compact-gate/<session_id>.json`.
- `pre` (PreToolUse Agent|SendMessage): the mark of this session is present and the call comes from the main session
  (no `agent_id`; a subagent has it) - deny with the reason to re-read the skill first.
- `post` (PostToolUse Skill|Read): Skill whose name contains `orchestrator` (`orchestrator`,
  `orchestra-kit:orchestrator`) or Read of the plugin's own `skills/orchestrator/SKILL.md` (the path must match the
  plugin folder; a look-alike file in another folder does not count) - the mark is removed.
  Only the main session releases the gate.

Any error - silence (fail-open): a broken gate must not stop the session.
Run: `bash hooks/run.sh compact_skill_gate.py pre|post`.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

REASON = ("after context compaction, re-read the orchestrator skill first (Skill orchestrator or Read of its SKILL.md), "
          "then launch")


def mark_path(session_id) -> Path:
    import config
    sid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(session_id or "nosession"))
    return config.state_dir() / "compact-gate" / f"{sid}.json"


def set_mark(session_id) -> None:
    path = mark_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"session_id": str(session_id or ""), "mark": "skill not re-read after compaction"},
                               ensure_ascii=False), encoding="utf-8")


def is_marked(session_id) -> bool:
    return mark_path(session_id).is_file()


def clear_mark(session_id) -> None:
    mark_path(session_id).unlink(missing_ok=True)


PLUGIN_SKILL = Path(__file__).resolve().parents[2] / "skills" / "orchestrator" / "SKILL.md"


def is_release(data: dict) -> bool:
    """Only the plugin's own orchestrator skill releases the gate. A Read of any other file named SKILL.md (a file the
    model wrote itself under a `skills/orchestrator/` folder) does not: the path must match the plugin folder."""
    tool = data.get("tool_name")
    ti = data.get("tool_input") or {}
    if tool == "Skill":
        return "orchestrator" in str(ti.get("skill") or "").lower()
    if tool == "Read":
        raw = str(ti.get("file_path") or "")
        try:
            return Path(raw).resolve() == PLUGIN_SKILL.resolve()
        except (OSError, ValueError):
            return False
    return False


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=True))  # ASCII: hook stdout on Windows may be cp1251


def _note_orchestrator(data: dict) -> None:
    """The session's role goes to the state file (transcript.mark_orchestrator): later checks do not rely on the
    journal tail. Fail-open: an error here only leaves the role to the journal fallback."""
    try:
        import transcript
        tool, ti = data.get("tool_name"), data.get("tool_input") or {}
        if tool == "Skill" and "orchestrator" in str(ti.get("skill") or "").lower():
            transcript.mark_orchestrator(data.get("session_id"))
        elif tool == "Agent" and str(ti.get("prompt") or "").lstrip().startswith("LADDER:"):
            transcript.mark_orchestrator(data.get("session_id"))
    except Exception:
        pass


def hook_pre(data: dict) -> None:
    if data.get("agent_id"):
        return
    _note_orchestrator(data)
    if data.get("tool_name") not in ("Agent", "SendMessage"):
        return
    if not is_marked(data.get("session_id")):
        return
    _emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                  "permissionDecisionReason": REASON}})


def hook_post(data: dict) -> None:
    if data.get("agent_id"):
        return
    _note_orchestrator(data)
    if not is_release(data):
        return
    clear_mark(data.get("session_id"))


def main(argv=None) -> None:
    """Fail-open: any error - silence, exit 0."""
    argv = sys.argv[1:] if argv is None else argv
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace") or "{}")
        {"pre": hook_pre, "post": hook_post}[argv[0]](data)
    except Exception:
        return


if __name__ == "__main__":
    main()
