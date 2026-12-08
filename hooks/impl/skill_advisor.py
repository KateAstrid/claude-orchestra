#!/usr/bin/env python
"""skill_advisor.py - suggests to the owner a suitable skill without running it unasked (package 2, 0.7.0; off).

Rules - in orchestra.json, key skill_advisor.rules (empty - no hints). A rule:
  {"skill": "/name", "why": "what for", "prompt": [regex over the prompt, lower case],
   "ext": [".xlsx"], "command": [regex over the Bash command], "code_edits": 3, "sensitive_edit": true}
A matched rule adds a short [skill-advisor] block into the context: Claude offers the skill in a choice dialog.
Each rule fires once per session. State - CLAUDE_PLUGIN_DATA/state. Never blocks.
Switch: hooks.skill_advisor=true.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

CODE_EXT = {".py", ".ts", ".tsx", ".js", ".mjs", ".jsx", ".vue", ".kt", ".java", ".rs", ".go", ".cs", ".rb", ".c",
            ".cpp", ".h", ".ps1", ".sh"}
SENSITIVE = re.compile(r"auth|login|token|passw|secret|crypt|ssh|session|admin|payment|webhook|security|"
                       r"permission|firewall|credential|jwt|oauth|cookie", re.I)
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def state_path(session):
    from config import state_dir  # one state-folder rule for all hooks
    root = state_dir()
    return root / ("advisor_" + re.sub(r"[^A-Za-z0-9_.-]", "_", session or "nosession")[:100] + ".json")


def load_state(session):
    try:
        return json.loads(state_path(session).read_text(encoding="utf-8"))
    except Exception:
        return {"fired": [], "edits": 0}


def candidates(event, data, rules, st):
    found = []
    if event == "UserPromptSubmit":
        low = str(data.get("prompt") or "").lower()
        for rid, r in rules.items():
            if any(re.search(p, low) for p in r.get("prompt", [])):
                found.append((rid, r, "prompt"))
        return found
    tool = data.get("tool_name") or ""
    ti = data.get("tool_input") or {}
    path = ti.get("file_path") or ti.get("notebook_path") or ""
    cmd = ti.get("command") or ""
    if tool in EDIT_TOOLS and path and Path(path).suffix.lower() in CODE_EXT:
        st["edits"] = st.get("edits", 0) + 1
    sensitive = bool(path) and bool(SENSITIVE.search(Path(path).name))
    exts = {Path(path).suffix.lower()} if path else set()
    for rid, r in rules.items():
        reason = None
        if exts & set(r.get("ext", [])):
            reason = "file " + ", ".join(sorted(exts & set(r.get("ext", []))))
        elif cmd and any(re.search(p, cmd, re.I) for p in r.get("command", [])):
            reason = "command"
        elif r.get("code_edits") and st.get("edits", 0) >= int(r["code_edits"]):
            reason = f"{st['edits']} code edits this session"
        elif r.get("sensitive_edit") and sensitive and tool in EDIT_TOOLS:
            reason = f"edit of {Path(path).name}"
        if reason:
            found.append((rid, r, reason))
    return found


def main() -> int:
    try:
        import config
        if not config.hook_enabled("skill_advisor"):
            return 0
        rules = config.load().get("skill_advisor.rules") or {}
        if not rules:
            return 0
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        event = data.get("hook_event_name", "")
        if event not in ("UserPromptSubmit", "PostToolUse"):
            return 0
        session = str(data.get("session_id") or "nosession")
        st = load_state(session)
        fired = set(st.get("fired", []))
        lines = []
        for rid, r, reason in candidates(event, data, rules, st):
            if rid in fired:
                continue
            fired.add(rid)
            lines.append(f"  - {r.get('skill', rid)} - {r.get('why', '')} (signal: {reason})")
            if len(lines) >= 2:
                break
        st["fired"] = sorted(fired)
        try:
            state_path(session).write_text(json.dumps(st), encoding="utf-8")
        except OSError:
            pass
        if not lines:
            return 0
        text = ("[skill-advisor] This may be useful here:\n" + "\n".join(lines) +
                "\nIf it would improve the result - offer it to the owner in a choice dialog (AskUserQuestion), do not run "
                "the skill without their consent. Not relevant - do not offer.")
        out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
        sys.stdout.write(json.dumps(out, ensure_ascii=True))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
