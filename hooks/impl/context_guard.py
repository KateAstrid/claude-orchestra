#!/usr/bin/env python
"""context_guard.py - context guard when messaging a background agent (0.7.7).

Why: for some models the per-token price for a request above 100k tokens is several times higher. An agent the
orchestrator keeps messaging accumulates context (measured: up to 489k). A bloated agent must not be continued: start
a new agent with the "Where we stopped" block from the CHECKLIST.

Hook: PreToolUse for SendMessage. Fires only in the orchestrator session (a subagent has `agent_id` in the hook data
- then it stays silent). The addressee `to` is an agent id; if the journal `agent-<id>.jsonl` shows the last request's
context above `ladder.context_warn_tokens` (300000) - deny. The addressee may be the agent's name: then the id is found
in the main session journal (the Agent call with that `name`, its launch result). Waiver: a line "same agent: <reason>"
in the OWNER's prompt (UserPromptSubmit, `context_guard.py prompt`) arms one allowed send; the same line in the model's
message does not count. The decision is logged to `paths.state_dir/context_guard.log`.

Contract: the waiver line is accepted in English ("same agent:") and Russian ("тот же агент:").

Switch: `hooks.context_guard` (off by default: it changes behavior for every project using the plugin; a project
sets `"hooks": {"context_guard": true}` in .claude/orchestra.json). A settings or journal failure - silence (fail-open).
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import config
import transcript

WAIVER_RE = re.compile(r"^\s*(?:same agent|тот же агент)\s*:\s*\S", re.IGNORECASE | re.MULTILINE)
DEFAULT_WARN_TOKENS = 300000


def _settings():
    """Project config, or None if it cannot be read (fail-open)."""
    try:
        return config.load()
    except Exception:
        return None


def _warn_tokens(cfg) -> int:
    try:
        return int(cfg.get("ladder.context_warn_tokens")) if cfg else DEFAULT_WARN_TOKENS
    except Exception:
        return DEFAULT_WARN_TOKENS


def _log(cfg, row: dict) -> None:
    try:
        path = cfg.path("paths.state_dir") / "context_guard.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **row}
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=True) + "\n")
    except Exception:
        pass


def _reason(ctx: int) -> str:
    return (f"agent context {ctx // 1000}k tokens: start a new agent with the \"Where we stopped\" block from the CHECKLIST. "
            "If this exact agent must be continued, add a line to the message: "
            "\"same agent: <reason>\".")


def decide(data: dict, cfg=None) -> dict | None:
    if not isinstance(data, dict) or data.get("agent_id"):
        return None
    if data.get("tool_name") != "SendMessage":
        return None
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    to = tool_input.get("to")
    message = tool_input.get("message")
    if not isinstance(to, str) or not to.strip():
        return None
    agent = to.strip()
    journal = transcript.find_subagent_transcript(agent)
    if journal is None:  # `to` may be the name the Agent call gave, not the id: resolve it through the main journal
        resolved = transcript.resolve_agent_name(data.get("transcript_path"), agent)
        journal = transcript.find_subagent_transcript(resolved) if resolved else None
    ctx = transcript.last_context_tokens(journal)
    if ctx is None or ctx <= _warn_tokens(cfg):
        return None
    # The waiver is the owner's words (UserPromptSubmit, see record_owner_waiver), never the model's own message.
    if _take_owner_waiver(data):
        _log(cfg, {"action": "allow_same_agent", "to": to, "ctx": ctx})
        return None
    _log(cfg, {"action": "deny", "to": to, "ctx": ctx})
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": _reason(ctx)}}


def _waiver_path(session_id) -> Path:
    sid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(session_id or "nosession"))
    return config.state_dir() / "context-waiver" / f"{sid}.json"


def record_owner_waiver(data: dict) -> bool:
    """UserPromptSubmit: the owner's own prompt with a `same agent: <reason>` line arms ONE waiver for the session.
    The hook input of a prompt is the owner's text; a SendMessage text is the model's and cannot arm it."""
    prompt = data.get("prompt") if isinstance(data, dict) else None
    if not isinstance(prompt, str) or not WAIVER_RE.search(prompt):
        return False
    path = _waiver_path(data.get("session_id"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"reason": WAIVER_RE.search(prompt).group(0).strip()[:200]}, ensure_ascii=False),
                    encoding="utf-8")
    return True


def _take_owner_waiver(data: dict) -> bool:
    """Consume the owner's waiver of this session, if one is armed (one use)."""
    try:
        path = _waiver_path(data.get("session_id"))
        if not path.is_file():
            return False
        path.unlink()
        return True
    except Exception:
        return False


def _enabled() -> bool:
    try:
        return bool(config.hook_enabled("context_guard"))
    except Exception:
        return False


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        if not _enabled():
            return 0
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace") or "{}")
        if argv and argv[0] == "prompt":  # UserPromptSubmit mode
            record_owner_waiver(data)
            return 0
        cfg = _settings()
        out = decide(data, cfg)
    except Exception:
        return 0  # fail-open
    if out is not None:
        sys.stdout.write(json.dumps(out, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
