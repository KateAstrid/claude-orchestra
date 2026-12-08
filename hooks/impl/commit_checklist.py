#!/usr/bin/env python
"""commit_checklist.py - reminder before a commit (pack 2, 0.7.0; off by default).

PreToolUse (Bash | PowerShell): the command contains `git commit` -> a short checklist is added to the context:
self-learning (was there a mistake in the session - log it in the same commit), untracked modules
imported by a committed file, documentation (behavior or config keys changed - docs in the same commit),
project items from commit_checklist.extra_lines. Never blocks; any error -> exit 0.
Switch: hooks.commit_checklist=true.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

COMMIT = re.compile(r"\bgit\b(?:\s+-C\s+(?:\"[^\"]+\"|'[^']+'|\S+))?\s+commit\b")

BASE_LINES = [
    "self-learning: was there a mistake in the session (wrong diff, regression, misread requirement)? If so - "
    "add an entry to the error log in this same commit and a line to its index.",
    "untracked modules: if a committed file imports a module that is not in the index, include it in the commit.",
    "documentation: if behavior, config keys, formats or commands changed - docs (and changelog) go in this same commit.",
]


def main():
    try:
        import config
        if not config.hook_enabled("commit_checklist"):
            return 0
        extra = [str(x) for x in config.load().get("commit_checklist.extra_lines") if str(x).strip()]
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        if data.get("tool_name") not in ("Bash", "PowerShell"):
            return 0
        command = (data.get("tool_input") or {}).get("command") or ""
        if not COMMIT.search(command):
            return 0
        lines = ["PRE-COMMIT CHECKLIST (hook commit_checklist.py):"] + [f"- {x}" for x in BASE_LINES + extra]
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "\n".join(lines)}}
        sys.stdout.write(json.dumps(out, ensure_ascii=True))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
